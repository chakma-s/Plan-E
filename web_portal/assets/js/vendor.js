const API_BASE = (window.location.port === "80" || window.location.port === "" || window.location.port === "443" || window.location.port === "8000")
  ? "/api/v1"
  : `${window.location.protocol}//${window.location.hostname || "127.0.0.1"}:8000/api/v1`;
let currentVendorUser = null;
let currentVendorType = "hotel"; // 'hotel' or 'resort'

function escapeHtml(value) {
  if (value === null || value === undefined) return '';
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function safeUrl(url, fallback = '') {
  const raw = String(url || '').trim();
  if (/^https?:\/\//i.test(raw) || raw.startsWith('/')) return escapeHtml(raw);
  return escapeHtml(fallback);
}

function toggleTheme() {
  const htmlEl = document.documentElement;
  htmlEl.classList.add('theme-transitioning');
  const icon = document.getElementById('themeIcon');
  const isDark = htmlEl.classList.toggle('dark');
  localStorage.setItem('plane_theme', isDark ? 'dark' : 'light');
  if (icon) {
    if (isDark) {
      icon.classList.remove('fa-moon');
      icon.classList.add('fa-sun');
    } else {
      icon.classList.remove('fa-sun');
      icon.classList.add('fa-moon');
    }
  }
  window.getComputedStyle(htmlEl).opacity;
  requestAnimationFrame(() => {
    requestAnimationFrame(() => {
      htmlEl.classList.remove('theme-transitioning');
    });
  });
}

// Sync icon on load
document.addEventListener('DOMContentLoaded', () => {
  const icon = document.getElementById('themeIcon');
  if (icon) {
    if (document.documentElement.classList.contains('dark')) {
      icon.classList.remove('fa-moon');
      icon.classList.add('fa-sun');
    } else {
      icon.classList.remove('fa-sun');
      icon.classList.add('fa-moon');
    }
  }
});

function openVendorAuthModal() {
  const errEl = document.getElementById('vendorLoginError');
  if (errEl) errEl.classList.add('hidden');
  document.getElementById('vendorAuthModal').classList.remove('hidden');
}

function closeVendorAuthModal() {
  document.getElementById('vendorAuthModal').classList.add('hidden');
}

async function loginAsVendor(email, password) {
  const errEl = document.getElementById('vendorLoginError');
  if (errEl) errEl.classList.add('hidden');
  try {
    const res = await fetch(`${API_BASE}/auth/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: email.trim(), password: password })
    });
    const data = await res.json();
    if (!res.ok || !data.data) {
      throw new Error(data.detail || "Authentication failed. Check credentials.");
    }
    if (data.data.user.role !== 'VENDOR' && data.data.user.role !== 'ADMIN') {
      throw new Error("Access Denied: This account is not registered as a property host / vendor.");
    }
    currentVendorUser = data.data.user;

    updateVendorUI();
    closeVendorAuthModal();

    loadAllocations();
    loadProperties();
    loadGuideRoster();
    return true;
  } catch (err) {
    console.error("Vendor auth error:", err);
    if (errEl) {
      errEl.innerText = err.message || "Failed to authenticate host.";
      errEl.classList.remove('hidden');
    }
    return false;
  }
}

function updateVendorUI() {
  const loggedInSection = document.getElementById('vendorLoggedInSection');
  const loggedOutBtn = document.getElementById('vendorLoggedOutBtn');
  const nameEl = document.getElementById('vendorName');
  const emailEl = document.getElementById('vendorEmail');

  if (currentVendorUser) {
    if (loggedInSection) loggedInSection.classList.remove('hidden');
    if (loggedOutBtn) loggedOutBtn.classList.add('hidden');
    if (nameEl) nameEl.innerText = currentVendorUser.full_name;
    if (emailEl) emailEl.innerText = currentVendorUser.email;
  } else {
    if (loggedInSection) loggedInSection.classList.add('hidden');
    if (loggedOutBtn) loggedOutBtn.classList.remove('hidden');
  }
}

function clearVendorSession() {
  currentVendorUser = null;
  updateVendorUI();
}

function handleVendorLogout() {
  const wasSignedIn = Boolean(currentVendorUser);
  clearVendorSession();
  if (wasSignedIn) {
    fetch(`${API_BASE}/auth/logout`, {
      method: 'POST',
      credentials: 'same-origin'
    }).catch(() => {});
  }
  const allocBody = document.getElementById('allocationTableBody');
  if (allocBody) {
    allocBody.innerHTML = `<tr><td colspan="7" class="px-4 py-8 text-center text-slate-400 font-semibold"><i class="fa-solid fa-lock text-slate-500 text-xl mb-2 block"></i>Signed out. Click "Sign In Host" above to authenticate.</td></tr>`;
  }
  const propList = document.getElementById('vendorPropertiesList');
  if (propList) {
    propList.innerHTML = `<div class="col-span-full py-8 text-center text-slate-400 font-semibold">Signed out.</div>`;
  }
  const guideList = document.getElementById('guideRosterList');
  if (guideList) {
    guideList.innerHTML = `<div class="py-8 text-center text-slate-400 font-semibold">Signed out.</div>`;
  }
}

async function handleVendorCustomLogin(e) {
  e.preventDefault();
  const email = document.getElementById('vendorLoginEmail').value;
  const password = document.getElementById('vendorLoginPassword').value;
  const btn = document.getElementById('vendorLoginSubmitBtn');
  const orig = btn.innerText;
  btn.innerText = "Authenticating...";
  btn.disabled = true;
  try {
    await loginAsVendor(email, password);
  } finally {
    btn.innerText = orig;
    btn.disabled = false;
  }
}

async function initVendorPortal() {
  try {
    const meRes = await fetch(`${API_BASE}/auth/me`, {
      credentials: 'same-origin'
    });
    if (meRes.ok) {
      const meJson = await meRes.json();
      if (meJson.data && (meJson.data.role === 'VENDOR' || meJson.data.role === 'ADMIN')) {
        currentVendorUser = meJson.data;
        updateVendorUI();
        loadAllocations();
        loadProperties();
        loadGuideRoster();
        return;
      }
    }
  } catch (e) {
    console.warn("Vendor session validation failed:", e);
  }
  clearVendorSession();
  openVendorAuthModal();
}

async function loadAllocations() {
  const tbody = document.getElementById('allocationTableBody');
  tbody.innerHTML = `<tr><td colspan="7" class="px-4 py-8 text-center text-slate-400">Loading live allocations...</td></tr>`;

  try {
    // 1. Fetch Vendor's Properties
    const propRes = await fetch(`${API_BASE}/vendor/properties`, {
      credentials: 'same-origin'
    });
    const propData = await propRes.json();
    
    if (!propData.data || propData.data.length === 0) {
       tbody.innerHTML = `<tr><td colspan="7" class="px-4 py-4 text-center text-slate-500 dark:text-slate-400">No properties configured yet.</td></tr>`;
       return;
    }

    const today = new Date();
    const startStr = today.toISOString().split('T')[0];
    
    const end = new Date(today);
    end.setDate(today.getDate() + 7); // Fetch next 7 days
    const endStr = end.toISOString().split('T')[0];

    let rowsHtml = '';

    for (const prop of (propData.data || [])) {
       const rooms = prop.room_types || [];
       for (const room of rooms) {
          // 2. Fetch real allocations for this room type
          const url = `${API_BASE}/vendor/allocations?room_type_id=${encodeURIComponent(room.id)}&start_date=${encodeURIComponent(startStr)}&end_date=${encodeURIComponent(endStr)}`;
          
          try {
            const allocRes = await fetch(url, {
              credentials: 'same-origin'
            });
            
            if (allocRes.ok) {
               const allocData = await allocRes.json();
               
               (allocData.data || []).forEach(alloc => {
                  const statusHtml = alloc.is_closed 
                      ? `<span class="px-2.5 py-1 text-xs font-bold rounded-full bg-red-100 dark:bg-red-950 text-red-800 dark:text-red-300 border border-red-200 dark:border-red-800">CLOSED</span>`
                      : `<span class="px-2.5 py-1 text-xs font-bold rounded-full bg-emerald-100 dark:bg-emerald-950 text-emerald-800 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800">OPEN</span>`;
                      
                  rowsHtml += `
                    <tr class="hover:bg-slate-50 dark:hover:bg-slate-800/50 transition">
                      <td class="px-4 py-3 font-semibold text-slate-800 dark:text-slate-200">${escapeHtml(alloc.allocation_date)}</td>
                      <td class="px-4 py-3 text-slate-700 dark:text-slate-300 font-medium">${escapeHtml(prop.name)} — ${escapeHtml(room.name)}</td>
                      <td class="px-4 py-3 font-bold text-slate-900 dark:text-white">${Number(alloc.total_allocated || 0)}</td>
                      <td class="px-4 py-3 font-semibold text-indigo-600 dark:text-indigo-400">${Number(alloc.booked_count || 0)}</td>
                      <td class="px-4 py-3 font-bold text-emerald-600 dark:text-emerald-400">${Number(alloc.available_count || 0)} available</td>
                      <td class="px-4 py-3 text-slate-600 dark:text-slate-400">${parseFloat(alloc.rate_multiplier).toFixed(2)}x (৳${parseFloat(alloc.effective_price).toFixed(2)})</td>
                      <td class="px-4 py-3">${statusHtml}</td>
                    </tr>
                  `;
               });
            }
          } catch (err) {
            console.warn("Failed fetching room allocations for", room.id, err);
          }
       }
    }
    
    if (rowsHtml === '') {
       tbody.innerHTML = `<tr><td colspan="7" class="px-4 py-4 text-center text-slate-500 dark:text-slate-400">No allocations set for the next 7 days.</td></tr>`;
    } else {
       tbody.innerHTML = rowsHtml;
    }

  } catch (e) {
    console.error("Error loading allocations", e);
    tbody.innerHTML = `<tr><td colspan="7" class="px-4 py-4 text-center text-red-500">Failed to load live allocations: ${escapeHtml(e.message)}</td></tr>`;
  }
}

let cachedProperties = [];

async function loadProperties() {
  const container = document.getElementById('vendorPropertiesList');
  container.innerHTML = '<div class="col-span-full py-8 text-center text-xs text-slate-400"><i class="fa-solid fa-spinner fa-spin mr-2"></i>Loading properties...</div>';
  try {
    const res = await fetch(`${API_BASE}/vendor/properties`, {
      credentials: 'same-origin'
    });
    const json = await res.json();
    cachedProperties = json.data || [];

    if (cachedProperties.length === 0) {
      container.innerHTML = `
        <div class="col-span-full py-12 text-center border-2 border-dashed border-slate-200 dark:border-slate-800 rounded-2xl p-6">
          <i class="fa-solid fa-hotel text-4xl text-slate-300 dark:text-slate-700 mb-3"></i>
          <h3 class="text-sm font-bold text-slate-700 dark:text-slate-300">No properties listed yet</h3>
          <p class="text-xs text-slate-400 mt-1 mb-4">Add your first hotel or resort to start receiving live bookings on Plan-E.</p>
          <button data-click="openCreatePropertyModal" class="px-4 py-2 bg-indigo-600 hover:bg-indigo-700 text-white rounded-xl font-bold text-xs shadow transition">
            <i class="fa-solid fa-plus mr-1"></i> Add New Property
          </button>
        </div>
      `;
      return;
    }

    container.innerHTML = cachedProperties.map(p => {
      const isResort = p.property_type === 'RESORT';
      const typeBadge = isResort
        ? `<span class="text-[10px] font-extrabold px-2.5 py-1 rounded-full bg-teal-100 dark:bg-teal-950 text-teal-800 dark:text-teal-300 border border-teal-200 dark:border-teal-800">🏝️ RESORT</span>`
        : `<span class="text-[10px] font-extrabold px-2.5 py-1 rounded-full bg-indigo-100 dark:bg-indigo-950 text-indigo-800 dark:text-indigo-300 border border-indigo-200 dark:border-indigo-800">🏢 HOTEL</span>`;

      const safePid = escapeHtml(p.id);
      const safePropName = escapeHtml(p.name);
      const roomsList = (p.room_types || []).map(r => `
        <div class="flex items-center justify-between text-xs py-1.5 px-2.5 bg-slate-50 dark:bg-slate-800 rounded-lg border border-slate-200 dark:border-slate-700">
          <span class="font-semibold text-slate-800 dark:text-slate-200 truncate pr-2">${escapeHtml(r.name)} (${Number(r.max_occupancy || 1)} guests)</span>
          <div class="flex items-center space-x-2 shrink-0">
            <span class="font-extrabold text-emerald-600 dark:text-emerald-400">৳${parseFloat(r.base_price_per_night).toFixed(0)}/nt</span>
            <button data-click="deleteRoom" data-arg0="${escapeHtml(r.id)}" title="Delete Room Type" class="text-slate-400 hover:text-red-500 text-xs transition">
              <i class="fa-solid fa-trash-can"></i>
            </button>
          </div>
        </div>
      `).join('');

      return `
        <div class="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 overflow-hidden shadow-sm hover:shadow-md transition flex flex-col">
          <div class="relative h-44 w-full overflow-hidden bg-slate-100 dark:bg-slate-800">
            <img src="${safeUrl(p.cover_image_url, 'https://images.unsplash.com/photo-1566073771259-6a8506099945?auto=format&fit=crop&w=1200&q=80')}" class="w-full h-full object-cover">
            <div class="absolute top-3 left-3 flex gap-1.5">
              ${typeBadge}
              ${p.is_published ? '<span class="text-[10px] font-bold px-2 py-0.5 rounded-full bg-emerald-500/90 text-white shadow">Live</span>' : '<span class="text-[10px] font-bold px-2 py-0.5 rounded-full bg-slate-500 text-white shadow">Unpublished</span>'}
            </div>
            <div class="absolute bottom-3 right-3 bg-black/80 text-white px-2.5 py-1 rounded-lg text-xs font-extrabold shadow backdrop-blur-xs">
              ★ ${escapeHtml(p.star_rating || '4.8')}
            </div>
          </div>
          
          <div class="p-5 flex-1 flex flex-col justify-between space-y-4">
            <div class="space-y-2">
              <h3 class="text-base font-bold text-slate-900 dark:text-white leading-tight">${safePropName}</h3>
              <p class="text-xs text-slate-500 dark:text-slate-400 line-clamp-1">${escapeHtml(p.tagline || p.address)}</p>
              <div class="flex flex-wrap items-center gap-2 text-xs text-slate-600 dark:text-slate-400">
                <span class="font-medium"><i class="fa-solid fa-location-dot text-red-500 mr-1"></i>${escapeHtml(p.city)}, ${escapeHtml(p.country)}</span>
                <span class="font-mono text-[10px] bg-slate-100 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 px-2 py-0.5 rounded text-slate-500">📍 ${parseFloat(p.latitude).toFixed(4)}, ${parseFloat(p.longitude).toFixed(4)}</span>
              </div>
            </div>

            <div class="pt-3 border-t border-slate-100 dark:border-slate-800 space-y-2">
              <div class="flex justify-between items-center text-xs font-bold text-slate-700 dark:text-slate-300">
                <span>Room Types (${(p.room_types || []).length})</span>
                <button data-click="openAddRoomModal" data-arg0="${safePid}" class="text-indigo-600 dark:text-indigo-400 hover:underline text-[11px] flex items-center gap-1 font-semibold">
                  <i class="fa-solid fa-plus text-[10px]"></i> Add Room
                </button>
              </div>
              <div class="space-y-1.5 max-h-36 overflow-y-auto">
                ${roomsList || '<p class="text-xs text-slate-400 italic py-1">No rooms added yet. Click Add Room to configure inventory.</p>'}
              </div>
            </div>

            <div class="pt-3 border-t border-slate-100 dark:border-slate-800 flex items-center justify-between gap-2">
              <div class="flex items-center gap-2">
                <button data-click="openEditPropertyModal" data-arg0="${safePid}" class="px-3 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-300 hover:border-indigo-500 hover:text-indigo-600 text-xs font-bold transition flex items-center gap-1.5">
                  <i class="fa-solid fa-pen-to-square"></i> Edit
                </button>
                <button data-click="deleteProperty" data-arg0="${safePid}" class="px-3 py-1.5 rounded-lg border border-red-200 dark:border-red-900/50 text-red-600 hover:bg-red-50 dark:hover:bg-red-950 text-xs font-bold transition flex items-center gap-1.5">
                  <i class="fa-solid fa-trash-can"></i> Delete
                </button>
              </div>
              <a href="/consumer/?journey=${isResort ? 'resort' : 'hotel'}" target="_blank" rel="noopener noreferrer" class="text-xs text-slate-500 dark:text-slate-400 hover:text-brand font-semibold flex items-center gap-1">
                <span>View on Map</span> <i class="fa-solid fa-arrow-up-right-from-square text-[10px]"></i>
              </a>
            </div>
          </div>
        </div>
      `;
    }).join('');
  } catch (e) {
    container.innerHTML = '<p class="text-xs text-red-500 py-6 text-center">Error loading properties: ' + escapeHtml(e.message) + '</p>';
  }
}

function setCoordinates(lat, lon, city, state, country) {
  document.getElementById('propLat').value = lat;
  document.getElementById('propLon').value = lon;
  if (city) document.getElementById('propCity').value = city;
  if (state) document.getElementById('propState').value = state;
  if (country) document.getElementById('propCountry').value = country;
}

const PROPERTY_PRESETS = {
  CITY_HOTEL: {
    property_type: "HOTEL",
    name: "The Grand Diplomatic Hotel Gulshan",
    tagline: "5-Star Luxury Living in the Heart of Gulshan-2 Diplomatic Zone",
    description: "Located in the prime diplomatic and upscale shopping enclave of Gulshan-2, offering skyline view suites, high-speed fiber internet, multi-cuisine fine dining, and rooftop heated infinity pool.",
    city: "Dhaka",
    state: "Dhaka Division",
    country: "Bangladesh",
    address: "Main Gulshan Avenue, Gulshan-2, Dhaka 1212",
    lat: 23.7937,
    lon: 90.4066,
    rating: 4.9,
    image: "https://images.unsplash.com/photo-1566073771259-6a8506099945?auto=format&fit=crop&w=1200&q=80",
    gallery_images: "https://images.unsplash.com/photo-1582719478250-c89cae4dc85b?auto=format&fit=crop&w=1200&q=80, https://images.unsplash.com/photo-1542314831-068cd1dbfeeb?auto=format&fit=crop&w=1200&q=80, https://images.unsplash.com/photo-1571896349842-33c89424de2d?auto=format&fit=crop&w=1200&q=80",
    amenities: "Fast Fiber WiFi, 24/7 Butler Service, Rooftop Pool, Spa & Wellness, Fine Dining",
    room_name: "Diplomatic Executive King Room",
    room_price: 195.00,
    room_guests: 2
  },
  BEACH_RESORT: {
    property_type: "RESORT",
    name: "Bhawal Forest Sanctuary & Eco-Resort",
    tagline: "Secluded Forest Water Villas & Sal Forest Canopy Trails",
    description: "A luxurious eco-sanctuary set amidst 65 acres of tranquil green forests in Gazipur, just north of Dhaka. Features private overwater villas, infinity pools facing panoramic sunsets, organic spa therapies, and nature walks.",
    city: "Dhaka",
    state: "Dhaka Division",
    country: "Bangladesh",
    address: "Bhawal National Park Road, Gazipur, Dhaka 1700",
    lat: 24.0850,
    lon: 90.3950,
    rating: 4.8,
    image: "https://images.unsplash.com/photo-1540555700478-4be289fbecef?auto=format&fit=crop&w=1200&q=80",
    gallery_images: "https://images.unsplash.com/photo-1571003123894-1f0594d2b5d9?auto=format&fit=crop&w=1200&q=80, https://images.unsplash.com/photo-1520250497591-112f2f40a3f4?auto=format&fit=crop&w=1200&q=80, https://images.unsplash.com/photo-1582719508461-905c673771fd?auto=format&fit=crop&w=1200&q=80",
    amenities: "Private Lake Access, Forest Infinity Pool, Birdwatching Trails, Ayurvedic Spa, Organic Bengali Cuisine",
    room_name: "Forest Water Villa",
    room_price: 320.00,
    room_guests: 3
  },
  MOUNTAIN_RESORT: {
    property_type: "RESORT",
    name: "Padma Riverside Retreat & Water Chalets",
    tagline: "Panoramic River Vistas & Floating Cottage Serenity",
    description: "Perched along the scenic banks of the Padma River near Mawa. Experience guided sunset boat tours, traditional hilsa dining, riverside yoga decks, and starlit river breezes.",
    city: "Dhaka",
    state: "Dhaka Division",
    country: "Bangladesh",
    address: "Padma Bridge Riverside Expressway, Mawa, Dhaka 1530",
    lat: 23.4750,
    lon: 90.3150,
    rating: 4.8,
    image: "https://images.unsplash.com/photo-1582719508461-905c673771fd?auto=format&fit=crop&w=1200&q=80",
    gallery_images: "https://images.unsplash.com/photo-1566073771259-6a8506099945?auto=format&fit=crop&w=1200&q=80, https://images.unsplash.com/photo-1520250497591-112f2f40a3f4?auto=format&fit=crop&w=1200&q=80, https://images.unsplash.com/photo-1571003123894-1f0594d2b5d9?auto=format&fit=crop&w=1200&q=80",
    amenities: "Floating Chalets, Riverboat Excursions, Yoga Deck, Fresh River Dining, Sunset Lounge",
    room_name: "Padma River Panorama Suite",
    room_price: 260.00,
    room_guests: 2
  },
  HERITAGE_HOTEL: {
    property_type: "HOTEL",
    name: "The Heritage Palace Hotel Dhaka",
    tagline: "Mughal Architectural Splendor Surrounded by Landscaped Gardens",
    description: "Designed in the grand tradition of Bengal and Mughal architecture in Ramna. Boasting opulent arches, private butler service, authentic Bengali banquet dining, and serene lakefront gardens.",
    city: "Dhaka",
    state: "Dhaka Division",
    country: "Bangladesh",
    address: "107 Kazi Nazrul Islam Avenue, Ramna, Dhaka 1000",
    lat: 23.7431,
    lon: 90.3980,
    rating: 4.9,
    image: "https://images.unsplash.com/photo-1520250497591-112f2f40a3f4?auto=format&fit=crop&w=1200&q=80",
    gallery_images: "https://images.unsplash.com/photo-1542314831-068cd1dbfeeb?auto=format&fit=crop&w=1200&q=80, https://images.unsplash.com/photo-1582719478250-c89cae4dc85b?auto=format&fit=crop&w=1200&q=80, https://images.unsplash.com/photo-1566073771259-6a8506099945?auto=format&fit=crop&w=1200&q=80",
    amenities: "Royal Butler Service, Traditional Dining, Heritage Gallery, Luxury Limousine, Spa & Salon",
    room_name: "Royal Bengal Premier Suite",
    room_price: 380.00,
    room_guests: 2
  }
};

function applyPropertyPreset(key) {
  const p = PROPERTY_PRESETS[key];
  if (!p) return;
  document.getElementById('propType').value = p.property_type;
  document.getElementById('propName').value = p.name;
  document.getElementById('propTagline').value = p.tagline;
  document.getElementById('propDescription').value = p.description;
  document.getElementById('propCity').value = p.city;
  document.getElementById('propState').value = p.state;
  document.getElementById('propCountry').value = p.country;
  document.getElementById('propAddress').value = p.address;
  document.getElementById('propLat').value = p.lat;
  document.getElementById('propLon').value = p.lon;
  document.getElementById('propRating').value = p.rating;
  document.getElementById('propImage').value = p.image;
  document.getElementById('propAmenities').value = p.amenities;
  document.getElementById('propGalleryImages').value = p.gallery_images || '';
  document.getElementById('defaultRoomName').value = p.room_name;
  document.getElementById('defaultRoomPrice').value = p.room_price;
  document.getElementById('defaultRoomGuests').value = p.room_guests;
}

function openCreatePropertyWithPreset(type) {
  openCreatePropertyModal();
  if (type === 'RESORT') {
    applyPropertyPreset('BEACH_RESORT');
  } else {
    applyPropertyPreset('CITY_HOTEL');
  }
  showSection('properties');
}

function openCreatePropertyModal() {
  document.getElementById('propertyModalTitle').innerText = "Add New Property";
  document.getElementById('propertySubmitText').innerText = "Create Property";
  document.getElementById('propEditId').value = "";
  document.getElementById('propertyForm').reset();
  document.getElementById('propGalleryImages').value = "";
  document.getElementById('createRoomFields').classList.remove('hidden');
  document.getElementById('propertyModal').classList.remove('hidden');
}

function openEditPropertyModal(propId) {
  const prop = cachedProperties.find(p => p.id === propId);
  if (!prop) return;

  document.getElementById('propertyModalTitle').innerText = `Edit: ${prop.name}`;
  document.getElementById('propertySubmitText').innerText = "Save Changes";
  document.getElementById('propEditId').value = prop.id;
  document.getElementById('propType').value = prop.property_type;
  document.getElementById('propName').value = prop.name || '';
  document.getElementById('propTagline').value = prop.tagline || '';
  document.getElementById('propDescription').value = prop.description || '';
  document.getElementById('propCity').value = prop.city || '';
  document.getElementById('propState').value = prop.state || '';
  document.getElementById('propCountry').value = prop.country || '';
  document.getElementById('propAddress').value = prop.address || '';
  document.getElementById('propLat').value = prop.latitude || '';
  document.getElementById('propLon').value = prop.longitude || '';
  document.getElementById('propRating').value = prop.star_rating || 4.5;
  document.getElementById('propImage').value = prop.cover_image_url || '';
  document.getElementById('propAmenities').value = (prop.amenities || []).join(', ');
  document.getElementById('propGalleryImages').value = (prop.gallery_images || []).join(', ');
  // Hide initial room field during edit
  document.getElementById('createRoomFields').classList.add('hidden');
  document.getElementById('propertyModal').classList.remove('hidden');
}

function closePropertyModal() {
  document.getElementById('propertyModal').classList.add('hidden');
}

async function handlePropertySubmit(e) {
  e.preventDefault();
  const editId = document.getElementById('propEditId').value;
  const isEditing = !!editId;

  const amenitiesStr = document.getElementById('propAmenities').value || '';
  const amenitiesList = amenitiesStr.split(',').map(s => s.trim()).filter(Boolean);

  const galleryStr = document.getElementById('propGalleryImages').value || '';
  const galleryList = galleryStr.split(',').map(s => s.trim()).filter(Boolean);

  const payload = {
    property_type: document.getElementById('propType').value,
    name: document.getElementById('propName').value.trim(),
    tagline: document.getElementById('propTagline').value.trim(),
    description: document.getElementById('propDescription').value.trim(),
    city: document.getElementById('propCity').value.trim(),
    state: document.getElementById('propState').value.trim() || null,
    country: document.getElementById('propCountry').value.trim(),
    address: document.getElementById('propAddress').value.trim(),
    latitude: parseFloat(document.getElementById('propLat').value),
    longitude: parseFloat(document.getElementById('propLon').value),
    star_rating: parseFloat(document.getElementById('propRating').value) || 4.5,
    cover_image_url: document.getElementById('propImage').value.trim(),
    gallery_images: galleryList.length > 0 ? galleryList : [document.getElementById('propImage').value.trim()],
    amenities: amenitiesList,
    is_published: true,
  };

  const submitBtn = document.getElementById('propertySubmitBtn');
  submitBtn.disabled = true;
  submitBtn.classList.add('opacity-50');

  try {
    if (isEditing) {
      // PATCH Property
      const res = await fetch(`${API_BASE}/vendor/properties/${encodeURIComponent(editId)}`, {
        method: 'PATCH',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(payload)
      });
      if (!res.ok) {
        const err = await res.json();
        throw new Error(err.detail || "Failed to update property");
      }
      alert("Property updated successfully!");
    } else {
      // POST Property
      const res = await fetch(`${API_BASE}/vendor/properties`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(payload)
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.detail || "Failed to create property");

      const newPropId = json.data.id;

      // Also create initial room type
      const roomName = document.getElementById('defaultRoomName').value.trim() || "Standard Room";
      const roomPrice = parseFloat(document.getElementById('defaultRoomPrice').value) || 180.0;
      const roomGuests = parseInt(document.getElementById('defaultRoomGuests').value) || 2;
      const initialRoomImages = galleryList.length > 0 ? [galleryList[0]] : [payload.cover_image_url];

      const roomRes = await fetch(`${API_BASE}/vendor/rooms`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          property_id: newPropId,
          name: roomName,
          base_price_per_night: roomPrice,
          max_occupancy: roomGuests,
          bed_configuration: "1 King Bed",
          amenities: ["WiFi", "En-suite Bath"],
          images: initialRoomImages,
          is_active: true
        })
      });
      const roomJson = await roomRes.json();

      if (roomRes.ok && roomJson.data && roomJson.data.id) {
        // Auto-provision 365 days of allocation for this new room
        const today = new Date();
        const startStr = today.toISOString().split('T')[0];
        const end = new Date(today);
        end.setDate(today.getDate() + 365);
        const endStr = end.toISOString().split('T')[0];

        await fetch(`${API_BASE}/vendor/allocations/batch`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({
            room_type_id: roomJson.data.id,
            start_date: startStr,
            end_date: endStr,
            total_allocated: 10,
            rate_multiplier: 1.0,
            is_closed: false
          })
        }).catch(console.warn);
      }

      alert(`Property '${payload.name}' created with room and 365-day inventory!`);
    }

    closePropertyModal();
    await loadProperties();
    await loadAllocations();
  } catch (err) {
    alert("Error: " + err.message);
  } finally {
    submitBtn.disabled = false;
    submitBtn.classList.remove('opacity-50');
  }
}

async function deleteProperty(propId, propName) {
  const prop = cachedProperties.find(p => p.id === propId);
  const resolvedName = propName || (prop ? prop.name : 'this property');
  if (!confirm(`Are you sure you want to delete '${resolvedName}'? It will be unpublished from the consumer app and map.`)) {
    return;
  }
  try {
    const res = await fetch(`${API_BASE}/vendor/properties/${encodeURIComponent(propId)}`, {
      method: 'DELETE',
      credentials: 'same-origin'
    });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || "Failed to delete property");
    }
    alert(`Property '${resolvedName}' successfully deleted.`);
    await loadProperties();
    await loadAllocations();
  } catch (err) {
    alert("Error deleting property: " + err.message);
  }
}

function openAddRoomModal(propId, propName) {
  const prop = cachedProperties.find(p => p.id === propId);
  const resolvedName = propName || (prop ? prop.name : 'Property');
  document.getElementById('roomPropId').value = propId;
  document.getElementById('roomModalSubtitle').innerText = `Adding room to: ${resolvedName}`;
  document.getElementById('roomForm').reset();
  document.getElementById('addRoomImages').value = '';
  document.getElementById('roomModal').classList.remove('hidden');
}

function closeRoomModal() {
  document.getElementById('roomModal').classList.add('hidden');
}

async function handleRoomSubmit(e) {
  e.preventDefault();
  const propId = document.getElementById('roomPropId').value;
  const name = document.getElementById('addRoomName').value.trim();
  const price = parseFloat(document.getElementById('addRoomPrice').value);
  const guests = parseInt(document.getElementById('addRoomGuests').value) || 2;
  const bed = document.getElementById('addRoomBed').value.trim() || "1 King Bed";
  const imagesStr = document.getElementById('addRoomImages').value || '';
  const imagesList = imagesStr.split(',').map(s => s.trim()).filter(Boolean);

  try {
    const res = await fetch(`${API_BASE}/vendor/rooms`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        property_id: propId,
        name: name,
        base_price_per_night: price,
        max_occupancy: guests,
        bed_configuration: bed,
        amenities: ["Air Conditioning", "WiFi", "En-suite Bath"],
        images: imagesList,
        is_active: true
      })
    });
    const json = await res.json();
    if (!res.ok) throw new Error(json.detail || "Failed to add room type");

    // Seed 365 days of allocation
    const today = new Date();
    const startStr = today.toISOString().split('T')[0];
    const end = new Date(today);
    end.setDate(today.getDate() + 365);
    const endStr = end.toISOString().split('T')[0];

    await fetch(`${API_BASE}/vendor/allocations/batch`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        room_type_id: json.data.id,
        start_date: startStr,
        end_date: endStr,
        total_allocated: 8,
        rate_multiplier: 1.0,
        is_closed: false
      })
    }).catch(console.warn);

    alert(`Room type '${name}' added with 365-day inventory!`);
    closeRoomModal();
    await loadProperties();
    await loadAllocations();
  } catch (err) {
    alert("Error adding room: " + err.message);
  }
}

async function deleteRoom(roomId, roomName) {
  let resolvedName = roomName;
  if (!resolvedName) {
    for (const p of cachedProperties) {
      const r = (p.room_types || []).find(rt => rt.id === roomId);
      if (r) { resolvedName = r.name; break; }
    }
  }
  resolvedName = resolvedName || 'this room';
  if (!confirm(`Are you sure you want to delete room '${resolvedName}'?`)) return;
  try {
    const res = await fetch(`${API_BASE}/vendor/rooms/${encodeURIComponent(roomId)}`, {
      method: 'DELETE',
      credentials: 'same-origin'
    });
    if (!res.ok) throw new Error("Failed to delete room");
    alert(`Room '${resolvedName}' deleted.`);
    await loadProperties();
    await loadAllocations();
  } catch (err) {
    alert("Error: " + err.message);
  }
}

const GUIDE_PRESETS = {
  HERITAGE: {
    full_name: "Vikram Joshi",
    headline: "Heritage Architect & Old City Storyteller",
    bio: "Specializing in 16th-century fortress architecture, hidden stepwells, and royal palace histories. Over 10 years guiding historians, authors, and curious travelers.",
    daily_rate: 120.00,
    hourly_rate: 25.00,
    years_of_experience: 8,
    languages: "English, Hindi, Kannada",
    specialties: "Heritage Architecture, Photography Walks, Secret Alleyways",
    photo: "https://images.unsplash.com/photo-1507003211169-0a1dd7228f2d?auto=format&fit=crop&w=300&q=80"
  },
  SCUBA: {
    full_name: "Ananya Nair",
    headline: "PADI Divemaster & Marine Biologist Naturalist",
    bio: "Passionate coastal guide with 500+ logged dives. Specializes in coral reef ecology, shipwreck exploration, night bioluminescence dives, and ocean conservation tours.",
    daily_rate: 180.00,
    hourly_rate: 40.00,
    years_of_experience: 6,
    languages: "English, Hindi, Malayalam",
    specialties: "Scuba Diving, Coral Reef Conservation, Underwater Photography",
    photo: "https://images.unsplash.com/photo-1534528741775-53994a69daeb?auto=format&fit=crop&w=300&q=80"
  },
  TREKKING: {
    full_name: "Rohan Deshmukh",
    headline: "Western Ghats Wilderness & Birding Naturalist",
    bio: "Certified wilderness mountaineer leading offbeat rainforest treks, endemic bird-watching expeditions, and sunrise peak ascents across southern ghats.",
    daily_rate: 140.00,
    hourly_rate: 30.00,
    years_of_experience: 7,
    languages: "English, Hindi, Marathi",
    specialties: "High-Altitude Trekking, Wildlife & Birding, Survival Camping",
    photo: "https://images.unsplash.com/photo-1500648767791-00dcc994a43e?auto=format&fit=crop&w=300&q=80"
  }
};

function setGuideAvatar(url) {
  document.getElementById('guidePhotoUrl').value = url;
}

function applyGuidePreset(key) {
  const g = GUIDE_PRESETS[key];
  if (!g) return;
  document.getElementById('guideFullName').value = g.full_name;
  document.getElementById('guideHeadline').value = g.headline;
  document.getElementById('guideBio').value = g.bio;
  document.getElementById('guideDailyRate').value = g.daily_rate;
  document.getElementById('guideHourlyRate').value = g.hourly_rate;
  document.getElementById('guideExperience').value = g.years_of_experience;
  document.getElementById('guideLanguages').value = g.languages;
  document.getElementById('guideSpecialties').value = g.specialties;
  document.getElementById('guidePhotoUrl').value = g.photo;
}

async function openCreateGuideModal() {
  // Reset form & apply default preset
  document.getElementById('guideForm').reset();
  document.getElementById('guideEditId').value = '';
  document.getElementById('guideModalTitle').innerText = 'Register Certified Local Guide';
  document.getElementById('guideSubmitText').innerText = 'Register & Activate Guide';
  applyGuidePreset('HERITAGE');

  // Populate resort dropdown
  const select = document.getElementById('guideResortSelect');
  select.innerHTML = '<option value="">Independent (No specific resort)</option>';
  
  // Look for resorts in cached properties
  const resorts = cachedProperties.filter(p => p.property_type === 'RESORT');
  if (resorts.length > 0) {
    resorts.forEach(r => {
      const opt = document.createElement('option');
      opt.value = r.id;
      opt.innerText = `🏝️ ${r.name} (${r.city})`;
      select.appendChild(opt);
    });
  } else {
    try {
      const res = await fetch(`${API_BASE}/resorts`);
      const json = await res.json();
      if (json.data && json.data.length > 0) {
        json.data.forEach(r => {
          const opt = document.createElement('option');
          opt.value = r.id;
          opt.innerText = `🏝️ ${r.name} (${r.city})`;
          select.appendChild(opt);
        });
      }
    } catch(e) {
      console.warn("Could not fetch resorts for dropdown:", e);
    }
  }

  document.getElementById('guideModal').classList.remove('hidden');
}

function closeGuideModal() {
  document.getElementById('guideModal').classList.add('hidden');
}

async function handleGuideSubmit(e) {
  e.preventDefault();
  const submitBtn = document.getElementById('guideSubmitBtn');
  const submitText = document.getElementById('guideSubmitText');
  submitBtn.disabled = true;
  submitBtn.classList.add('opacity-50');

  const editId = document.getElementById('guideEditId').value;
  const isEditing = !!editId;
  submitText.innerText = isEditing ? 'Saving...' : 'Registering...';

  const resortIdVal = document.getElementById('guideResortSelect').value;
  const languagesStr = document.getElementById('guideLanguages').value || 'English';
  const specialtiesStr = document.getElementById('guideSpecialties').value || 'Tours';

  try {
    if (isEditing) {
      // PATCH existing guide
      const payload = {
        full_name: document.getElementById('guideFullName').value.trim(),
        headline: document.getElementById('guideHeadline').value.trim(),
        bio: document.getElementById('guideBio').value.trim(),
        daily_rate: parseFloat(document.getElementById('guideDailyRate').value) || 120.0,
        hourly_rate: parseFloat(document.getElementById('guideHourlyRate').value) || 25.0,
        years_of_experience: parseInt(document.getElementById('guideExperience').value) || 3,
        languages: languagesStr.split(',').map(s => s.trim()).filter(Boolean),
        specialties: specialtiesStr.split(',').map(s => s.trim()).filter(Boolean),
        profile_photo_url: document.getElementById('guidePhotoUrl').value.trim(),
        resort_id: resortIdVal ? resortIdVal : null
      };
      const res = await fetch(`${API_BASE}/guides/${encodeURIComponent(editId)}`, {
        method: 'PATCH',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(payload)
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.detail || 'Failed to update guide');
      alert(`✅ Guide updated successfully!`);
    } else {
      // POST new guide
      const payload = {
        full_name: document.getElementById('guideFullName').value.trim(),
        headline: document.getElementById('guideHeadline').value.trim(),
        bio: document.getElementById('guideBio').value.trim(),
        daily_rate: parseFloat(document.getElementById('guideDailyRate').value) || 120.0,
        hourly_rate: parseFloat(document.getElementById('guideHourlyRate').value) || 25.0,
        years_of_experience: parseInt(document.getElementById('guideExperience').value) || 3,
        languages: languagesStr.split(',').map(s => s.trim()).filter(Boolean),
        specialties: specialtiesStr.split(',').map(s => s.trim()).filter(Boolean),
        profile_photo_url: document.getElementById('guidePhotoUrl').value.trim(),
        is_verified: document.getElementById('guideVerified').checked,
        resort_id: resortIdVal ? resortIdVal : null
      };
      const res = await fetch(`${API_BASE}/guides`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(payload)
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.detail || 'Failed to register guide');
      alert(`✅ Guide '${payload.full_name}' registered successfully!\nStatus: Certified with 90-day open calendar.`);
    }
    closeGuideModal();
    showSection('guides');
    await loadGuideRoster();
  } catch(err) {
    alert('Error: ' + err.message);
  } finally {
    submitBtn.disabled = false;
    submitBtn.classList.remove('opacity-50');
    submitText.innerText = 'Register & Activate Guide';
  }
}

async function loadGuideRoster() {
  const container = document.getElementById('guideRosterList');
  try {
    const res = await fetch(`${API_BASE}/guides`, {
      credentials: 'same-origin'
    });
    const json = await res.json();
    const guides = json.data || [];
    cachedGuides = guides;

    if (guides.length === 0) {
      container.innerHTML = `
        <div class="text-center py-12 px-4 rounded-2xl border-2 border-dashed border-slate-200 dark:border-slate-800 space-y-3">
          <div class="w-12 h-12 rounded-2xl bg-amber-500/10 text-amber-500 flex items-center justify-center mx-auto text-xl">
            <i class="fa-solid fa-compass"></i>
          </div>
          <h4 class="font-bold text-slate-800 dark:text-white text-base">No Local Guides Registered Yet</h4>
          <p class="text-xs text-slate-500 dark:text-slate-400 max-w-sm mx-auto">Register certified local guides to unlock Local Guide Bundling with your resort bookings.</p>
          <button data-click="openCreateGuideModal" class="px-4 py-2 bg-amber-500 hover:bg-amber-600 text-slate-950 font-black rounded-xl text-xs shadow transition">
            + Register First Guide
          </button>
        </div>
      `;
      return;
    }

    container.innerHTML = guides.map(g => `
      <div class="flex flex-col sm:flex-row sm:items-center justify-between p-4 rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-800/40 hover:border-amber-400/50 transition gap-4 shadow-sm">
        <div class="flex items-start sm:items-center space-x-3.5">
          <img src="${safeUrl(g.profile_photo_url, 'https://images.unsplash.com/photo-1507003211169-0a1dd7228f2d?auto=format&fit=crop&w=300&q=80')}" class="w-12 h-12 rounded-2xl object-cover border border-slate-200 dark:border-slate-700 shadow-sm flex-shrink-0">
          <div class="space-y-1">
            <div class="flex items-center gap-2">
              <h4 class="text-sm font-bold text-slate-900 dark:text-white">${escapeHtml(g.full_name)}</h4>
              ${g.is_verified ? '<span class="inline-flex items-center gap-1 text-[10px] font-bold px-2 py-0.5 rounded-full bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border border-emerald-500/20"><i class="fa-solid fa-shield-check"></i> Certified</span>' : '<span class="inline-flex items-center gap-1 text-[10px] font-bold px-2 py-0.5 rounded-full bg-amber-500/10 text-amber-600 border border-amber-500/20">Pending</span>'}
            </div>
            <p class="text-xs text-slate-600 dark:text-slate-300 font-medium line-clamp-1">${escapeHtml(g.headline)}</p>
            <div class="flex flex-wrap items-center gap-2 text-[11px] pt-0.5">
              <span class="font-extrabold text-amber-600 dark:text-amber-400">৳${escapeHtml(g.daily_rate)} / day</span>
              <span class="text-slate-400">•</span>
              <span class="text-slate-500 dark:text-slate-400 font-mono">🗣️ ${escapeHtml((g.languages || []).join(', '))}</span>
              <span class="text-slate-400">•</span>
              <span class="text-slate-500 dark:text-slate-400">★ ${escapeHtml(g.rating || '5.0')} (${Number(g.review_count || 0)} reviews)</span>
            </div>
            <div class="flex flex-wrap gap-1 pt-1">
              ${(g.specialties || []).map(s => `<span class="text-[10px] px-2 py-0.5 rounded-md bg-slate-100 dark:bg-slate-700/60 text-slate-600 dark:text-slate-300 border border-slate-200/50 dark:border-slate-700 font-medium">${escapeHtml(s)}</span>`).join('')}
            </div>
          </div>
        </div>
        <div class="flex items-center gap-2 self-end sm:self-center flex-shrink-0">
          <button data-click="openEditGuideModal" data-arg0="${escapeHtml(g.id)}" class="px-3 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-300 hover:border-amber-500 hover:text-amber-600 text-xs font-bold transition flex items-center gap-1.5">
            <i class="fa-solid fa-pen-to-square"></i> Edit
          </button>
          <button data-click="deleteGuide" data-arg0="${escapeHtml(g.id)}" class="px-3 py-1.5 rounded-lg border border-red-200 dark:border-red-900/50 text-red-600 hover:bg-red-50 dark:hover:bg-red-950 text-xs font-bold transition flex items-center gap-1.5">
            <i class="fa-solid fa-trash-can"></i> Delete
          </button>
          <span class="text-[11px] font-bold px-3 py-1.5 rounded-xl ${g.is_verified ? 'bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800' : 'bg-amber-50 dark:bg-amber-950/60 text-amber-700 dark:text-amber-300 border border-amber-200 dark:border-amber-800'}">
            ${g.is_verified ? '<i class="fa-solid fa-shield-check text-xs mr-1"></i> Certified' : '<i class="fa-solid fa-clock text-xs mr-1"></i> Pending'}
          </span>
        </div>
      </div>
    `).join('');
  } catch (e) {
    container.innerHTML = '<p class="text-xs text-slate-400">Error loading guides: ' + escapeHtml(e.message) + '</p>';
  }
}

let cachedGuides = [];

async function openEditGuideModal(guideId) {
  const guide = cachedGuides.find(g => g.id === guideId);
  if (!guide) {
    alert('Guide not found in cache. Please refresh the page.');
    return;
  }
  document.getElementById('guideForm').reset();
  document.getElementById('guideEditId').value = guide.id;
  document.getElementById('guideModalTitle').innerText = `Edit: ${guide.full_name}`;
  document.getElementById('guideSubmitText').innerText = 'Save Changes';
  document.getElementById('guideFullName').value = guide.full_name || '';
  document.getElementById('guideHeadline').value = guide.headline || '';
  document.getElementById('guideBio').value = guide.bio || '';
  document.getElementById('guideDailyRate').value = guide.daily_rate || 120;
  document.getElementById('guideHourlyRate').value = guide.hourly_rate || 25;
  document.getElementById('guideExperience').value = guide.years_of_experience || 3;
  document.getElementById('guideLanguages').value = (guide.languages || []).join(', ');
  document.getElementById('guideSpecialties').value = (guide.specialties || []).join(', ');
  document.getElementById('guidePhotoUrl').value = guide.profile_photo_url || '';

  // Populate resort dropdown
  const select = document.getElementById('guideResortSelect');
  select.innerHTML = '<option value="">Independent (No specific resort)</option>';
  const resorts = cachedProperties.filter(p => p.property_type === 'RESORT');
  if (resorts.length > 0) {
    resorts.forEach(r => {
      const opt = document.createElement('option');
      opt.value = r.id;
      opt.innerText = `🏝️ ${r.name} (${r.city})`;
      select.appendChild(opt);
    });
  } else {
    try {
      const res = await fetch(`${API_BASE}/resorts`);
      const json = await res.json();
      if (json.data && json.data.length > 0) {
        json.data.forEach(r => {
          const opt = document.createElement('option');
          opt.value = r.id;
          opt.innerText = `🏝️ ${r.name} (${r.city})`;
          select.appendChild(opt);
        });
      }
    } catch(e) { console.warn(e); }
  }

  // Pre-select linked resort if known
  if (guide.associated_resort_ids && guide.associated_resort_ids.length > 0) {
    select.value = guide.associated_resort_ids[0];
  }

  document.getElementById('guideModal').classList.remove('hidden');
}

async function deleteGuide(guideId, guideName) {
  const guide = cachedGuides.find(g => g.id === guideId);
  const resolvedName = guideName || (guide ? guide.full_name : 'this guide');
  if (!confirm(`Are you sure you want to remove guide '${resolvedName}'?\nThis will unlink them from all resorts and delete their availability calendar.`)) return;
  try {
    const res = await fetch(`${API_BASE}/guides/${encodeURIComponent(guideId)}`, {
      method: 'DELETE',
      credentials: 'same-origin'
    });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || 'Failed to delete guide');
    }
    alert(`Guide '${resolvedName}' removed successfully.`);
    await loadGuideRoster();
  } catch (err) {
    alert('Error deleting guide: ' + err.message);
  }
}

function showSection(section) {
  ['allocations', 'properties', 'guides'].forEach(s => {
    document.getElementById(`section-${s}`).classList.add('hidden');
    document.getElementById(`nav-${s}`).className = "w-full flex items-center space-x-3 px-4 py-2.5 rounded-xl text-sm font-semibold text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 transition";
  });
  document.getElementById(`section-${section}`).classList.remove('hidden');
  document.getElementById(`nav-${section}`).className = "w-full flex items-center space-x-3 px-4 py-2.5 rounded-xl text-sm font-semibold bg-teal-50 dark:bg-teal-950 text-teal-800 dark:text-teal-300 border border-teal-200 dark:border-teal-800";
}

async function openAllocationModal() {
  // For demonstration, we will auto-submit a batch allocation for the first room type of the vendor
  try {
    const propRes = await fetch(`${API_BASE}/vendor/properties`, {
      credentials: 'same-origin'
    });
    const propData = await propRes.json();
    
    if (!propData.data || propData.data.length === 0 || propData.data[0].room_types.length === 0) {
       alert("No room types available to allocate.");
       return;
    }
    
    const targetRoomId = propData.data[0].room_types[0].id;
    
    const today = new Date();
    const startStr = today.toISOString().split('T')[0];
    const end = new Date(today);
    end.setDate(today.getDate() + 7);
    const endStr = end.toISOString().split('T')[0];

    // Let's ask the user how many rooms to allocate via a prompt
    const quota = prompt(`How many rooms per day do you want to allocate for ${propData.data[0].room_types[0].name}?`, "5");
    if (quota === null) return; // User cancelled
    
    const payload = {
        room_type_id: targetRoomId,
        start_date: startStr,
        end_date: endStr,
        total_allocated: parseInt(quota),
        rate_multiplier: 1.25, // Let's pretend it's peak season
        is_closed: false
    };

    const res = await fetch(`${API_BASE}/vendor/allocations/batch`, {
      method: 'POST',
      headers: { 
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload)
    });
    
    if (res.ok) {
       alert(`Successfully updated batch allocations for next 7 days!`);
       loadAllocations(); // Reload the table!
    } else {
       const errData = await res.json();
       alert(`Error: ${JSON.stringify(errData)}`);
    }

  } catch(e) {
      alert("Error submitting batch: " + e.message);
  }
}

window.onload = initVendorPortal;

window.PlanePortal && window.PlanePortal.init('vendor', { applyGuidePreset, applyPropertyPreset, closeGuideModal, closePropertyModal, closeRoomModal, closeVendorAuthModal, deleteGuide, deleteProperty, deleteRoom, handleGuideSubmit, handlePropertySubmit, handleRoomSubmit, handleVendorCustomLogin, handleVendorLogout, openAddRoomModal, openAllocationModal, openCreateGuideModal, openCreatePropertyModal, openCreatePropertyWithPreset, openEditGuideModal, openEditPropertyModal, openVendorAuthModal, setCoordinates, setGuideAvatar, showSection, toggleTheme });
