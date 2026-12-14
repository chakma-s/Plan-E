const API_BASE = (window.location.port === "80" || window.location.port === "" || window.location.port === "443" || window.location.port === "8000")
  ? "/api/v1"
  : `${window.location.protocol}//${window.location.hostname || "127.0.0.1"}:8000/api/v1`;

let currentAdminUser = null;
let allProperties = [];
let currentTypeFilter = "";
let activeRoomsProperty = null;
let pendingDeletePropertyId = null;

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

// Theme Switcher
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

// Sync theme icon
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

// Toast Helper
function showToast(message, type = 'success') {
  const toast = document.getElementById('toastNotification');
  const icon = document.getElementById('toastIcon');
  const text = document.getElementById('toastMessage');

  text.innerText = message;
  if (type === 'success') {
    toast.className = 'fixed bottom-6 right-6 z-50 flex items-center space-x-2.5 px-4 py-3 rounded-2xl text-xs font-bold shadow-2xl bg-emerald-600 text-white transition-all duration-300';
    icon.className = 'fa-solid fa-circle-check';
  } else {
    toast.className = 'fixed bottom-6 right-6 z-50 flex items-center space-x-2.5 px-4 py-3 rounded-2xl text-xs font-bold shadow-2xl bg-rose-600 text-white transition-all duration-300';
    icon.className = 'fa-solid fa-triangle-exclamation';
  }

  toast.style.transform = 'translateY(0)';
  toast.style.opacity = '1';

  setTimeout(() => {
    toast.style.transform = 'translateY(6rem)';
    toast.style.opacity = '0';
  }, 3500);
}

// Admin Auth Modals
function openAdminAuthModal() {
  const errEl = document.getElementById('adminLoginError');
  if (errEl) errEl.classList.add('hidden');
  document.getElementById('adminAuthModal').classList.remove('hidden');
}

function closeAdminAuthModal() {
  document.getElementById('adminAuthModal').classList.add('hidden');
}

function updateAdminUI() {
  const loggedInSection = document.getElementById('adminLoggedInSection');
  const loggedOutBtn = document.getElementById('adminLoggedOutBtn');
  const userLabel = document.getElementById('adminUserLabel');
  const emailLabel = document.getElementById('adminEmailLabel');

  if (currentAdminUser) {
    if (loggedInSection) loggedInSection.classList.remove('hidden');
    if (loggedOutBtn) loggedOutBtn.classList.add('hidden');
    if (userLabel) userLabel.innerText = currentAdminUser.full_name;
    if (emailLabel) emailLabel.innerText = currentAdminUser.email;
  } else {
    if (loggedInSection) loggedInSection.classList.add('hidden');
    if (loggedOutBtn) loggedOutBtn.classList.remove('hidden');
  }
}

async function handleAdminLogout(silent = false) {
  const wasSignedIn = Boolean(currentAdminUser);
  currentAdminUser = null;
  updateAdminUI();
  if (wasSignedIn && !silent) {
    try {
      await fetch(`${API_BASE}/auth/logout`, {
        method: 'POST',
        credentials: 'same-origin'
      });
    } catch (_) {}
  }
  document.getElementById('metric-volume').innerText = "৳0.00";
  document.getElementById('metric-revenue').innerText = "৳0.00";
  document.getElementById('metric-properties').innerText = "0";
  document.getElementById('metric-hotels').innerText = "0";
  document.getElementById('metric-resorts').innerText = "0";
  document.getElementById('adminPropertiesTableBody').innerHTML = `
    <tr><td colspan="5" class="px-6 py-12 text-center text-slate-400 font-semibold"><i class="fa-solid fa-lock text-slate-300 dark:text-slate-600 text-2xl mb-2 block"></i>Signed out. Click "Sign In Admin" above to manage properties.</td></tr>
  `;
  document.getElementById('guideAdminTableBody').innerHTML = `
    <tr><td colspan="7" class="px-6 py-10 text-center text-slate-400 font-semibold"><i class="fa-solid fa-lock text-slate-300 dark:text-slate-600 text-2xl mb-2 block"></i>Signed out. Click "Sign In Admin" above to authenticate.</td></tr>
  `;
}

async function loginAsAdmin(email, password) {
  const errEl = document.getElementById('adminLoginError');
  if (errEl) errEl.classList.add('hidden');
  try {
    const res = await fetch(`${API_BASE}/auth/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: email.trim(), password: password })
    });
    const json = await res.json();
    if (!res.ok || !json.data) {
      throw new Error(json.detail || "Authentication failed. Check credentials.");
    }
    if (json.data.user.role !== 'ADMIN') {
      throw new Error("Access Denied: Account is not authorized as an Administrator.");
    }
    currentAdminUser = json.data.user;

    updateAdminUI();
    closeAdminAuthModal();
    loadAdminData();
    showToast("Administrator session authenticated.", "success");
    return true;
  } catch (e) {
    console.error("Admin login failed:", e);
    if (errEl) {
      errEl.innerText = e.message || "Failed to authenticate administrator.";
      errEl.classList.remove('hidden');
    }
    return false;
  }
}

async function handleAdminCustomLogin(e) {
  e.preventDefault();
  const email = document.getElementById('adminLoginEmail').value;
  const password = document.getElementById('adminLoginPassword').value;
  const btn = document.getElementById('adminLoginSubmitBtn');
  const orig = btn.innerText;
  btn.innerText = "Authenticating...";
  btn.disabled = true;
  try {
    await loginAsAdmin(email, password);
  } finally {
    btn.innerText = orig;
    btn.disabled = false;
  }
}

async function initAdmin() {
  try {
    const meRes = await fetch(`${API_BASE}/auth/me`, {
      credentials: 'same-origin'
    });
    if (meRes.ok) {
      const meJson = await meRes.json();
      if (meJson.data && meJson.data.role === 'ADMIN') {
        currentAdminUser = meJson.data;
        updateAdminUI();
        loadAdminData();
        return;
      }
    }
  } catch (e) {
    console.warn("Session validation failed:", e);
  }
  await handleAdminLogout(true);
  openAdminAuthModal();
}

function loadAdminData() {
  loadAdminOverview();
  loadAdminProperties();
  loadAdminGuides();
}

async function loadAdminOverview() {
  try {
    const res = await fetch(`${API_BASE}/admin/overview`, {
      credentials: 'same-origin'
    });
    const json = await res.json();
    const d = json.data;
    document.getElementById('metric-volume').innerText = `৳${d.gross_booking_volume.toLocaleString('en-US', { minimumFractionDigits: 2 })}`;
    document.getElementById('metric-revenue').innerText = `৳${d.total_platform_revenue.toLocaleString('en-US', { minimumFractionDigits: 2 })}`;
    document.getElementById('metric-properties').innerText = d.total_hotels + d.total_resorts;
    document.getElementById('metric-hotels').innerText = d.total_hotels;
    document.getElementById('metric-resorts').innerText = d.total_resorts;
    document.getElementById('metric-guides').innerText = d.total_guides;
  } catch (e) {
    console.error("Error loading overview:", e);
  }
}

// =========================================================================
// ADMIN PROPERTY INVENTORY MANAGEMENT CONTROLLER
// =========================================================================

async function loadAdminProperties() {
  const tbody = document.getElementById('adminPropertiesTableBody');
  try {
    const res = await fetch(`${API_BASE}/admin/properties`, {
      credentials: 'same-origin'
    });
    const json = await res.json();
    allProperties = json.data || [];

    // Update counts
    const hotelsCount = allProperties.filter(p => p.property_type === 'HOTEL').length;
    const resortsCount = allProperties.filter(p => p.property_type === 'RESORT').length;
    document.getElementById('count-all').innerText = allProperties.length;
    document.getElementById('count-hotels').innerText = hotelsCount;
    document.getElementById('count-resorts').innerText = resortsCount;

    renderFilteredProperties();
  } catch (e) {
    console.error("Error loading properties:", e);
    tbody.innerHTML = `
      <tr><td colspan="5" class="px-6 py-8 text-center text-rose-500 font-bold">Failed to load properties. Ensure admin authentication is active.</td></tr>
    `;
  }
}

function setPropertyTypeFilter(type) {
  currentTypeFilter = type;
  // Update UI active styles
  const btnAll = document.getElementById('filter-type-all');
  const btnHotels = document.getElementById('filter-type-hotels');
  const btnResorts = document.getElementById('filter-type-resorts');

  [btnAll, btnHotels, btnResorts].forEach(btn => {
    btn.className = "px-3 py-1 rounded-lg text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-white transition";
  });

  if (!type) {
    btnAll.className = "px-3 py-1 rounded-lg bg-white dark:bg-slate-800 text-indigo-600 dark:text-indigo-400 shadow-sm transition";
  } else if (type === 'HOTEL') {
    btnHotels.className = "px-3 py-1 rounded-lg bg-white dark:bg-slate-800 text-indigo-600 dark:text-indigo-400 shadow-sm transition";
  } else if (type === 'RESORT') {
    btnResorts.className = "px-3 py-1 rounded-lg bg-white dark:bg-slate-800 text-indigo-600 dark:text-indigo-400 shadow-sm transition";
  }

  renderFilteredProperties();
}

function handlePropertySearch() {
  renderFilteredProperties();
}

function renderFilteredProperties() {
  const query = (document.getElementById('adminPropSearch').value || "").toLowerCase().trim();
  const statusFilter = document.getElementById('adminPropStatusFilter').value;
  const tbody = document.getElementById('adminPropertiesTableBody');

  let filtered = allProperties.slice();

  if (currentTypeFilter) {
    filtered = filtered.filter(p => p.property_type === currentTypeFilter);
  }

  if (statusFilter === 'published') {
    filtered = filtered.filter(p => p.is_published === true);
  } else if (statusFilter === 'draft') {
    filtered = filtered.filter(p => p.is_published === false);
  }

  if (query) {
    filtered = filtered.filter(p => 
      (p.name && p.name.toLowerCase().includes(query)) ||
      (p.city && p.city.toLowerCase().includes(query)) ||
      (p.country && p.country.toLowerCase().includes(query)) ||
      (p.tagline && p.tagline.toLowerCase().includes(query))
    );
  }

  if (filtered.length === 0) {
    tbody.innerHTML = `
      <tr><td colspan="5" class="px-6 py-12 text-center text-slate-400 font-semibold">
        <i class="fa-solid fa-magnifying-glass text-2xl mb-2 block text-slate-300 dark:text-slate-600"></i>
        No properties found matching your search and filter criteria.
      </td></tr>
    `;
    return;
  }

  tbody.innerHTML = filtered.map(p => {
    const isHotel = p.property_type === 'HOTEL';
    const typeBadge = isHotel 
      ? `<span class="px-2 py-0.5 text-[10px] font-extrabold rounded-full bg-blue-50 dark:bg-blue-950/80 text-blue-700 dark:text-blue-300 border border-blue-200 dark:border-blue-800">HOTEL</span>`
      : `<span class="px-2 py-0.5 text-[10px] font-extrabold rounded-full bg-emerald-50 dark:bg-emerald-950/80 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800">RESORT</span>`;

    const statusBadge = p.is_published
      ? `<span class="inline-flex items-center space-x-1 px-2.5 py-0.5 text-xs font-bold rounded-full bg-emerald-100 dark:bg-emerald-950 text-emerald-800 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800"><span class="w-1.5 h-1.5 rounded-full bg-emerald-500"></span><span>Published</span></span>`
      : `<span class="inline-flex items-center space-x-1 px-2.5 py-0.5 text-xs font-bold rounded-full bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-400 border border-slate-300 dark:border-slate-700"><span class="w-1.5 h-1.5 rounded-full bg-slate-400"></span><span>Draft / Hidden</span></span>`;

    const startingPrice = p.starting_price > 0 ? `৳${Number(p.starting_price).toLocaleString()}` : "No price set";
    const safePid = escapeHtml(p.id);
    const safeName = escapeHtml(p.name);
    const safeCity = escapeHtml(p.city);
    const safeCountry = escapeHtml(p.country);
    const safeTagline = escapeHtml(p.tagline);
    const safeCover = safeUrl(p.cover_image_url, 'https://images.unsplash.com/photo-1566073771259-6a8506099945?auto=format&fit=crop&w=400&q=80');

    return `
      <tr class="hover:bg-slate-50 dark:hover:bg-slate-800/40 transition">
        <!-- Property Column -->
        <td class="px-4 py-3.5">
          <div class="flex items-center space-x-3.5">
            <img src="${safeCover}" alt="${safeName}" class="w-14 h-12 rounded-xl object-cover border border-slate-200 dark:border-slate-700 shrink-0 shadow-sm" data-fallback-src="https://images.unsplash.com/photo-1566073771259-6a8506099945?auto=format&fit=crop&w=400&q=80">
            <div class="min-w-0">
              <div class="font-bold text-slate-900 dark:text-white text-sm truncate flex items-center space-x-1.5">
                <span class="truncate">${safeName}</span>
              </div>
              <div class="text-[11px] text-slate-500 dark:text-slate-400 flex items-center space-x-1 mt-0.5 truncate">
                <i class="fa-solid fa-location-dot text-slate-400 text-[10px]"></i>
                <span class="truncate">${safeCity}, ${safeCountry}</span>
              </div>
              ${p.tagline ? `<div class="text-[10px] text-indigo-500 dark:text-indigo-400 font-medium truncate mt-0.5">${safeTagline}</div>` : ''}
            </div>
          </div>
        </td>

        <!-- Type & Rating -->
        <td class="px-4 py-3.5 whitespace-nowrap">
          <div>${typeBadge}</div>
          <div class="text-xs font-bold text-amber-500 mt-1 flex items-center space-x-1">
            <span>★ ${escapeHtml(p.star_rating)}</span>
            <span class="text-[10px] text-slate-400 font-normal">(${Number(p.review_count || 0)} rev)</span>
          </div>
        </td>

        <!-- Rooms & Pricing -->
        <td class="px-4 py-3.5 whitespace-nowrap">
          <div class="text-xs font-black text-emerald-600 dark:text-emerald-400">
            ${startingPrice} <span class="text-[10px] font-normal text-slate-400">/ night</span>
          </div>
          <div class="text-xs text-slate-500 dark:text-slate-400 mt-0.5 font-semibold">
            <i class="fa-solid fa-bed text-slate-400 mr-1 text-[10px]"></i>${Number(p.room_types_count || 0)} room type${p.room_types_count === 1 ? '' : 's'}
          </div>
        </td>

        <!-- Status -->
        <td class="px-4 py-3.5 whitespace-nowrap">
          ${statusBadge}
        </td>

        <!-- Actions -->
        <td class="px-4 py-3.5 text-right whitespace-nowrap">
          <div class="inline-flex items-center space-x-1.5">
            <!-- Rooms & Pricing Control Button -->
            <button data-click="openRoomsPricingModal" data-arg0="${safePid}" title="Manage Rooms & Base Prices" class="text-xs bg-emerald-50 dark:bg-emerald-950/70 hover:bg-emerald-100 dark:hover:bg-emerald-900 text-emerald-700 dark:text-emerald-300 font-bold px-2.5 py-1.5 rounded-xl border border-emerald-200 dark:border-emerald-800 transition flex items-center space-x-1">
              <i class="fa-solid fa-tags text-[10px]"></i>
              <span>Rooms & Pricing</span>
            </button>

            <!-- Edit Full Property Details Button -->
            <button data-click="openEditPropertyModal" data-arg0="${safePid}" title="Edit All Property Fields" class="text-xs bg-indigo-50 dark:bg-indigo-950/70 hover:bg-indigo-100 dark:hover:bg-indigo-900 text-indigo-700 dark:text-indigo-300 font-bold px-2.5 py-1.5 rounded-xl border border-indigo-200 dark:border-indigo-800 transition flex items-center space-x-1">
              <i class="fa-solid fa-pen-to-square text-[10px]"></i>
              <span>Edit Info</span>
            </button>

            <!-- Toggle Publish Button -->
            <button data-click="togglePublishProperty" data-arg0="${safePid}" data-arg1="${Boolean(p.is_published)}" data-t1="bool" title="${p.is_published ? 'Unpublish from live search' : 'Publish to live search'}" class="w-8 h-8 rounded-xl bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-slate-600 dark:text-slate-300 text-xs flex items-center justify-center transition border border-slate-200 dark:border-slate-700">
              <i class="fa-solid ${p.is_published ? 'fa-eye-slash text-amber-500' : 'fa-eye text-emerald-500'}"></i>
            </button>

            <!-- Delete Property Button -->
            <button data-click="openDeletePropertyModal" data-arg0="${safePid}" title="Delete or Unpublish Property" class="w-8 h-8 rounded-xl bg-rose-50 dark:bg-rose-950/50 hover:bg-rose-100 dark:hover:bg-rose-900 text-rose-600 dark:text-rose-400 text-xs flex items-center justify-center transition border border-rose-200 dark:border-rose-900/50">
              <i class="fa-solid fa-trash-can"></i>
            </button>
          </div>
        </td>
      </tr>
    `;
  }).join('');
}

// =========================================================================
// PROPERTY MODAL: CREATE & EDIT LOGIC
// =========================================================================

function openCreatePropertyModal() {
  document.getElementById('propertyModalTitle').innerText = "Create New Property";
  document.getElementById('propertySubmitBtnText').innerText = "Create Property";
  document.getElementById('propPresetBar').classList.remove('hidden');
  document.getElementById('propertyModalError').classList.add('hidden');
  document.getElementById('propertyForm').reset();
  document.getElementById('propId').value = "";
  document.getElementById('propIsPublished').checked = true;
  document.getElementById('propStarRating').value = "4.5";
  document.getElementById('propCheckIn').value = "15:00";
  document.getElementById('propCheckOut').value = "11:00";
  document.getElementById('propCancellationPolicy').value = "Free cancellation up to 48 hours before check-in.";
  document.getElementById('propertyModal').classList.remove('hidden');
}

function openEditPropertyModal(propertyId) {
  const p = allProperties.find(item => item.id === propertyId);
  if (!p) return;

  document.getElementById('propertyModalTitle').innerText = `Edit Property: ${p.name}`;
  document.getElementById('propertySubmitBtnText').innerText = "Save All Changes";
  document.getElementById('propPresetBar').classList.add('hidden');
  document.getElementById('propertyModalError').classList.add('hidden');

  document.getElementById('propId').value = p.id;
  document.getElementById('propName').value = p.name;
  document.getElementById('propType').value = p.property_type;
  document.getElementById('propTagline').value = p.tagline || "";
  document.getElementById('propDescription').value = p.description || "";
  document.getElementById('propAddress').value = p.address || "";
  document.getElementById('propCity').value = p.city || "";
  document.getElementById('propState').value = p.state || "";
  document.getElementById('propCountry').value = p.country || "";
  document.getElementById('propLatitude').value = p.latitude;
  document.getElementById('propLongitude').value = p.longitude;
  document.getElementById('propStarRating').value = p.star_rating;
  document.getElementById('propCoverImage').value = p.cover_image_url || "";
  document.getElementById('propGalleryImages').value = (p.gallery_images || []).join('\n');
  document.getElementById('propAmenities').value = (p.amenities || []).join(', ');
  document.getElementById('propCheckIn').value = (p.check_in_time || "15:00:00").slice(0, 5);
  document.getElementById('propCheckOut').value = (p.check_out_time || "11:00:00").slice(0, 5);
  document.getElementById('propCancellationPolicy').value = p.cancellation_policy || "Free cancellation up to 48 hours before check-in.";
  document.getElementById('propIsPublished').checked = p.is_published;

  document.getElementById('propertyModal').classList.remove('hidden');
}

function closePropertyModal() {
  document.getElementById('propertyModal').classList.add('hidden');
}

function applyPropertyPreset(presetKey) {
  if (presetKey === 'hotel_dhaka') {
    document.getElementById('propName').value = "The Grand Diplomatic Hotel Gulshan";
    document.getElementById('propType').value = "HOTEL";
    document.getElementById('propTagline').value = "5-Star Luxury Living in the Heart of Gulshan-2 Diplomatic Zone";
    document.getElementById('propDescription').value = "An iconic 5-star destination in Gulshan-2 offering refined diplomatic hospitality, panoramic lake views, fine dining, landscaped gardens, and rooftop infinity pool in central Dhaka.";
    document.getElementById('propAddress').value = "Main Gulshan Avenue, Gulshan-2";
    document.getElementById('propCity').value = "Dhaka";
    document.getElementById('propState').value = "Dhaka Division";
    document.getElementById('propCountry').value = "Bangladesh";
    document.getElementById('propLatitude').value = 23.7937;
    document.getElementById('propLongitude').value = 90.4066;
    document.getElementById('propStarRating').value = 5.0;
    document.getElementById('propCoverImage').value = "https://images.unsplash.com/photo-1566073771259-6a8506099945?auto=format&fit=crop&w=1200&q=80";
    document.getElementById('propGalleryImages').value = "https://images.unsplash.com/photo-1582719478250-c89cae4dc85b?auto=format&fit=crop&w=1200&q=80\nhttps://images.unsplash.com/photo-1590490360182-c33d57733427?auto=format&fit=crop&w=1200&q=80";
    document.getElementById('propAmenities').value = "High-Speed WiFi, Olympic Pool, Luxury Spa, Butler Service, Valet Parking, Helipad Access";
  } else if (presetKey === 'resort_gazipur') {
    document.getElementById('propName').value = "Bhawal Forest Sanctuary & Eco-Resort";
    document.getElementById('propType').value = "RESORT";
    document.getElementById('propTagline').value = "Secluded Forest Water Villas & Sal Forest Canopy Trails";
    document.getElementById('propDescription').value = "A luxurious eco-sanctuary set amidst tranquil green forests in Gazipur, just north of Dhaka. Features private overwater villas, infinity pools, organic spa therapies, and nature walks.";
    document.getElementById('propAddress').value = "Bhawal National Park Road, Gazipur";
    document.getElementById('propCity').value = "Dhaka";
    document.getElementById('propState').value = "Dhaka Division";
    document.getElementById('propCountry').value = "Bangladesh";
    document.getElementById('propLatitude').value = 24.0850;
    document.getElementById('propLongitude').value = 90.3950;
    document.getElementById('propStarRating').value = 4.9;
    document.getElementById('propCoverImage').value = "https://images.unsplash.com/photo-1540555700478-4be289fbecef?auto=format&fit=crop&w=1200&q=80";
    document.getElementById('propGalleryImages').value = "https://images.unsplash.com/photo-1571896349842-33c89424de2d?auto=format&fit=crop&w=1200&q=80";
    document.getElementById('propAmenities').value = "Private Lake, Infinity Pool, Ayurveda Spa, Water Sports, Sunset Lounge, Organic Dining";
  } else if (presetKey === 'resort_padma') {
    document.getElementById('propName').value = "Padma Riverside Retreat & Water Chalets";
    document.getElementById('propType').value = "RESORT";
    document.getElementById('propTagline').value = "Panoramic River Vistas & Floating Cottage Serenity";
    document.getElementById('propDescription').value = "Perched along the scenic banks of the Padma River near Mawa. Experience guided sunset boat tours, traditional dining, riverside yoga decks, and starlit river breezes.";
    document.getElementById('propAddress').value = "Padma Bridge Riverside Expressway, Mawa";
    document.getElementById('propCity').value = "Dhaka";
    document.getElementById('propState').value = "Dhaka Division";
    document.getElementById('propCountry').value = "Bangladesh";
    document.getElementById('propLatitude').value = 23.4750;
    document.getElementById('propLongitude').value = 90.3150;
    document.getElementById('propStarRating').value = 4.8;
    document.getElementById('propCoverImage').value = "https://images.unsplash.com/photo-1587061949409-02df41d5e562?auto=format&fit=crop&w=1200&q=80";
    document.getElementById('propGalleryImages').value = "https://images.unsplash.com/photo-1506744038136-46273834b3fb?auto=format&fit=crop&w=1200&q=80";
    document.getElementById('propAmenities').value = "Floating Chalets, Riverboat Excursions, Yoga Deck, Fresh River Dining, Sunset Lounge";
  }
}

async function handlePropertySubmit(e) {
  e.preventDefault();
  const errEl = document.getElementById('propertyModalError');
  errEl.classList.add('hidden');

  const submitBtn = document.getElementById('propertySubmitBtn');
  const origText = submitBtn.innerHTML;
  submitBtn.innerHTML = `<i class="fa-solid fa-spinner fa-spin"></i> <span>Saving...</span>`;
  submitBtn.disabled = true;

  const propId = document.getElementById('propId').value;
  const isEdit = Boolean(propId);

  // Parse gallery images
  const rawGallery = document.getElementById('propGalleryImages').value;
  const gallery = rawGallery
    .split(/[\n,]/)
    .map(url => url.trim())
    .filter(url => url.length > 0 && url.startsWith('http'));

  // Parse amenities
  const rawAmenities = document.getElementById('propAmenities').value;
  const amenities = rawAmenities
    .split(',')
    .map(a => a.trim())
    .filter(a => a.length > 0);

  // Time parsing
  let checkIn = document.getElementById('propCheckIn').value;
  let checkOut = document.getElementById('propCheckOut').value;
  if (checkIn.length === 5) checkIn += ":00";
  if (checkOut.length === 5) checkOut += ":00";

  const payload = {
    name: document.getElementById('propName').value.trim(),
    property_type: document.getElementById('propType').value,
    tagline: document.getElementById('propTagline').value.trim() || null,
    description: document.getElementById('propDescription').value.trim(),
    address: document.getElementById('propAddress').value.trim(),
    city: document.getElementById('propCity').value.trim(),
    state: document.getElementById('propState').value.trim() || null,
    country: document.getElementById('propCountry').value.trim(),
    latitude: parseFloat(document.getElementById('propLatitude').value),
    longitude: parseFloat(document.getElementById('propLongitude').value),
    star_rating: parseFloat(document.getElementById('propStarRating').value),
    cover_image_url: document.getElementById('propCoverImage').value.trim(),
    gallery_images: gallery,
    amenities: amenities,
    check_in_time: checkIn,
    check_out_time: checkOut,
    cancellation_policy: document.getElementById('propCancellationPolicy').value.trim(),
    is_published: document.getElementById('propIsPublished').checked
  };

  try {
    const url = isEdit ? `${API_BASE}/admin/properties/${encodeURIComponent(propId)}` : `${API_BASE}/admin/properties`;
    const method = isEdit ? 'PATCH' : 'POST';

    const res = await fetch(url, {
      method: method,
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload)
    });

    const json = await res.json();
    if (!res.ok) {
      throw new Error(json.detail || "Failed to save property.");
    }

    closePropertyModal();
    showToast(isEdit ? "Property updated successfully!" : "New property created successfully!", "success");
    await loadAdminProperties();
    await loadAdminOverview();
  } catch (err) {
    console.error("Save property error:", err);
    errEl.innerText = err.message || "An error occurred while saving the property.";
    errEl.classList.remove('hidden');
  } finally {
    submitBtn.innerHTML = origText;
    submitBtn.disabled = false;
  }
}

async function togglePublishProperty(propertyId, currentStatus) {
  try {
    const newStatus = !currentStatus;
    const res = await fetch(`${API_BASE}/admin/properties/${encodeURIComponent(propertyId)}/publish?is_published=${encodeURIComponent(newStatus)}`, {
      method: 'PATCH',
      credentials: 'same-origin'
    });
    if (!res.ok) throw new Error("Status update failed");
    showToast(newStatus ? "Property is now live on consumer search!" : "Property unpublished from search.", "success");
    await loadAdminProperties();
    await loadAdminOverview();
  } catch (err) {
    showToast(err.message || "Failed to toggle publish status", "error");
  }
}

function openDeletePropertyModal(propertyId, propertyName) {
  const prop = allProperties.find(x => x.id === propertyId);
  pendingDeletePropertyId = propertyId;
  document.getElementById('deleteModalPropName').innerText = propertyName || (prop ? prop.name : 'Property');
  document.getElementById('deletePropertyModal').classList.remove('hidden');
}

function closeDeletePropertyModal() {
  document.getElementById('deletePropertyModal').classList.add('hidden');
  pendingDeletePropertyId = null;
}

async function executeDeleteProperty(hardDelete) {
  if (!pendingDeletePropertyId) return;
  try {
    const res = await fetch(`${API_BASE}/admin/properties/${encodeURIComponent(pendingDeletePropertyId)}?hard_delete=${encodeURIComponent(hardDelete)}`, {
      method: 'DELETE',
      credentials: 'same-origin'
    });
    const json = await res.json();
    if (!res.ok) {
      throw new Error(json.detail || "Delete operation failed.");
    }
    closeDeletePropertyModal();
    showToast(json.message || "Property updated.", "success");
    await loadAdminProperties();
    await loadAdminOverview();
  } catch (err) {
    showToast(err.message || "Delete failed", "error");
  }
}

// =========================================================================
// ROOMS & PRICING MANAGEMENT MODAL
// =========================================================================

function openRoomsPricingModal(propertyId) {
  const p = allProperties.find(item => item.id === propertyId);
  if (!p) return;
  activeRoomsProperty = p;

  document.getElementById('roomsModalPropName').innerText = p.name;
  document.getElementById('createRoomForm').reset();
  document.getElementById('newRoomOccupancy').value = "2";
  document.getElementById('newRoomBed').value = "1 King Bed";
  document.getElementById('newRoomAmenities').value = "High-Speed WiFi, Mini-Bar, Balcony, Coffee Machine";

  renderRoomsList(p.room_types || []);
  document.getElementById('roomsModal').classList.remove('hidden');
}

function closeRoomsModal() {
  document.getElementById('roomsModal').classList.add('hidden');
  activeRoomsProperty = null;
}

function renderRoomsList(rooms) {
  const container = document.getElementById('roomsContainer');
  document.getElementById('roomsListCount').innerText = `${rooms.length} Room Type${rooms.length === 1 ? '' : 's'}`;

  if (rooms.length === 0) {
    container.innerHTML = `
      <div class="text-center py-8 bg-slate-50 dark:bg-slate-800/40 rounded-2xl border border-dashed border-slate-200 dark:border-slate-700">
        <i class="fa-solid fa-bed text-slate-300 dark:text-slate-600 text-2xl mb-1.5 block"></i>
        <p class="text-xs text-slate-500 font-semibold">No room categories created for this property yet.</p>
        <p class="text-[11px] text-slate-400 mt-0.5">Use the form below to add a room type and set its base nightly price.</p>
      </div>
    `;
    return;
  }

  container.innerHTML = rooms.map(r => `
    <div class="p-4 bg-slate-50 dark:bg-slate-800/80 rounded-2xl border border-slate-200 dark:border-slate-700/80 space-y-3">
      <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-slate-200/60 dark:border-slate-700/60 pb-3">
        <div class="flex items-center space-x-2">
          <span class="w-2.5 h-2.5 rounded-full ${r.is_active ? 'bg-emerald-500' : 'bg-slate-400'}"></span>
          <span class="font-extrabold text-sm text-slate-900 dark:text-white">${escapeHtml(r.name)}</span>
          <span class="text-[10px] font-mono px-2 py-0.5 rounded-full bg-slate-200 dark:bg-slate-700 text-slate-600 dark:text-slate-300">
            ${escapeHtml(r.bed_configuration || '1 Bed')} • Max ${Number(r.max_occupancy || 1)} guests
          </span>
        </div>
        <div class="flex items-center space-x-2">
          <button data-click="toggleRoomStatus" data-arg0="${escapeHtml(r.id)}" data-arg1="${!r.is_active}" data-t1="bool" class="text-[11px] font-bold px-2 py-1 rounded-lg border ${r.is_active ? 'text-amber-600 border-amber-200 dark:border-amber-800 hover:bg-amber-50' : 'text-emerald-600 border-emerald-200 dark:border-emerald-800 hover:bg-emerald-50'} transition">
            ${r.is_active ? 'Deactivate' : 'Activate'}
          </button>
          <button data-click="deleteRoomType" data-arg0="${escapeHtml(r.id)}" class="text-[11px] font-bold px-2 py-1 rounded-lg border text-rose-600 border-rose-200 dark:border-rose-900/60 hover:bg-rose-50 transition">
            <i class="fa-solid fa-trash-can"></i>
          </button>
        </div>
      </div>

      <!-- Inline Edit Form -->
      <div class="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4 gap-3">
        <div class="md:col-span-1">
          <label class="block text-[10px] font-black uppercase text-emerald-600 dark:text-emerald-400 mb-1">
            Nightly Base Rate (৳) *
          </label>
          <div class="relative">
            <span class="absolute left-3 top-1/2 -translate-y-1/2 text-emerald-600 font-black text-xs">৳</span>
            <input 
              type="number" 
              step="0.01" 
              id="room-price-${escapeHtml(r.id)}" 
              value="${escapeHtml(r.base_price_per_night)}" 
              class="w-full bg-white dark:bg-slate-900 border-2 border-emerald-400 dark:border-emerald-700 rounded-xl pl-7 pr-3 py-1.5 text-xs font-black text-emerald-700 dark:text-emerald-300 outline-none focus:ring-2 focus:ring-emerald-500/20"
            >
          </div>
        </div>

        <div>
          <label class="block text-[10px] font-bold text-slate-500 mb-1">Room Category Name</label>
          <input 
            type="text" 
            id="room-name-${escapeHtml(r.id)}" 
            value="${escapeHtml(r.name)}" 
            class="w-full bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs text-slate-800 dark:text-white outline-none focus:border-indigo-500"
          >
        </div>

        <div>
          <label class="block text-[10px] font-bold text-slate-500 mb-1">Bed Configuration</label>
          <input 
            type="text" 
            id="room-bed-${escapeHtml(r.id)}" 
            value="${escapeHtml(r.bed_configuration)}" 
            class="w-full bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs text-slate-800 dark:text-white outline-none focus:border-indigo-500"
          >
        </div>

        <div>
          <label class="block text-[10px] font-bold text-slate-500 mb-1">Max Occupancy</label>
          <input 
            type="number" 
            min="1" 
            max="10" 
            id="room-occ-${escapeHtml(r.id)}" 
            value="${Number(r.max_occupancy || 1)}" 
            class="w-full bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-xl px-3 py-1.5 text-xs text-slate-800 dark:text-white outline-none focus:border-indigo-500"
          >
        </div>
      </div>

      <div class="flex items-center justify-between pt-1">
        <span class="text-[10px] text-slate-400">
          ID: <span class="font-mono text-[9px]">${escapeHtml(r.id)}</span>
        </span>
        <button 
          data-click="saveRoomRateAndDetails" data-arg0="${escapeHtml(r.id)}" 
          class="bg-emerald-600 hover:bg-emerald-500 text-white font-extrabold text-xs px-3.5 py-1.5 rounded-xl transition shadow-sm flex items-center space-x-1.5"
        >
          <i class="fa-solid fa-floppy-disk text-[10px]"></i>
          <span>Save Room & Price</span>
        </button>
      </div>
    </div>
  `).join('');
}

async function saveRoomRateAndDetails(roomId) {
  const priceInput = document.getElementById(`room-price-${roomId}`);
  const nameInput = document.getElementById(`room-name-${roomId}`);
  const bedInput = document.getElementById(`room-bed-${roomId}`);
  const occInput = document.getElementById(`room-occ-${roomId}`);

  const newPrice = parseFloat(priceInput.value);
  if (isNaN(newPrice) || newPrice <= 0) {
    showToast("Please enter a valid positive base price.", "error");
    return;
  }

  const payload = {
    base_price_per_night: newPrice,
    name: nameInput.value.trim(),
    bed_configuration: bedInput.value.trim(),
    max_occupancy: parseInt(occInput.value, 10)
  };

  try {
    const res = await fetch(`${API_BASE}/admin/rooms/${encodeURIComponent(roomId)}`, {
      method: 'PATCH',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload)
    });
    const json = await res.json();
    if (!res.ok) throw new Error(json.detail || "Failed to update room price.");

    showToast(`Rate updated to ৳${newPrice.toFixed(2)} / night!`, "success");
    await loadAdminProperties();
    // Refresh active rooms property in modal
    if (activeRoomsProperty) {
      const updatedProp = allProperties.find(p => p.id === activeRoomsProperty.id);
      if (updatedProp) {
        activeRoomsProperty = updatedProp;
        renderRoomsList(updatedProp.room_types || []);
      }
    }
  } catch (err) {
    showToast(err.message || "Rate update failed", "error");
  }
}

async function toggleRoomStatus(roomId, newStatus) {
  try {
    const res = await fetch(`${API_BASE}/admin/rooms/${encodeURIComponent(roomId)}`, {
      method: 'PATCH',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ is_active: newStatus })
    });
    if (!res.ok) throw new Error("Status update failed");
    showToast(newStatus ? "Room activated." : "Room deactivated.", "success");
    await loadAdminProperties();
    if (activeRoomsProperty) {
      const updatedProp = allProperties.find(p => p.id === activeRoomsProperty.id);
      if (updatedProp) {
        activeRoomsProperty = updatedProp;
        renderRoomsList(updatedProp.room_types || []);
      }
    }
  } catch (err) {
    showToast(err.message || "Failed to toggle room status", "error");
  }
}

async function deleteRoomType(roomId) {
  if (!confirm("Are you sure you want to delete this room type?")) return;
  try {
    const res = await fetch(`${API_BASE}/admin/rooms/${encodeURIComponent(roomId)}?hard_delete=true`, {
      method: 'DELETE',
      credentials: 'same-origin'
    });
    const json = await res.json();
    if (!res.ok) throw new Error(json.detail || "Delete room failed.");
    showToast(json.message || "Room removed.", "success");
    await loadAdminProperties();
    if (activeRoomsProperty) {
      const updatedProp = allProperties.find(p => p.id === activeRoomsProperty.id);
      if (updatedProp) {
        activeRoomsProperty = updatedProp;
        renderRoomsList(updatedProp.room_types || []);
      }
    }
  } catch (err) {
    showToast(err.message || "Delete room failed", "error");
  }
}

async function handleCreateRoomSubmit(e) {
  e.preventDefault();
  if (!activeRoomsProperty) return;

  const btn = document.getElementById('createRoomBtn');
  const origText = btn.innerHTML;
  btn.innerHTML = `<i class="fa-solid fa-spinner fa-spin"></i> <span>Adding...</span>`;
  btn.disabled = true;

  const rawAmenities = document.getElementById('newRoomAmenities').value;
  const amenities = rawAmenities
    .split(',')
    .map(a => a.trim())
    .filter(a => a.length > 0);

  const payload = {
    name: document.getElementById('newRoomName').value.trim(),
    base_price_per_night: parseFloat(document.getElementById('newRoomPrice').value),
    max_occupancy: parseInt(document.getElementById('newRoomOccupancy').value, 10),
    bed_configuration: document.getElementById('newRoomBed').value.trim(),
    amenities: amenities,
    images: ["https://images.unsplash.com/photo-1590490360182-c33d57733427?auto=format&fit=crop&w=1200&q=80"],
    is_active: true
  };

  try {
    const res = await fetch(`${API_BASE}/admin/properties/${encodeURIComponent(activeRoomsProperty.id)}/rooms`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload)
    });
    const json = await res.json();
    if (!res.ok) throw new Error(json.detail || "Failed to create room.");

    showToast("New room category created with 90 days inventory!", "success");
    document.getElementById('createRoomForm').reset();
    await loadAdminProperties();
    const updatedProp = allProperties.find(p => p.id === activeRoomsProperty.id);
    if (updatedProp) {
      activeRoomsProperty = updatedProp;
      renderRoomsList(updatedProp.room_types || []);
    }
  } catch (err) {
    showToast(err.message || "Failed to create room", "error");
  } finally {
    btn.innerHTML = origText;
    btn.disabled = false;
  }
}

// =========================================================================
// GUIDE VERIFICATION QUEUE CONTROLLER
// =========================================================================

async function loadAdminGuides() {
  try {
    const res = await fetch(`${API_BASE}/guides`, {
      credentials: 'same-origin'
    });
    const json = await res.json();
    const guides = json.data || [];
    const tbody = document.getElementById('guideAdminTableBody');
    
    tbody.innerHTML = guides.map(g => `
      <tr class="hover:bg-slate-50 dark:hover:bg-slate-800/50 transition">
        <td class="px-4 py-3 flex items-center space-x-3">
          <img src="${safeUrl(g.profile_photo_url, 'https://images.unsplash.com/photo-1534528741775-53994a69daeb?auto=format&fit=crop&w=200&q=80')}" class="w-9 h-9 rounded-full object-cover border border-slate-200 dark:border-slate-700" data-fallback-src="https://images.unsplash.com/photo-1534528741775-53994a69daeb?auto=format&fit=crop&w=200&q=80">
          <div>
            <div class="font-bold text-slate-900 dark:text-white text-sm">${escapeHtml(g.full_name)}</div>
            <div class="text-xs text-slate-500 dark:text-slate-400">${escapeHtml(g.headline)}</div>
          </div>
        </td>
        <td class="px-4 py-3 text-xs font-mono text-slate-600 dark:text-slate-300">${escapeHtml(g.license_number || 'PENDING-DOC')}</td>
        <td class="px-4 py-3 text-xs text-slate-600 dark:text-slate-300">${escapeHtml((g.specialties || []).slice(0, 2).join(', '))}</td>
        <td class="px-4 py-3 text-xs font-bold text-emerald-600 dark:text-emerald-400">৳${escapeHtml(g.daily_rate)}/day</td>
        <td class="px-4 py-3 text-xs font-bold text-amber-600 dark:text-amber-400">★ ${escapeHtml(g.rating)}</td>
        <td class="px-4 py-3">
          ${g.is_verified 
            ? '<span class="px-2 py-0.5 text-xs font-bold rounded-full bg-emerald-100 dark:bg-emerald-950 text-emerald-800 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800">VERIFIED</span>' 
            : '<span class="px-2 py-0.5 text-xs font-bold rounded-full bg-amber-100 dark:bg-amber-950 text-amber-800 dark:text-amber-300 border border-amber-200 dark:border-amber-800">PENDING</span>'}
        </td>
        <td class="px-4 py-3 text-right">
          <button data-click="toggleVerification" data-arg0="${escapeHtml(g.id)}" data-arg1="${!g.is_verified}" data-t1="bool" class="text-xs px-3 py-1.5 rounded-lg ${g.is_verified ? 'bg-rose-50 dark:bg-rose-950 text-rose-700 dark:text-rose-300 hover:bg-rose-100 dark:hover:bg-rose-900 border border-rose-200 dark:border-rose-900' : 'bg-emerald-50 dark:bg-emerald-950 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-100 dark:hover:bg-emerald-900 border border-emerald-200 dark:border-emerald-900'} font-bold transition">
            ${g.is_verified ? 'Revoke Badge' : 'Verify & Approve'}
          </button>
        </td>
      </tr>
    `).join('');
  } catch (e) {
    console.error("Error loading guides table:", e);
  }
}

async function toggleVerification(guideId, newStatus) {
  try {
    await fetch(`${API_BASE}/admin/guides/${encodeURIComponent(guideId)}/verify?is_verified=${encodeURIComponent(newStatus)}`, {
      method: 'PATCH',
      credentials: 'same-origin'
    });
    showToast(newStatus ? "Guide verification badge granted." : "Guide badge revoked.", "success");
    loadAdminGuides();
  } catch (e) {
    showToast("Verification update failed", "error");
  }
}

window.onload = initAdmin;

window.PlanePortal && window.PlanePortal.init('admin', { applyPropertyPreset, closeAdminAuthModal, closeDeletePropertyModal, closePropertyModal, closeRoomsModal, deleteRoomType, executeDeleteProperty, handleAdminCustomLogin, handleAdminLogout, handleCreateRoomSubmit, handlePropertySearch, handlePropertySubmit, loadAdminGuides, loadAdminProperties, openAdminAuthModal, openCreatePropertyModal, openDeletePropertyModal, openEditPropertyModal, openRoomsPricingModal, saveRoomRateAndDetails, setPropertyTypeFilter, togglePublishProperty, toggleRoomStatus, toggleTheme, toggleVerification });
