const API_BASE = (window.location.port === "80" || window.location.port === "" || window.location.port === "443" || window.location.port === "8000")
  ? "/api/v1"
  : `${window.location.protocol}//${window.location.hostname || "127.0.0.1"}:8000/api/v1`;

function safePaymentRedirectUrl(rawUrl) {
  if (!rawUrl || typeof rawUrl !== 'string') return null;
  try {
    const parsed = new URL(rawUrl.trim(), window.location.origin);
    if (parsed.origin === window.location.origin) return parsed.href;
    const allowedHosts = new Set([
      'checkout.stripe.com',
      'sandbox.sslcommerz.com',
      'securepay.sslcommerz.com'
    ]);
    if (parsed.protocol === 'https:' && allowedHosts.has(parsed.hostname.toLowerCase())) {
      return parsed.href;
    }
  } catch (e) {}
  return null;
}
let currentJourney = "resort"; // 'hotel' or 'resort'
let selectedGuide = null;
let activeProperty = null;
let activeRoom = null;
let activeGuideModal = null;

// Interactive Map & Search State
let isMapView = false;
let leafletMap = null;
let mapMarkersGroup = null;
let markersById = {};
let currentHotels = [];
let currentResorts = [];
let currentGuides = [];
let searchDebounce = null;
let searchAsMapMoves = false;

// Filters, Sorting & Multi-Gateway State
let selectedSort = 'recommended';
let filterMaxPrice = null;
let filterMinRating = 0;
let filterAmenities = [];
let selectedPaymentMethod = 'card';
let currentTripsById = {};
let activeCheckoutIdempotencyKey = null;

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

// Itinerary Dates & Guest State
let itineraryCheckIn = new Date(); itineraryCheckIn.setDate(itineraryCheckIn.getDate() + 2);
let itineraryCheckOut = new Date(); itineraryCheckOut.setDate(itineraryCheckOut.getDate() + 5);
let itineraryAdults = 2;
let itineraryChildren = 0;

// Review Modal State
let activeReviewRating = 5;
let hoveredReviewRating = 0;
const ratingDescriptions = {
  1: "1 - Poor / Unsatisfactory",
  2: "2 - Below Expectations",
  3: "3 - Average Stay",
  4: "4 - Very Good",
  5: "5 - Exceptional Experience"
};

// Destination Details & Gallery Lightbox State
let activeDetailProperty = null;
let activeDetailPhotos = [];
let activeDetailPhotoIndex = 0;
let lightboxPhotos = [];
let lightboxIndex = 0;

function changeGuestCount(type, delta) {
  if (type === 'adults') {
    itineraryAdults = Math.max(1, Math.min(10, itineraryAdults + delta));
    const el = document.getElementById('itineraryAdultsCount');
    if (el) el.innerText = itineraryAdults;
  } else if (type === 'children') {
    itineraryChildren = Math.max(0, Math.min(6, itineraryChildren + delta));
    const el = document.getElementById('itineraryChildrenCount');
    if (el) el.innerText = itineraryChildren;
  }
  updateItineraryNightsCount();
  updateItinerarySummaryBadge();
}

function updateItinerarySummaryBadge() {
  const totalGuests = (itineraryAdults || 2) + (itineraryChildren || 0);
  const el = document.getElementById('guestsCountText');
  if (el) {
    el.innerText = `${totalGuests} Guest${totalGuests > 1 ? 's' : ''}`;
  }
}

function formatItineraryLabel(d1, d2) {
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const m1 = months[d1.getMonth()];
  const m2 = months[d2.getMonth()];
  const day1 = d1.getDate();
  const day2 = d2.getDate();
  const diffMs = d2 - d1;
  const nights = Math.max(1, Math.round(diffMs / (1000 * 60 * 60 * 24)));
  const sameMonth = (d1.getMonth() === d2.getMonth() && d1.getFullYear() === d2.getFullYear());
  const label = sameMonth
    ? `${m1} ${day1} - ${day2} (${nights} Night${nights > 1 ? 's' : ''})`
    : `${m1} ${day1} - ${m2} ${day2} (${nights} Night${nights > 1 ? 's' : ''})`;
  return { label, nights };
}

function syncItineraryDisplay() {
  const { label } = formatItineraryLabel(itineraryCheckIn, itineraryCheckOut);
  const el = document.getElementById('dateRangeText');
  const elDesk = document.getElementById('dateRangeTextDesktop');
  if (el) el.innerText = label;
  if (elDesk) elDesk.innerText = label;
  updateItinerarySummaryBadge();
}

function openItineraryModal() {
  const inEl = document.getElementById('itineraryCheckInInput');
  const outEl = document.getElementById('itineraryCheckOutInput');
  const adultsEl = document.getElementById('itineraryAdultsCount');
  const childEl = document.getElementById('itineraryChildrenCount');
  if (inEl && outEl) {
    inEl.value = itineraryCheckIn.toISOString().split('T')[0];
    outEl.value = itineraryCheckOut.toISOString().split('T')[0];
    inEl.min = new Date().toISOString().split('T')[0];
  }
  if (adultsEl) adultsEl.innerText = itineraryAdults;
  if (childEl) childEl.innerText = itineraryChildren;
  updateItineraryNightsCount();
  document.getElementById('itineraryModal').classList.remove('hidden');
}

function closeItineraryModal() {
  document.getElementById('itineraryModal').classList.add('hidden');
}

function updateItineraryNightsCount() {
  const inVal = document.getElementById('itineraryCheckInInput')?.value;
  const outVal = document.getElementById('itineraryCheckOutInput')?.value;
  const summaryEl = document.getElementById('itineraryNightsSummary');
  if (!inVal || !outVal || !summaryEl) return;
  const d1 = new Date(inVal);
  const d2 = new Date(outVal);
  const diffMs = d2 - d1;
  const nights = Math.round(diffMs / (1000 * 60 * 60 * 24));
  const totalGuests = (itineraryAdults || 2) + (itineraryChildren || 0);
  if (nights <= 0) {
    summaryEl.innerText = "Check-out must be after check-in";
    summaryEl.className = "text-xs text-center font-bold text-rose-500 bg-rose-500/10 py-2.5 rounded-xl border border-rose-500/20";
  } else {
    summaryEl.innerText = `${nights} Night${nights > 1 ? 's' : ''} Selected • ${totalGuests} Guest${totalGuests > 1 ? 's' : ''}`;
    summaryEl.className = "text-xs text-center font-bold text-brand bg-brand/10 py-2.5 rounded-xl border border-brand/20";
  }
}

function handleItinerarySubmit(e) {
  e.preventDefault();
  const inVal = document.getElementById('itineraryCheckInInput').value;
  const outVal = document.getElementById('itineraryCheckOutInput').value;
  const d1 = new Date(inVal);
  const d2 = new Date(outVal);
  if (d2 <= d1) {
    showToast("Check-out date must be after check-in.");
    return;
  }
  itineraryCheckIn = d1;
  itineraryCheckOut = d2;
  syncItineraryDisplay();
  closeItineraryModal();
  showToast("Itinerary & guests updated!");
}

// --- REVIEWS SYSTEM (POST /api/v1/reviews) ---
function openReviewModal(reservationId, propertyId, propertyName, reservationCode, guideId = null) {
  const trip = currentTripsById[reservationId];
  document.getElementById('reviewReservationId').value = reservationId;
  document.getElementById('reviewPropertyId').value = propertyId || (trip ? trip.property_id : '');
  document.getElementById('reviewGuideId').value = guideId || (trip && trip.guide_item ? trip.guide_item.guide_id : '');
  document.getElementById('reviewPropertyName').innerText = propertyName || (trip ? trip.property_name : 'Property');
  document.getElementById('reviewBookingCode').innerText = `Ref: ${reservationCode || (trip ? trip.reservation_code : '')}`;
  document.getElementById('reviewCommentInput').value = '';
  setReviewRating(5);
  document.getElementById('reviewModal').classList.remove('hidden');
}

function closeReviewModal() {
  document.getElementById('reviewModal').classList.add('hidden');
}

function setReviewRating(r) {
  activeReviewRating = r;
  hoveredReviewRating = 0;
  renderStars(activeReviewRating);
  const labelEl = document.getElementById('reviewRatingLabel');
  if (labelEl) labelEl.innerText = ratingDescriptions[r] || `${r} Stars`;
}

function previewReviewRating(r) {
  hoveredReviewRating = r;
  renderStars(r);
  const labelEl = document.getElementById('reviewRatingLabel');
  if (labelEl) labelEl.innerText = ratingDescriptions[r] || `${r} Stars`;
}

function resetPreviewReviewRating() {
  hoveredReviewRating = 0;
  renderStars(activeReviewRating);
  const labelEl = document.getElementById('reviewRatingLabel');
  if (labelEl) labelEl.innerText = ratingDescriptions[activeReviewRating] || `${activeReviewRating} Stars`;
}

function renderStars(rating) {
  for (let i = 1; i <= 5; i++) {
    const starBtn = document.getElementById(`star-${i}`);
    if (starBtn) {
      if (i <= rating) {
        starBtn.className = "text-2xl text-amber-400 transition hover:scale-110";
      } else {
        starBtn.className = "text-2xl text-slate-300 dark:text-slate-600 transition hover:scale-110";
      }
    }
  }
}

async function submitReview(e) {
  e.preventDefault();
  const reservationId = document.getElementById('reviewReservationId').value;
  const propertyId = document.getElementById('reviewPropertyId').value;
  const guideId = document.getElementById('reviewGuideId').value || null;
  const comment = document.getElementById('reviewCommentInput').value.trim();
  const btn = document.getElementById('reviewSubmitBtn');

  if (!window.currentUser) {
    showToast("Please log in to submit a review.");
    return;
  }

  btn.disabled = true;
  btn.innerHTML = `<i class="fa-solid fa-circle-notch fa-spin"></i><span>Posting...</span>`;

  try {
    const payload = {
      reservation_id: reservationId,
      property_id: propertyId || null,
      guide_id: guideId || null,
      rating: activeReviewRating,
      comment: comment
    };

    const res = await fetch(`${API_BASE}/reviews`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload)
    });

    const json = await res.json();
    if (res.ok) {
      showToast("⭐ Thank you! Your review has been posted.");
      closeReviewModal();
      const reviewedMap = JSON.parse(localStorage.getItem('plane_reviewed_trips') || '{}');
      reviewedMap[reservationId] = activeReviewRating;
      localStorage.setItem('plane_reviewed_trips', JSON.stringify(reviewedMap));
      loadMyReservations();
    } else {
      alert(`Review submission error: ${json.detail || 'Could not save review'}`);
    }
  } catch (err) {
    alert("Network error submitting review.");
  } finally {
    btn.disabled = false;
    btn.innerHTML = `<i class="fa-solid fa-paper-plane text-xs"></i><span>Post Review</span>`;
  }
}

// --- GDPR / CCPA PRIVACY & REGIONAL COMPLIANCE HUB ---
async function loadRegionalPolicy() {
  try {
    const res = await fetch(`${API_BASE}/compliance/policy`);
    if (res.ok) {
      const json = await res.json();
      const policy = json.data;
      const badge = document.getElementById('complianceRegionBadge');
      if (badge && policy) {
        const taxMode = (policy.tax_display_mode || policy.tax_mode || 'exclusive').toUpperCase();
        badge.innerText = `${policy.region_name || 'Global'} (${policy.currency || 'BDT'}) • ${taxMode}`;
        badge.title = policy.statutory_disclosure || (policy.disclosures ? policy.disclosures.pricing : 'Statutory Regional Policy');
      }
    }
  } catch (err) {
    console.warn("Could not fetch regional compliance policy", err);
  }
}

async function exportMyUserData() {
  if (!window.currentUser) {
    showToast("Please log in to export your data.");
    return;
  }
  const btn = document.getElementById('exportDataBtn');
  const originalHtml = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = `<span class="flex items-center space-x-2"><i class="fa-solid fa-circle-notch fa-spin text-brand"></i><span>Exporting...</span></span>`;

  try {
    const res = await fetch(`${API_BASE}/compliance/export-my-data`, {
      method: 'POST',
      headers: {
      }
    });

    if (res.ok) {
      const json = await res.json();
      const dataStr = "data:text/json;charset=utf-8," + encodeURIComponent(JSON.stringify(json.data, null, 2));
      const downloadAnchor = document.createElement('a');
      downloadAnchor.setAttribute("href", dataStr);
      downloadAnchor.setAttribute("download", `plane_traveler_data_export_${new Date().toISOString().split('T')[0]}.json`);
      document.body.appendChild(downloadAnchor);
      downloadAnchor.click();
      downloadAnchor.remove();
      showToast("Data export downloaded (GDPR Art. 20).");
    } else {
      alert("Failed to export user data.");
    }
  } catch (e) {
    alert("Network error exporting personal data.");
  } finally {
    btn.disabled = false;
    btn.innerHTML = originalHtml;
  }
}

async function anonymizeMyAccount() {
  if (!window.currentUser) return;
  const confirmed = confirm("Are you sure you want to delete and anonymize your account?\n\nPer GDPR Article 17, your personally identifiable information (name, email, phone) will be permanently scrambled. This action is irreversible.");
  if (!confirmed) return;
  const password = prompt("Please confirm your current account password to proceed with permanent GDPR erasure:");
  if (!password) {
    showToast("Password confirmation is required to anonymize account.", "error");
    return;
  }

  const btn = document.getElementById('anonymizeAccountBtn');
  btn.disabled = true;
  btn.innerHTML = `<span>Processing erasure...</span>`;

  try {
    const res = await fetch(`${API_BASE}/compliance/anonymize-my-account`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ password })
    });

    if (res.ok) {
      alert("Your personal account data has been successfully scrubbed and anonymized per GDPR standards.");
      closeAuthModal();
      handleLogout();
    } else {
      alert("Could not complete account anonymization.");
    }
  } catch (e) {
    alert("Network error during anonymization request.");
  } finally {
    btn.disabled = false;
    btn.innerHTML = `<span class="flex items-center space-x-2"><i class="fa-solid fa-user-slash text-rose-500"></i><span>Delete & Anonymize Account</span></span><span class="text-[9px] uppercase font-bold tracking-wider">Art. 17</span>`;
  }
}

// Production Environment: Natural responsive viewport
try {
  localStorage.removeItem('plane_consumer_view_mode');
} catch (e) { }

function showToast(msg) {
  const existing = document.getElementById('planeToast');
  if (existing) existing.remove();
  const t = document.createElement('div');
  t.id = 'planeToast';
  t.className = "fixed bottom-6 left-1/2 -translate-x-1/2 bg-slate-900 text-white text-xs font-bold px-4 py-2.5 rounded-full shadow-2xl z-[100] border border-slate-700 flex items-center space-x-2";
  t.innerHTML = `<i class="fa-solid fa-circle-check text-brand"></i><span>${escapeHtml(msg)}</span>`;
  document.body.appendChild(t);
  setTimeout(() => { if (t) t.remove(); }, 3500);
}

function updateAuthUI() {
  const icon = document.getElementById('authProfileIcon') || document.getElementById('authHeaderIcon');
  const headerLabel = document.getElementById('authHeaderLabel');
  const headerBtn = document.getElementById('authHeaderBtn');
  const loggedOutView = document.getElementById('authLoggedOutView');
  const loggedInView = document.getElementById('authLoggedInView');
  const nameEl = document.getElementById('loggedInUserName');
  const emailEl = document.getElementById('loggedInUserEmail');

  if (window.currentUser) {
    if (icon) {
      icon.className = "fa-solid fa-circle-user text-sm text-brand";
    }
    if (headerLabel) {
      headerLabel.innerText = window.currentUser.full_name?.split(' ')[0] || 'Traveler';
    }
    if (headerBtn) {
      headerBtn.className = "h-9 px-3 rounded-xl border border-brand/50 dark:border-brand/40 bg-brand/10 dark:bg-[#1a1a1a] text-slate-900 dark:text-white hover:border-brand flex items-center space-x-2 text-xs font-bold transition shadow-xs shrink-0";
    }
    if (loggedOutView) loggedOutView.classList.add('hidden');
    if (loggedInView) loggedInView.classList.remove('hidden');
    if (nameEl) nameEl.innerText = window.currentUser.full_name || 'Traveler';
    if (emailEl) emailEl.innerText = window.currentUser.email || '';
  } else {
    if (icon) {
      icon.className = "fa-regular fa-circle-user text-base text-brand";
    }
    if (headerLabel) {
      headerLabel.innerText = 'Profile';
    }
    if (headerBtn) {
      headerBtn.className = "h-9 px-3 rounded-xl border border-slate-200 dark:border-[#333] bg-slate-50 dark:bg-[#1a1a1a] text-slate-700 dark:text-white hover:border-brand flex items-center space-x-2 text-xs font-bold transition shadow-xs shrink-0";
    }
    if (loggedOutView) loggedOutView.classList.remove('hidden');
    if (loggedInView) loggedInView.classList.add('hidden');
  }
}

function hideSplashScreen() {
  const splash = document.getElementById('appSplashScreen');
  if (splash && !splash.classList.contains('opacity-0')) {
    splash.classList.add('opacity-0', 'pointer-events-none');
    setTimeout(() => {
      if (splash.parentNode) splash.parentNode.removeChild(splash);
    }, 550);
  }
}

async function initConsumerApp() {
  // Safety auto-dismiss fallback for slow/unreachable networks
  setTimeout(hideSplashScreen, 2800);

  if ('scrollRestoration' in history) {
    history.scrollRestoration = 'manual';
  }
  window.scrollTo(0, 0);
  const appShell = document.getElementById('appShell');
  if (appShell) appShell.scrollTop = 0;
  syncItineraryDisplay();
  loadRegionalPolicy();

  // Validate HttpOnly cookie session against /auth/me without client-side token storage
  fetch(`${API_BASE}/auth/me`, { credentials: 'same-origin' })
    .then(r => {
      if (!r.ok) {
        window.currentUser = null;
        updateAuthUI();
        return null;
      }
      return r.json().then(j => {
        if (j && j.data) {
          window.currentUser = j.data;
          updateAuthUI();
        }
      });
    })
    .catch(() => {});

  const urlParams = new URLSearchParams(window.location.search);
  const bookingStatusParam = (urlParams.get('booking_status') || '').trim().toLowerCase();
  const bookingCodeParam = (urlParams.get('code') || '').trim();
  const authStatusParam = (urlParams.get('auth_status') || '').trim().toLowerCase();
  const authErrorParam = (urlParams.get('auth_error') || '').trim().toLowerCase();
  const initialJourney = urlParams.get('journey') || localStorage.getItem('plane_active_journey') || 'hotel';
  const initialQuery = urlParams.get('destination') || urlParams.get('city') || '';
  if (initialQuery) {
    const mobInput = document.getElementById('destinationInput');
    const deskInput = document.getElementById('destinationInputDesktop');
    if (mobInput) mobInput.value = initialQuery;
    if (deskInput) deskInput.value = initialQuery;
    const clearBtn = document.getElementById('clearSearchBtn');
    if (clearBtn) clearBtn.classList.remove('hidden');
  }
  switchJourney(initialJourney);

  // Restore persisted Map view mode (Default: list view like Flutter app)
  const savedMapMode = localStorage.getItem('plane_hotel_view_mode') || 'list';
  applyMapView(savedMapMode === 'map');

  if (bookingStatusParam) {
    handleBookingCallbackStatus(bookingStatusParam, bookingCodeParam);
  } else if (authStatusParam || authErrorParam) {
    handleOAuthCallbackStatus(authStatusParam, authErrorParam);
  }
}

function handleOAuthCallbackStatus(authStatus, authError) {
  hideSplashScreen();
  if (authStatus === 'google_success') {
    showToast('Signed in cleanly with Google!');
  } else if (authError) {
    const errorMap = {
      google_cancelled: 'Google sign-in was cancelled.',
      google_not_configured: 'Google OAuth is not configured on the server yet. Please sign in with Email or Instant OTP.',
      google_state_invalid: 'Google sign-in session expired or failed state check. Please try again.',
      google_email_unverified: 'Your Google account email must be verified before signing in.',
      google_privileged_account: 'Vendor and Admin accounts must sign in using Email and Password.',
      account_inactive: 'This account is inactive.',
    };
    showToast(errorMap[authError] || 'Google sign-in could not be completed. Please try Email or Instant OTP.');
  }
  if (window.history && typeof window.history.replaceState === 'function') {
    window.history.replaceState({}, document.title, window.location.pathname);
  }
}

function handleBookingCallbackStatus(bookingStatus, code) {
  hideSplashScreen();
  if (bookingStatus === 'success') {
    const resCodeEl = document.getElementById('successResCode');
    const propNameEl = document.getElementById('successPropName');
    const guideRowEl = document.getElementById('successGuideRow');
    if (resCodeEl) resCodeEl.innerText = code || 'CONFIRMED';
    if (propNameEl) propNameEl.innerText = 'Plan-E Verified Stay';
    if (guideRowEl) guideRowEl.classList.add('hidden');
    const successModal = document.getElementById('successModal');
    if (successModal) successModal.classList.remove('hidden');
    showToast(code ? `Booking confirmed (${code})!` : 'Payment confirmed! Reservation finalized.');
  } else if (bookingStatus === 'failed' || bookingStatus === 'cancelled' || bookingStatus === 'error') {
    const msg = bookingStatus === 'cancelled'
      ? 'Payment was cancelled. Your reservation hold has been released.'
      : 'Payment failed or could not be verified. Your reservation hold has been released.';
    showToast(code ? `${msg} (${code})` : msg);
  }
  if (window.history && typeof window.history.replaceState === 'function') {
    window.history.replaceState({}, document.title, window.location.pathname);
  }
}

function openAuthModal() {
  updateAuthUI();
  switchAuthMode('otp');
  syncSocialLoginButtons();
  document.getElementById('authModal').classList.remove('hidden');
}

function closeAuthModal() {
  document.getElementById('authModal').classList.add('hidden');
}

async function performLogin(email, password) {
  const errEl = document.getElementById('loginError');
  if (errEl) errEl.classList.add('hidden');
  const btn = document.getElementById('loginSubmitBtn');
  const originalText = btn ? btn.innerText : "Sign In";
  if (btn) {
    btn.innerText = "Signing in...";
    btn.disabled = true;
  }
  try {
    const res = await fetch(`${API_BASE}/auth/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: email.trim(), password: password })
    });
    const json = await res.json();
    if (!res.ok || !json.data) {
      throw new Error(json.detail || "Invalid email or password.");
    }
    window.currentUser = json.data.user;
    updateAuthUI();
    closeAuthModal();
    showToast(`Signed in as ${window.currentUser.full_name || 'Traveler'}`);
    return true;
  } catch (e) {
    console.error("Auth error:", e);
    if (errEl) {
      errEl.innerText = e.message || "Failed to log in. Please check credentials.";
      errEl.classList.remove('hidden');
    }
    return false;
  } finally {
    if (btn) {
      btn.innerText = originalText;
      btn.disabled = false;
    }
  }
}

let oauthProvidersCache = null;

async function fetchOAuthProviders() {
  if (oauthProvidersCache) return oauthProvidersCache;
  const res = await fetch(`${API_BASE}/auth/oauth/providers`);
  const json = await res.json();
  oauthProvidersCache = (json && json.data) || {};
  return oauthProvidersCache;
}

async function syncSocialLoginButtons() {
  try {
    const providers = await fetchOAuthProviders();
    const googleBtn = document.getElementById('socialGoogleBtn');
    const googleBadge = document.getElementById('socialGoogleBadge');
    const appleBtn = document.getElementById('socialAppleBtn');
    const appleBadge = document.getElementById('socialAppleBadge');

    if (googleBtn) {
      googleBtn.classList.toggle('opacity-70', !providers.google);
    }
    if (googleBadge) {
      googleBadge.classList.toggle('hidden', Boolean(providers.google));
    }
    if (appleBtn) {
      appleBtn.classList.toggle('opacity-70', !providers.apple);
    }
    if (appleBadge) {
      appleBadge.classList.toggle('hidden', Boolean(providers.apple));
    }
  } catch (_) {}
}

async function handleSocialLogin(provider) {
  if (String(provider || '').toLowerCase() === 'google') {
    try {
      const providers = await fetchOAuthProviders();
      if (providers.google) {
        showToast('Redirecting to Google sign-in...');
        window.location.assign(`${API_BASE}/auth/oauth/google/login`);
        return;
      }
      showToast('Google OAuth is not configured yet (set GOOGLE_OAUTH_CLIENT_ID & SECRET). Please sign in with Email or Instant OTP.');
      switchAuthMode('otp');
      return;
    } catch (e) {
      console.error('OAuth provider lookup error:', e);
    }
  }
  showToast(`${provider} OAuth is not yet enabled. Please sign in with Email or Instant OTP.`);
  switchAuthMode('otp');
}

let currentOtpPurpose = 'login';
let currentOtpTarget = '';

function switchAuthMode(mode) {
  const otpForm = document.getElementById('authOtpForm');
  const loginForm = document.getElementById('authLoginForm');
  const registerForm = document.getElementById('authRegisterForm');
  const tabOtp = document.getElementById('authTabOtp');
  const tabLogin = document.getElementById('authTabLogin');
  const tabRegister = document.getElementById('authTabRegister');

  const errLogin = document.getElementById('loginError');
  const errReg = document.getElementById('registerError');
  const errOtpSend = document.getElementById('otpSendError');
  const errOtpVerify = document.getElementById('otpVerifyError');
  if (errLogin) errLogin.classList.add('hidden');
  if (errReg) errReg.classList.add('hidden');
  if (errOtpSend) errOtpSend.classList.add('hidden');
  if (errOtpVerify) errOtpVerify.classList.add('hidden');

  const activeTab = "flex-1 py-1.5 text-xs font-bold rounded-lg bg-brand text-white border border-white/20 shadow-xs transition flex items-center justify-center space-x-1";
  const inactiveTab = "flex-1 py-1.5 text-xs font-semibold rounded-lg text-black/70 dark:text-white/70 hover:text-black dark:hover:text-white transition flex items-center justify-center space-x-1";

  if (tabOtp) tabOtp.className = inactiveTab;
  if (tabLogin) tabLogin.className = inactiveTab;
  if (tabRegister) tabRegister.className = inactiveTab;

  if (otpForm) otpForm.classList.add('hidden');
  if (loginForm) loginForm.classList.add('hidden');
  if (registerForm) registerForm.classList.add('hidden');

  const recoveryWrap = document.getElementById('otpRecoveryPasswordWrap');
  const newPwInput = document.getElementById('otpNewPassword');
  if (recoveryWrap) recoveryWrap.classList.add('hidden');
  if (newPwInput) newPwInput.value = '';

  if (mode === 'otp') {
    currentOtpPurpose = 'login';
    if (otpForm) otpForm.classList.remove('hidden');
    if (tabOtp) tabOtp.className = activeTab;
  } else if (mode === 'login') {
    if (loginForm) loginForm.classList.remove('hidden');
    if (tabLogin) tabLogin.className = activeTab;
  } else if (mode === 'register') {
    if (registerForm) registerForm.classList.remove('hidden');
    if (tabRegister) tabRegister.className = activeTab;
  }
}

function resetOtpStep() {
  const stepSend = document.getElementById('otpStepSend');
  const stepVerify = document.getElementById('otpStepVerify');
  if (stepSend) stepSend.classList.remove('hidden');
  if (stepVerify) stepVerify.classList.add('hidden');
  const codeInput = document.getElementById('otpCodeInput');
  if (codeInput) codeInput.value = '';
  const newPwInput = document.getElementById('otpNewPassword');
  if (newPwInput) newPwInput.value = '';
}

function startPasswordRecovery() {
  switchAuthMode('otp');
  currentOtpPurpose = 'recovery';
  const recoveryWrap = document.getElementById('otpRecoveryPasswordWrap');
  if (recoveryWrap) recoveryWrap.classList.remove('hidden');
  showToast("Enter your email or phone to receive a recovery OTP code.");
}

async function requestOtpCode() {
  const input = document.getElementById('otpTargetInput');
  const errEl = document.getElementById('otpSendError');
  const btn = document.getElementById('otpSendBtn');
  if (errEl) errEl.classList.add('hidden');

  const target = (input ? input.value : '').trim();
  if (!target) {
    if (errEl) {
      errEl.innerText = "Please enter your Gmail address or phone number.";
      errEl.classList.remove('hidden');
    }
    return;
  }

  const originalHtml = btn ? btn.innerHTML : "Send 6-Digit OTP";
  if (btn) {
    btn.innerHTML = `<i class="fa-solid fa-circle-notch fa-spin text-xs"></i><span>Dispatching Code...</span>`;
    btn.disabled = true;
  }

  try {
    const res = await fetch(`${API_BASE}/auth/otp/send`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ target: target, purpose: currentOtpPurpose })
    });
    const json = await res.json();
    if (!res.ok) {
      throw new Error(json.detail || "Unable to send verification code.");
    }

    currentOtpTarget = target;
    const targetDisplay = document.getElementById('otpTargetDisplay');
    if (targetDisplay) targetDisplay.innerText = target;

    const stepSend = document.getElementById('otpStepSend');
    const stepVerify = document.getElementById('otpStepVerify');
    if (stepSend) stepSend.classList.add('hidden');
    if (stepVerify) stepVerify.classList.remove('hidden');
    const recoveryWrap = document.getElementById('otpRecoveryPasswordWrap');
    if (recoveryWrap) {
      recoveryWrap.classList.toggle('hidden', currentOtpPurpose !== 'recovery');
    }

    const isLocalDevHost = ["localhost", "127.0.0.1", "::1", ""].includes(window.location.hostname);
    const rawDevHint = (isLocalDevHost && json && json.data && json.data.dev_code_hint != null)
      ? String(json.data.dev_code_hint).trim()
      : "";
    const hintMsg = (rawDevHint && rawDevHint !== "undefined" && rawDevHint !== "null")
      ? ` (Code: ${rawDevHint})`
      : "";
    showToast(`Verification code sent to ${target}!${hintMsg}`);

    const codeInput = document.getElementById('otpCodeInput');
    if (codeInput) {
      codeInput.value = '';
      codeInput.focus();
    }
  } catch (err) {
    if (errEl) {
      errEl.innerText = err.message || "Failed to send code.";
      errEl.classList.remove('hidden');
    }
  } finally {
    if (btn) {
      btn.innerHTML = originalHtml;
      btn.disabled = false;
    }
  }
}

async function submitOtpVerification() {
  const codeInput = document.getElementById('otpCodeInput');
  const errEl = document.getElementById('otpVerifyError');
  const btn = document.getElementById('otpVerifyBtn');
  if (errEl) errEl.classList.add('hidden');

  const code = (codeInput ? codeInput.value : '').trim();
  if (!code || code.length < 6) {
    if (errEl) {
      errEl.innerText = "Please enter the full 6-digit verification code.";
      errEl.classList.remove('hidden');
    }
    return;
  }

  let newPassword = null;
  if (currentOtpPurpose === 'recovery') {
    const newPwEl = document.getElementById('otpNewPassword');
    newPassword = (newPwEl ? newPwEl.value : '');
    if (!newPassword || newPassword.length < 8) {
      if (errEl) {
        errEl.innerText = "Please enter a new password of at least 8 characters.";
        errEl.classList.remove('hidden');
      }
      return;
    }
  }

  const originalHtml = btn ? btn.innerHTML : "Verify & Continue";
  if (btn) {
    btn.innerHTML = `<i class="fa-solid fa-circle-notch fa-spin text-xs"></i><span>Verifying Code...</span>`;
    btn.disabled = true;
  }

  try {
    const otpPayload = {
      target: currentOtpTarget,
      otp_code: code,
      purpose: currentOtpPurpose
    };
    if (currentOtpPurpose === 'recovery' && newPassword) {
      otpPayload.new_password = newPassword;
    }
    const res = await fetch(`${API_BASE}/auth/otp/verify`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(otpPayload)
    });
    const json = await res.json();
    if (!res.ok || !json.data) {
      throw new Error(json.detail || "Verification failed. Check the code and try again.");
    }

    window.currentUser = json.data.user;

    updateAuthUI();
    closeAuthModal();
    resetOtpStep();
    showToast(`Welcome, ${window.currentUser.full_name || 'Traveler'}!`);
  } catch (err) {
    if (errEl) {
      errEl.innerText = err.message || "Invalid or expired code.";
      errEl.classList.remove('hidden');
    }
  } finally {
    if (btn) {
      btn.innerHTML = originalHtml;
      btn.disabled = false;
    }
  }
}

async function handleRegister(e) {
  e.preventDefault();
  const fullName = document.getElementById('registerFullName').value.trim();
  const email = document.getElementById('registerEmail').value.trim();
  const password = document.getElementById('registerPassword').value;
  const phone = document.getElementById('registerPhone')?.value?.trim() || null;
  const errEl = document.getElementById('registerError');
  if (errEl) errEl.classList.add('hidden');
  const btn = document.getElementById('registerSubmitBtn');
  const originalHtml = btn ? btn.innerHTML : "Create Account";
  if (btn) {
    btn.innerHTML = `<i class="fa-solid fa-circle-notch fa-spin"></i><span>Creating Account...</span>`;
    btn.disabled = true;
  }

  try {
    const res = await fetch(`${API_BASE}/auth/register`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        full_name: fullName,
        email: email,
        password: password,
        phone_number: phone,
        role: "CUSTOMER"
      })
    });
    const json = await res.json();
    if (!res.ok) {
      throw new Error(json.detail || "Registration failed. Email may already be in use.");
    }
    showToast("Account created successfully! Signing in...");
    await performLogin(email, password);
  } catch (err) {
    if (errEl) {
      errEl.innerText = err.message || "Failed to create account.";
      errEl.classList.remove('hidden');
    }
  } finally {
    if (btn) {
      btn.innerHTML = originalHtml;
      btn.disabled = false;
    }
  }
}

async function handleEmailLogin(e) {
  e.preventDefault();
  const email = document.getElementById('loginEmail').value.trim();
  const password = document.getElementById('loginPassword').value;
  await performLogin(email, password);
}

async function handleLogout(silent = false) {
  const wasSignedIn = Boolean(window.currentUser);
  window.currentUser = null;
  updateAuthUI();
  if (wasSignedIn && !silent) {
    try {
      await fetch(`${API_BASE}/auth/logout`, {
        method: 'POST',
        credentials: 'same-origin'
      });
    } catch (_) {}
  }
  if (!silent) {
    closeAuthModal();
    showToast("Signed out successfully.");
  }
}

function clearSearchInput() {
  const mobInput = document.getElementById('destinationInput');
  const deskInput = document.getElementById('destinationInputDesktop');
  if (mobInput) mobInput.value = '';
  if (deskInput) deskInput.value = '';
  const clearBtn = document.getElementById('clearSearchBtn');
  if (clearBtn) clearBtn.classList.add('hidden');
  if (currentJourney === 'hotel') loadHotels();
  else loadResorts();
}

function handleDestinationSearch(val) {
  clearTimeout(searchDebounce);
  const mobInput = document.getElementById('destinationInput');
  const deskInput = document.getElementById('destinationInputDesktop');
  const q = (val !== undefined ? val : (deskInput && deskInput.value) || (mobInput && mobInput.value) || '').trim();

  if (mobInput && mobInput.value !== q) mobInput.value = q;
  if (deskInput && deskInput.value !== q) deskInput.value = q;

  const clearBtn = document.getElementById('clearSearchBtn');
  if (clearBtn) {
    if (q.length > 0) clearBtn.classList.remove('hidden');
    else clearBtn.classList.add('hidden');
  }
  searchDebounce = setTimeout(() => {
    if (currentJourney === 'hotel') {
      loadHotels(q);
    } else if (currentJourney === 'resort') {
      loadResorts(q);
    } else {
      loadGuides(q);
    }
  }, 300);
}

function applyMapView(showMap) {
  isMapView = showMap;
  const mapContainer = document.getElementById('mapViewContainer');
  const btn = document.getElementById('mapToggleBtn');
  const icon = document.getElementById('mapToggleIcon');
  const text = document.getElementById('mapToggleText');

  const btnDesk = document.getElementById('mapToggleBtnDesktop');
  const iconDesk = document.getElementById('mapToggleIconDesktop');
  const textDesk = document.getElementById('mapToggleTextDesktop');

  const activeBtnClasses = ['bg-slate-200', 'dark:bg-white/20', 'border-slate-800', 'dark:border-white', 'text-black', 'dark:text-white', 'font-extrabold'];
  const inactiveBtnClasses = ['bg-slate-50', 'dark:bg-[#1a1a1a]', 'border-slate-200', 'dark:border-[#333]', 'text-black', 'dark:text-white', 'font-semibold'];

  if (isMapView) {
    // Button shows "List" with active highlight
    if (icon) icon.className = 'fa-solid fa-list text-black dark:text-white text-xs';
    if (text) text.innerText = 'List';
    if (btn) {
      inactiveBtnClasses.forEach(c => btn.classList.remove(c));
      activeBtnClasses.forEach(c => btn.classList.add(c));
    }

    if (iconDesk) iconDesk.className = 'fa-solid fa-list text-black dark:text-white text-xs';
    if (textDesk) textDesk.innerText = 'List';
    if (btnDesk) {
      inactiveBtnClasses.forEach(c => btnDesk.classList.remove(c));
      activeBtnClasses.forEach(c => btnDesk.classList.add(c));
    }

    // Show the map, results feed stays visible
    if (mapContainer) mapContainer.classList.remove('hidden');

    if (!leafletMap) {
      initLeafletMap();
    } else {
      setTimeout(() => {
        leafletMap.invalidateSize();
      }, 150);
    }
    const items = currentJourney === 'hotel' ? currentHotels : currentResorts;
    if (items && items.length > 0) {
      renderMapMarkers(items, currentJourney);
      setTimeout(() => { resetMapBounds(); }, 200);
    }
  } else {
    // Button shows "Map" with inactive style
    if (icon) icon.className = 'fa-solid fa-map text-black dark:text-white text-xs';
    if (text) text.innerText = 'Map';
    if (btn) {
      activeBtnClasses.forEach(c => btn.classList.remove(c));
      inactiveBtnClasses.forEach(c => btn.classList.add(c));
    }

    if (iconDesk) iconDesk.className = 'fa-solid fa-map text-black dark:text-white text-xs';
    if (textDesk) textDesk.innerText = 'Map';
    if (btnDesk) {
      activeBtnClasses.forEach(c => btnDesk.classList.remove(c));
      inactiveBtnClasses.forEach(c => btnDesk.classList.add(c));
    }

    // Hide the map, results feed stays visible
    if (mapContainer) mapContainer.classList.add('hidden');
  }
}

function toggleMapView() {
  applyMapView(!isMapView);
  localStorage.setItem('plane_hotel_view_mode', isMapView ? 'map' : 'list');
}

function resetMapBounds() {
  if (!leafletMap || !mapMarkersGroup) return;
  const items = currentJourney === 'hotel' ? currentHotels : currentResorts;
  const bangaloreItems = items.filter(it => (it.city && it.city.toLowerCase().includes('bangalore')) || (it.country && it.country.toLowerCase().includes('india')));
  if (bangaloreItems.length > 0) {
    const bGroup = L.featureGroup(bangaloreItems.map(m => L.marker([m.latitude, m.longitude])));
    leafletMap.fitBounds(bGroup.getBounds().pad(0.35), { maxZoom: 13 });
  } else {
    const bounds = mapMarkersGroup.getBounds();
    if (bounds.isValid()) {
      leafletMap.fitBounds(bounds.pad(0.2));
    }
  }
}

// =========================================================================
// MAP DOCKING SYSTEM (SWAPPABLE PROVIDERS - BATTERY SWAP ARCHITECTURE)
// To switch map vendors across Desktop & Mobile Web, simply change activeProvider!
// =========================================================================
const MapDock = {
  // ⚡ BATTERY SWAP: Change this single value to switch map providers!
  // Options: 'osm' | 'mapTiler' | 'stadia' | 'cartoVoyager'
  activeProvider: 'osm',

  // Optional API keys for hosted providers (leave empty for keyless providers)
  keys: {
    mapTiler: '',
    stadia: '',
    carto: ''
  },

  providers: {
    // 1. OpenStreetMap: 100% free, universal rural Asian village coverage, zero setup required
    osm: {
      name: 'OpenStreetMap Standard',
      url: 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',
      options: {
        maxZoom: 19,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
      }
    },

    // 2. MapTiler: Official OpenMapTiles worldwide dataset (100,000 requests/month free tier)
    mapTiler: {
      name: 'MapTiler Streets v2',
      getUrl: (key) => key ? `https://api.maptiler.com/maps/streets-v2/{z}/{x}/{y}.png?key=${key}` : 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',
      options: {
        maxZoom: 19,
        attribution: '&copy; <a href="https://www.maptiler.com/">MapTiler</a> &copy; <a href="https://www.openstreetmap.org/copyright">OSM</a>'
      }
    },

    // 3. Stadia Maps: Alidade Smooth / Outdoors style (200,000 requests/month free tier)
    stadia: {
      name: 'Stadia Maps Alidade',
      getUrl: (key) => key ? `https://tiles.stadiamaps.com/tiles/alidade_smooth/{z}/{x}/{y}{r}.png?api_key=${key}` : 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',
      options: {
        maxZoom: 20,
        attribution: '&copy; <a href="https://stadiamaps.com/">Stadia Maps</a> &copy; <a href="https://www.openstreetmap.org/copyright">OSM</a>'
      }
    },

    // 4. CartoDB Voyager: Clean travel map raster styling
    cartoVoyager: {
      name: 'CartoDB Voyager',
      getUrl: (key) => key ? `https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png?api_key=${key}` : 'https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png',
      options: {
        subdomains: 'abcd',
        maxZoom: 20,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> &copy; <a href="https://carto.com/attributions">CARTO</a>'
      }
    }
  },

  // Returns a fully configured Leaflet tile layer based on activeProvider
  createTileLayer() {
    const prov = this.providers[this.activeProvider] || this.providers.osm;
    const key = this.keys[this.activeProvider] || '';
    const tileUrl = prov.getUrl ? prov.getUrl(key) : prov.url;
    return L.tileLayer(tileUrl, prov.options);
  }
};

function initLeafletMap() {
  const mapEl = document.getElementById('consumerMap');
  if (!mapEl) return;
  if (!mapEl.classList.contains('leaflet-container')) {
    mapEl.classList.add('leaflet-container');
  }

  if (leafletMap) {
    leafletMap.invalidateSize();
    return;
  }

  leafletMap = L.map('consumerMap', {
    zoomControl: false
  }).setView([23.8103, 90.4125], 11);

  L.control.zoom({ position: 'bottomright' }).addTo(leafletMap);

  // Plugs directly into the MapDock provider system
  MapDock.createTileLayer().addTo(leafletMap);

  mapMarkersGroup = L.featureGroup().addTo(leafletMap);

  // Real-time map viewport listener (Search as I move)
  leafletMap.on('moveend', () => {
    if (searchAsMapMoves) {
      applyMapViewportFilter();
    }
  });

  setTimeout(() => {
    leafletMap.invalidateSize();
    resetMapBounds();
  }, 250);
}

function locateOnMap(id) {
  if (!isMapView) {
    applyMapView(true);
  }
  const items = currentJourney === 'hotel' ? currentHotels : currentResorts;
  const item = items.find(x => x.id === id);
  if (!item || !item.latitude || !item.longitude) return;

  highlightCard(id, false);

  const mapContainer = document.getElementById('mapViewContainer');
  if (mapContainer) {
    mapContainer.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }

  setTimeout(() => {
    if (leafletMap) {
      leafletMap.invalidateSize();
      leafletMap.flyTo([item.latitude, item.longitude], 15, {
        animate: true,
        duration: 0.6
      });
      const marker = markersById[id];
      if (marker) {
        marker.openPopup();
      }
    }
  }, 200);
}

function highlightCard(id, scrollToList = false) {
  document.querySelectorAll('.property-card').forEach(el => {
    el.classList.remove('ring-4', 'ring-brand', 'border-brand', 'scale-[1.01]', 'shadow-xl');
  });
  const card = document.getElementById(`prop-card-${id}`);
  if (card) {
    card.classList.add('ring-4', 'ring-brand', 'border-brand', 'scale-[1.01]', 'shadow-xl');
    if (scrollToList) {
      card.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
  }
}

function renderMapMarkers(items, type) {
  if (!leafletMap || !mapMarkersGroup) return;
  const mapEl = document.getElementById('consumerMap');
  if (mapEl && !mapEl.classList.contains('leaflet-container')) {
    mapEl.classList.add('leaflet-container');
  }
  leafletMap.invalidateSize();
  mapMarkersGroup.clearLayers();
  markersById = {};

  if (!items || items.length === 0) return;

  const isResort = type === 'resort';

  items.forEach(item => {
    if (!item.latitude || !item.longitude) return;

    const price = isResort
      ? `From ৳${item.starting_price_per_night}`
      : `৳${item.min_price_per_night}`;

    const pinVariant = isResort ? 'resort' : 'hotel';

    const customIcon = L.divIcon({
      className: 'custom-map-pin',
      html: `
        <div class="map-pin-badge map-pin-${pinVariant} text-white font-extrabold text-[11px] px-2.5 py-1 rounded-full shadow-lg border-2 border-white flex items-center justify-center cursor-pointer hover:scale-110 transition whitespace-nowrap transform -translate-x-1/2 -translate-y-1/2">
          ${escapeHtml(price)}
        </div>
      `,
      iconSize: [60, 24],
      iconAnchor: [0, 0]
    });

    const marker = L.marker([item.latitude, item.longitude], { icon: customIcon });

    const safeItemId = escapeHtml(item.id);
    const safeItemName = escapeHtml(item.name);
    const safeItemCity = escapeHtml(item.city);
    const safeItemScore = escapeHtml(item.review_score);
    const safeItemCover = safeUrl(item.cover_image_url, 'https://images.unsplash.com/photo-1566073771259-6a8506099945?auto=format&fit=crop&w=800&q=80');

    const popupHtml = `
      <div class="map-popup-card p-1 font-sans">
        <img src="${safeItemCover}" class="map-popup-img" alt="">
        <div class="map-popup-title">${safeItemName}</div>
        <div class="map-popup-meta">⭐ ${safeItemScore} • ${safeItemCity}</div>
        <div class="map-popup-price map-popup-price-${pinVariant}">${escapeHtml(price)} / nt</div>
        <button type="button" data-click="openPropertyDetail" data-arg0="${safeItemId}" data-arg1="${pinVariant}" class="map-popup-btn">
          View Details
        </button>
      </div>
    `;

    marker.bindPopup(popupHtml, { maxWidth: 220, closeButton: false });

    marker.on('click', () => {
      highlightCard(item.id, true);
    });

    markersById[item.id] = marker;
    mapMarkersGroup.addLayer(marker);
  });

  try {
    // Focus primarily on Dhaka / Bangladesh destination
    const dhakaItems = items.filter(it => (it.city && it.city.toLowerCase().includes('dhaka')) || (it.country && it.country.toLowerCase().includes('bangladesh')));
    if (dhakaItems.length > 0) {
      const dGroup = L.featureGroup(dhakaItems.map(m => L.marker([m.latitude, m.longitude])));
      leafletMap.fitBounds(dGroup.getBounds().pad(0.35), { maxZoom: 12 });
    } else {
      const bounds = mapMarkersGroup.getBounds();
      if (bounds.isValid()) {
        leafletMap.fitBounds(bounds.pad(0.2));
      }
    }
  } catch (e) {
    leafletMap.setView([23.8103, 90.4125], 11);
  }
}

function toggleSearchAsMapMoves(enabled) {
  searchAsMapMoves = enabled;
  if (searchAsMapMoves) {
    applyMapViewportFilter();
  } else {
    const items = currentJourney === 'hotel' ? currentHotels : currentResorts;
    items.forEach(p => {
      const card = document.getElementById(`prop-card-${p.id}`);
      if (card) card.classList.remove('hidden');
    });
    const countEl = document.getElementById('mapPropertiesCount');
    if (countEl) countEl.innerText = "Interactive property pins";
  }
}

function applyMapViewportFilter() {
  if (!leafletMap || currentJourney === 'guide') return;
  const bounds = leafletMap.getBounds();
  const items = currentJourney === 'hotel' ? currentHotels : currentResorts;
  let visibleCount = 0;
  items.forEach(p => {
    const card = document.getElementById(`prop-card-${p.id}`);
    if (!p.latitude || !p.longitude) {
      if (card) card.classList.remove('hidden');
      return;
    }
    const isInside = bounds.contains([parseFloat(p.latitude), parseFloat(p.longitude)]);
    if (card) {
      if (isInside) {
        card.classList.remove('hidden');
        visibleCount++;
      } else {
        card.classList.add('hidden');
      }
    }
  });

  const countEl = document.getElementById('mapPropertiesCount');
  if (countEl) {
    countEl.innerText = `${visibleCount} properties in map viewport`;
  }
}

function selectPaymentMethod(method) {
  selectedPaymentMethod = method;
  const methods = ['card', 'wallet', 'regional'];
  methods.forEach(m => {
    const btn = document.getElementById(`payMethod-${m}`);
    const view = document.getElementById(`payForm${m.charAt(0).toUpperCase() + m.slice(1)}`);
    if (btn) {
      if (m === method) {
        btn.className = "py-2.5 px-2 rounded-xl border border-slate-800 dark:border-white bg-slate-200 dark:bg-white/20 text-black dark:text-white font-extrabold flex flex-col items-center justify-center space-y-1 transition";
      } else {
        btn.className = "py-2.5 px-2 rounded-xl border border-slate-200 dark:border-slate-700 text-black dark:text-white hover:border-slate-400 dark:hover:border-slate-500 flex flex-col items-center justify-center space-y-1 transition";
      }
    }
    if (view) {
      if (m === method) view.classList.remove('hidden');
      else view.classList.add('hidden');
    }
  });

  const payBtnText = document.getElementById('payBtnText');
  if (payBtnText) {
    if (method === 'wallet') payBtnText.innerText = `Authorize with Apple / Google Pay`;
    else if (method === 'regional') payBtnText.innerText = `Proceed with Instant Payment`;
    else payBtnText.innerText = `Confirm & Pay`;
  }
}

function openFiltersModal() {
  const modal = document.getElementById('filtersModal');
  if (modal) modal.classList.remove('hidden');
}

function closeFiltersModal() {
  const modal = document.getElementById('filtersModal');
  if (modal) modal.classList.add('hidden');
}

function selectMinRating(r) {
  filterMinRating = r;
  [0, 3, 4, 4.5].forEach(val => {
    const btn = document.getElementById(`ratingBtn-${val}`);
    if (!btn) return;
    if (val === r) {
      btn.className = "py-2 rounded-xl border border-slate-800 dark:border-white bg-slate-200 dark:bg-white/20 text-black dark:text-white font-extrabold";
    } else {
      btn.className = "py-2 rounded-xl border border-slate-200 dark:border-slate-700 text-black dark:text-white";
    }
  });
}

function resetFilters() {
  selectedSort = 'recommended';
  filterMaxPrice = null;
  filterMinRating = 0;
  filterAmenities = [];
  ['pool', 'beach', 'spa', 'wifi', 'gym', 'breakfast'].forEach(k => {
    const cb = document.getElementById(`amenity-${k}`);
    if (cb) cb.checked = false;
  });
  const sortSel = document.getElementById('filterSortSelect');
  const maxIn = document.getElementById('filterMaxPriceInput');
  if (sortSel) sortSel.value = 'recommended';
  if (maxIn) maxIn.value = '';
  selectMinRating(0);
  closeFiltersModal();
  if (currentJourney === 'hotel') loadHotels();
  else if (currentJourney === 'resort') loadResorts();
  else loadGuides();
}

function handleFiltersSubmit(e) {
  if (e) e.preventDefault();
  const sortSel = document.getElementById('filterSortSelect');
  const maxIn = document.getElementById('filterMaxPriceInput');
  selectedSort = sortSel ? sortSel.value : 'recommended';
  filterMaxPrice = maxIn && maxIn.value ? parseFloat(maxIn.value) : null;
  filterAmenities = [];
  ['pool', 'beach', 'spa', 'wifi', 'gym', 'breakfast'].forEach(k => {
    const cb = document.getElementById(`amenity-${k}`);
    if (cb && cb.checked) filterAmenities.push(cb.value);
  });
  closeFiltersModal();
  if (currentJourney === 'hotel') loadHotels();
  else if (currentJourney === 'resort') loadResorts();
  else loadGuides();
}

function switchJourney(type) {
  currentJourney = type;
  localStorage.setItem('plane_active_journey', type);
  const hotelBtn = document.getElementById('tab-hotel');
  const resortBtn = document.getElementById('tab-resort');
  const guideBtn = document.getElementById('tab-guide');
  const hotelMobBtn = document.getElementById('tab-hotel-mobile');
  const resortMobBtn = document.getElementById('tab-resort-mobile');
  const guideMobBtn = document.getElementById('tab-guide-mobile');

  const activeClass = "flex-1 py-2 rounded-xl text-xs font-bold transition flex items-center justify-center space-x-1.5 bg-brand text-white border border-white/20 active-tab shadow-sm";
  const inactiveClass = "flex-1 py-2 rounded-xl text-xs font-bold transition flex items-center justify-center space-x-1.5 text-black/70 dark:text-white/70 hover:text-black dark:hover:text-white";

  [hotelBtn, resortBtn, guideBtn, hotelMobBtn, resortMobBtn, guideMobBtn].forEach(b => {
    if (b) b.className = inactiveClass;
  });

  const destInput = document.getElementById('destinationInput');
  const destInputDesk = document.getElementById('destinationInputDesktop');
  const currentQuery = (destInputDesk && destInputDesk.value) || (destInput && destInput.value) || '';

  if (type === 'hotel') {
    if (hotelBtn) hotelBtn.className = activeClass;
    if (hotelMobBtn) hotelMobBtn.className = activeClass;
    if (destInput) destInput.placeholder = "Where to? (e.g. Dhaka, Gulshan, Banani)";
    if (destInputDesk) destInputDesk.placeholder = "Where to? (e.g. Dhaka, Gulshan, Banani)";
    loadHotels(currentQuery);
  } else if (type === 'resort') {
    if (resortBtn) resortBtn.className = activeClass;
    if (resortMobBtn) resortMobBtn.className = activeClass;
    if (destInput) destInput.placeholder = "Where to? (e.g. Gazipur, Padma, Sreepur)";
    if (destInputDesk) destInputDesk.placeholder = "Where to? (e.g. Gazipur, Padma, Sreepur)";
    loadResorts(currentQuery);
  } else if (type === 'guide') {
    if (guideBtn) guideBtn.className = activeClass;
    if (guideMobBtn) guideMobBtn.className = activeClass;
    if (destInput) destInput.placeholder = "Search guides by specialty (Snorkeling, Hiking) or language...";
    if (destInputDesk) destInputDesk.placeholder = "Search guides by specialty (Snorkeling, Hiking) or language...";
    loadGuides(currentQuery);
  }

  if (isMapView && type !== 'guide') {
    setTimeout(() => {
      if (leafletMap) {
        leafletMap.invalidateSize();
      }
      const items = type === 'hotel' ? currentHotels : currentResorts;
      if (items && items.length > 0) {
        renderMapMarkers(items, type);
        resetMapBounds();
      }
    }, 150);
  }
}

// --- PRINTABLE TRAVEL VOUCHER MODAL ---
function openVoucherModal(tripId) {
  const t = currentTripsById[tripId];
  if (!t) return;
  document.getElementById('voucherReservationCode').innerText = t.reservation_code;
  document.getElementById('voucherStatusBadge').innerText = t.status;
  document.getElementById('voucherPropertyName').innerText = t.property_name;
  document.getElementById('voucherPropertyType').innerText = (t.booking_type || '').includes('RESORT') ? 'Luxury Sanctuary Resort' : 'City Hotel';
  document.getElementById('voucherGuestCount').innerText = `${t.guest_count || 2} Guests (${t.total_nights} Nights)`;
  document.getElementById('voucherCheckIn').innerText = t.check_in_date;
  document.getElementById('voucherCheckOut').innerText = t.check_out_date;
  document.getElementById('voucherTotalPaid').innerText = `৳${t.total_amount} ${t.currency || 'BDT'}`;

  const guideRow = document.getElementById('voucherGuideRow');
  if (t.guide_item) {
    guideRow.classList.remove('hidden');
    document.getElementById('voucherGuidePhoto').src = safeUrl(t.guide_item.guide_photo_url, 'https://images.unsplash.com/photo-1534528741775-53994a69daeb?auto=format&fit=crop&w=300');
    document.getElementById('voucherGuideName').innerText = `Bundled Guide: ${t.guide_item.guide_name}`;
    document.getElementById('voucherGuideDate').innerText = `Exclusivity Confirmed for ${t.guide_item.service_date}`;
  } else {
    guideRow.classList.add('hidden');
  }

  document.getElementById('voucherModal').classList.remove('hidden');
}

function closeVoucherModal() {
  document.getElementById('voucherModal').classList.add('hidden');
}

// --- DEDICATED CERTIFIED LOCAL GUIDES ROSTER ---
async function loadGuides(query = '') {
  const feed = document.getElementById('resultsFeed');
  if (!feed) return;
  feed.innerHTML = `
    <div class="col-span-full flex flex-col items-center justify-center py-16 space-y-3">
      <i class="fa-solid fa-circle-notch fa-spin text-brand text-3xl"></i>
      <p class="text-xs text-slate-400 font-semibold">Discovering certified local guides & resident naturalists...</p>
    </div>`;

  try {
    const url = `${API_BASE}/guides`;
    const res = await fetch(url);
    const json = await res.json();
    let guides = json.data || [];

    // Text query search
    if (query) {
      const q = query.toLowerCase();
      guides = guides.filter(g =>
        (g.full_name && g.full_name.toLowerCase().includes(q)) ||
        (g.headline && g.headline.toLowerCase().includes(q)) ||
        (g.specialties && g.specialties.some(s => s.toLowerCase().includes(q))) ||
        (g.languages && g.languages.some(l => l.toLowerCase().includes(q)))
      );
    }

    // Apply Price Filter
    if (filterMaxPrice) {
      guides = guides.filter(g => parseFloat(g.daily_rate || 0) <= filterMaxPrice);
    }

    // Apply Min Rating Filter
    if (filterMinRating > 0) {
      guides = guides.filter(g => parseFloat(g.rating || 0) >= filterMinRating);
    }

    // Apply Sorting
    if (selectedSort === 'price_low') {
      guides.sort((a, b) => parseFloat(a.daily_rate || 0) - parseFloat(b.daily_rate || 0));
    } else if (selectedSort === 'price_high') {
      guides.sort((a, b) => parseFloat(b.daily_rate || 0) - parseFloat(a.daily_rate || 0));
    } else if (selectedSort === 'rating') {
      guides.sort((a, b) => parseFloat(b.rating || 0) - parseFloat(a.rating || 0));
    }

    currentGuides = guides;

    const bannerHtml = `
      <div class="col-span-full bg-gradient-to-r from-amber-500/10 via-amber-500/5 to-transparent border border-amber-500/30 rounded-3xl p-6 sm:p-8 flex flex-col md:flex-row items-start md:items-center justify-between gap-6 shadow-sm mb-2">
        <div class="space-y-2 max-w-2xl">
          <div class="flex items-center space-x-2">
            <span class="bg-amber-500 text-black text-[10px] font-black uppercase px-2.5 py-0.5 rounded-full tracking-wider shadow-sm flex items-center gap-1">
              <i class="fa-solid fa-clock text-[9px]"></i> Coming Soon to Production v1.1
            </span>
            <span class="text-xs text-amber-600 dark:text-amber-400 font-bold">Curated Resident Guides</span>
          </div>
          <h2 class="text-2xl font-black text-slate-900 dark:text-white">Resident Local Tour Guides</h2>
          <p class="text-xs text-slate-600 dark:text-slate-300 leading-relaxed">
            We are actively vetting and onboarding certified resident naturalists and cultural guides across our resort destinations. Explore verified preview profiles below or join our VIP waitlist to get early-access booking notifications!
          </p>
        </div>
        <div class="flex flex-col sm:flex-row gap-3 w-full md:w-auto shrink-0">
          <button data-click="handleGuideWaitlist" class="px-5 py-3 rounded-2xl bg-amber-500 hover:bg-amber-400 text-slate-950 font-black text-xs transition shadow-md flex items-center justify-center space-x-2">
            <i class="fa-solid fa-bell"></i>
            <span>Join VIP Waitlist</span>
          </button>
          <button data-click="switchJourney" data-arg0="resort" class="px-5 py-3 rounded-2xl bg-white dark:bg-slate-800 text-slate-800 dark:text-white font-bold text-xs border border-slate-200 dark:border-slate-700 hover:border-amber-500 transition flex items-center justify-center space-x-1.5 shadow-sm">
            <i class="fa-solid fa-umbrella-beach text-amber-500"></i>
            <span>Explore Resorts</span>
          </button>
        </div>
      </div>
    `;

    if (guides.length === 0) {
      feed.innerHTML = bannerHtml + `
        <div class="col-span-full text-center py-12 space-y-2">
          <i class="fa-solid fa-person-hiking text-3xl text-slate-400"></i>
          <p class="text-xs text-slate-500 font-bold">No certified local guides matching criteria.</p>
          <button data-click="resetFilters" data-then="clearSearchInput" class="text-xs text-brand font-bold hover:underline">Reset Filters</button>
        </div>`;
      return;
    }

    feed.innerHTML = bannerHtml + guides.map(g => {
      const safeGid = escapeHtml(g.id);
      const safeGPhoto = safeUrl(g.profile_photo_url, 'https://images.unsplash.com/photo-1534528741775-53994a69daeb?auto=format&fit=crop&w=400&q=80');
      return `
        <div class="bg-white dark:bg-darkcard border border-slate-200 dark:border-darkborder rounded-3xl overflow-hidden shadow-sm hover:shadow-xl transition-all duration-300 flex flex-col justify-between group">
          <!-- Guide Photo with Gradient & Verification Badges -->
          <div data-click="showGuideModal" data-arg0="${safeGid}" class="relative h-52 cursor-pointer overflow-hidden">
            <img src="${safeGPhoto}" class="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500" data-fallback-src="https://images.unsplash.com/photo-1534528741775-53994a69daeb?auto=format&fit=crop&w=400&q=80">
            <div class="absolute inset-0 bg-gradient-to-t from-black/85 via-black/20 to-transparent pointer-events-none"></div>
            
            <div class="absolute top-3 left-3 flex gap-1.5 flex-wrap">
              <span class="bg-amber-500 text-black text-[10px] font-black uppercase px-2.5 py-0.5 rounded-full shadow-sm flex items-center space-x-1">
                <i class="fa-solid fa-clock text-[9px] mr-1"></i> Preview Profile
              </span>
              ${g.is_verified ? `
                <span class="bg-blue-600/90 text-white text-[10px] font-bold px-2 py-0.5 rounded-full backdrop-blur-xs shadow-sm flex items-center space-x-1">
                  <i class="fa-solid fa-shield-halved text-[9px] mr-1"></i> Verified
                </span>
              ` : ''}
            </div>

            <div class="absolute bottom-3 left-3.5 right-3.5 text-white">
              <div class="flex items-center justify-between">
                <h3 class="font-black text-base drop-shadow-sm truncate">${escapeHtml(g.full_name)}</h3>
                <span class="bg-black/60 backdrop-blur-xs px-2 py-0.5 rounded-lg text-amber-400 font-black text-xs flex items-center space-x-1 shrink-0">
                  <i class="fa-solid fa-star text-[10px]"></i>
                  <span>${escapeHtml(g.rating || '5.0')}</span>
                  <span class="text-[10px] text-white/70 font-normal">(${Number(g.review_count || 0)})</span>
                </span>
              </div>
              <p class="text-xs text-white/80 line-clamp-1 mt-0.5 font-medium">${escapeHtml(g.headline)}</p>
            </div>
          </div>

          <!-- Body with specialties & languages -->
          <div class="p-4 flex-1 flex flex-col justify-between space-y-3">
            <div class="space-y-2">
              <div class="flex items-center space-x-1.5 text-xs text-slate-500 dark:text-gray-400">
                <i class="fa-solid fa-language text-amber-500 text-xs"></i>
                <span class="font-medium truncate">${escapeHtml((g.languages || ['English']).join(' • '))}</span>
              </div>

              <div class="flex flex-wrap gap-1.5 pt-0.5">
                ${(g.specialties || []).slice(0, 3).map(s => `
                  <span class="text-[10px] font-bold px-2 py-0.5 rounded-full bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-gray-300 border border-slate-200 dark:border-slate-700/60">
                    ${escapeHtml(s)}
                  </span>
                `).join('')}
                ${(g.specialties || []).length > 3 ? `<span class="text-[10px] font-bold px-1.5 py-0.5 text-slate-400">+${g.specialties.length - 3}</span>` : ''}
              </div>
            </div>

            <!-- Footer with Rate and View Button -->
            <div class="pt-3 border-t border-slate-100 dark:border-slate-800 flex items-center justify-between">
              <div>
                <span class="text-[10px] text-slate-400 block font-semibold">Exclusivity Rate</span>
                <span class="text-sm font-black text-slate-900 dark:text-white">৳${escapeHtml(g.daily_rate)} <span class="text-[10px] font-normal text-slate-400">/ day</span></span>
              </div>
              <button data-click="showGuideModal" data-arg0="${safeGid}" class="px-3.5 py-2 bg-slate-100 dark:bg-slate-800 hover:bg-amber-500 hover:text-black text-amber-600 dark:text-amber-400 font-extrabold text-xs rounded-xl transition border border-amber-500/30 shadow-xs flex items-center space-x-1.5">
                <span>Preview Profile</span>
                <i class="fa-solid fa-arrow-right text-[10px]"></i>
              </button>
            </div>
          </div>
        </div>
      `;
    }).join('');
  } catch (err) {
    feed.innerHTML = `<div class="col-span-full text-center py-10 text-xs text-rose-500 font-semibold">Error loading certified local guides.</div>`;
  } finally {
    hideSplashScreen();
  }
}

async function loadHotels(city = '') {
  const feed = document.getElementById('resultsFeed');
  if (!feed) return;
  feed.innerHTML = `
    <div class="animate-pulse space-y-4">
      <div class="bg-white dark:bg-darkcard border border-slate-200 dark:border-darkborder rounded-2xl overflow-hidden shadow-sm">
        <div class="h-44 bg-slate-200 dark:bg-slate-800"></div>
        <div class="p-3.5 space-y-2.5">
          <div class="h-4 bg-slate-200 dark:bg-slate-800 rounded w-2/3"></div>
          <div class="h-3 bg-slate-200 dark:bg-slate-800 rounded w-1/2"></div>
          <div class="flex gap-1.5 mt-2">
            <div class="h-4 bg-slate-200 dark:bg-slate-800 rounded w-16"></div>
            <div class="h-4 bg-slate-200 dark:bg-slate-800 rounded w-16"></div>
          </div>
        </div>
      </div>
    </div>`;
  try {
    const url = city ? `${API_BASE}/hotels?city=${encodeURIComponent(city)}` : `${API_BASE}/hotels`;
    const res = await fetch(url);
    const json = await res.json();
    let hotels = json.data || [];

    // Apply filters
    if (filterMaxPrice) {
      hotels = hotels.filter(h => parseFloat(h.min_price_per_night || 0) <= filterMaxPrice);
    }
    if (filterMinRating > 0) {
      hotels = hotels.filter(h => parseFloat(h.star_rating || 0) >= filterMinRating || parseFloat(h.review_score || 0) >= filterMinRating);
    }
    if (filterAmenities && filterAmenities.length > 0) {
      hotels = hotels.filter(h => {
        const str = (h.amenities || []).join(' ').toLowerCase();
        return filterAmenities.every(a => str.includes(a.toLowerCase()));
      });
    }
    if (selectedSort === 'price_low') {
      hotels.sort((a, b) => parseFloat(a.min_price_per_night || 0) - parseFloat(b.min_price_per_night || 0));
    } else if (selectedSort === 'price_high') {
      hotels.sort((a, b) => parseFloat(b.min_price_per_night || 0) - parseFloat(a.min_price_per_night || 0));
    } else if (selectedSort === 'rating') {
      hotels.sort((a, b) => parseFloat(b.star_rating || 0) - parseFloat(a.star_rating || 0));
    }

    currentHotels = hotels;
    if (isMapView) {
      if (!leafletMap) initLeafletMap();
      renderMapMarkers(currentHotels, 'hotel');
      setTimeout(() => resetMapBounds(), 150);
    }

    if (hotels.length === 0) {
      feed.innerHTML = `<div class="text-center py-10 text-xs text-slate-500">No hotels found matching criteria.</div>`;
      return;
    }

    feed.innerHTML = hotels.map(h => {
      const safeHid = escapeHtml(h.id);
      const safeHName = escapeHtml(h.name);
      const safeHCover = safeUrl(h.cover_image_url, 'https://images.unsplash.com/photo-1566073771259-6a8506099945?auto=format&fit=crop&w=1200&q=80');
      return `
      <div id="prop-card-${safeHid}" class="property-card bg-white dark:bg-darkcard border border-slate-200 dark:border-darkborder rounded-2xl overflow-hidden shadow-sm hover:shadow-md transition flex flex-col justify-between">
        <!-- Image Area Matching Left Image -->
        <div data-click="openPropertyDetail" data-arg0="${safeHid}" data-arg1="hotel" class="relative h-44 cursor-pointer overflow-hidden group">
          <img src="${safeHCover}" class="w-full h-full object-cover group-hover:scale-105 transition duration-300" data-fallback-src="https://images.unsplash.com/photo-1566073771259-6a8506099945?auto=format&fit=crop&w=1200&q=80">
          <div class="absolute inset-0 bg-gradient-to-t from-black/60 via-transparent to-black/20 pointer-events-none"></div>
          
          <!-- Top-Left Badge: Instant Hotel Booking (Brand background, white bolt, white text) -->
          <span class="absolute top-2.5 left-2.5 bg-brand text-white border border-white/20 text-[11px] font-bold px-2.5 py-1 rounded-lg shadow-sm flex items-center space-x-1">
            <i class="fa-solid fa-bolt text-white text-xs"></i>
            <span class="text-white font-bold ml-1">Instant Hotel Booking</span>
          </span>

          <!-- Bottom-Right Badge: Price / night in dark pill -->
          <span class="absolute bottom-2.5 right-2.5 bg-black/75 backdrop-blur-xs text-white px-2.5 py-1 rounded-lg shadow text-xs font-black">
            ৳${Math.round(h.min_price_per_night || 100)} <span class="text-white/70 font-normal text-[10px]">/ night</span>
          </span>
        </div>

        <!-- Body Details Matching Left Image -->
        <div class="p-3.5 space-y-2 flex-1 flex flex-col justify-between">
          <div class="space-y-1.5">
            <div class="flex justify-between items-start gap-2 cursor-pointer" data-click="openPropertyDetail" data-arg0="${safeHid}" data-arg1="hotel">
              <h4 class="font-extrabold text-sm text-slate-900 dark:text-white truncate flex-1">${safeHName}</h4>
              <span class="text-xs font-bold text-amber-500 flex items-center shrink-0">
                <i class="fa-solid fa-star mr-1"></i> (${Number(h.review_count || 0)})
              </span>
            </div>
            <p class="text-[11px] text-slate-500 dark:text-gray-400 truncate">
              <i class="fa-solid fa-location-dot text-slate-400 mr-1.5"></i>${escapeHtml(h.address)}, ${escapeHtml(h.city)}
            </p>

            <!-- Amenity Chips (High-contrast light/dark badges) -->
            <div class="flex gap-1.5 flex-wrap pt-1">
              ${(h.amenities || []).slice(0, 3).map(a => `<span class="text-[10px] bg-slate-100 dark:bg-white/10 text-slate-800 dark:text-gray-200 border border-slate-200 dark:border-white/10 px-2 py-0.5 rounded font-medium">${escapeHtml(a)}</span>`).join('')}
            </div>
          </div>

          <!-- Action Buttons Row Matching Left Image -->
          <div class="flex items-center justify-between pt-2.5 border-t border-slate-100 dark:border-darkborder gap-2">
            <button data-click="locateOnMap" data-stop="1" data-arg0="${safeHid}" class="flex-1 py-2 px-3 border border-slate-300 dark:border-white/20 text-black dark:text-white hover:bg-slate-100 dark:hover:bg-white/10 rounded-xl text-xs font-bold transition flex items-center justify-center space-x-1.5">
              <i class="fa-solid fa-location-crosshairs text-xs"></i>
              <span>Show on Map</span>
            </button>
            <button data-click="openPropertyDetail" data-arg0="${safeHid}" data-arg1="hotel" class="flex-1 py-2 px-3 bg-brand hover:bg-[#66093F] text-white border border-white/20 font-extrabold rounded-xl text-xs transition flex items-center justify-center space-x-1 shadow-sm">
              <span>View Rooms</span>
            </button>
          </div>
        </div>
      </div>
      `;
    }).join('');
  } catch (e) {
    console.error("loadHotels caught error:", e);
    feed.innerHTML = `<div class="text-center text-xs text-red-500">Error loading hotels: ${escapeHtml(e.message)}</div>`;
  } finally {
    hideSplashScreen();
  }
}

async function loadResorts(destination = '') {
  const feed = document.getElementById('resultsFeed');
  if (!feed) return;
  feed.innerHTML = `
    <div class="animate-pulse space-y-4">
      <div class="bg-white dark:bg-darkcard border border-slate-200 dark:border-darkborder rounded-2xl overflow-hidden shadow-sm">
        <div class="h-44 bg-slate-200 dark:bg-slate-800"></div>
        <div class="p-3.5 space-y-3">
          <div class="h-4 bg-slate-200 dark:bg-slate-800 rounded w-3/4"></div>
          <div class="h-3 bg-slate-200 dark:bg-slate-800 rounded w-full"></div>
        </div>
      </div>
    </div>`;
  try {
    const url = destination ? `${API_BASE}/resorts?destination=${encodeURIComponent(destination)}` : `${API_BASE}/resorts`;
    const res = await fetch(url);
    const json = await res.json();
    let resorts = json.data || [];

    if (filterMaxPrice) {
      resorts = resorts.filter(r => parseFloat(r.starting_price_per_night || 0) <= filterMaxPrice);
    }
    if (filterMinRating > 0) {
      resorts = resorts.filter(r => parseFloat(r.review_score || 0) >= filterMinRating);
    }
    if (filterAmenities && filterAmenities.length > 0) {
      resorts = resorts.filter(r => {
        const str = (r.amenities || []).join(' ').toLowerCase();
        return filterAmenities.every(a => str.includes(a.toLowerCase()));
      });
    }
    if (selectedSort === 'price_low') {
      resorts.sort((a, b) => parseFloat(a.starting_price_per_night || 0) - parseFloat(b.starting_price_per_night || 0));
    } else if (selectedSort === 'price_high') {
      resorts.sort((a, b) => parseFloat(b.starting_price_per_night || 0) - parseFloat(a.starting_price_per_night || 0));
    } else if (selectedSort === 'rating') {
      resorts.sort((a, b) => parseFloat(b.review_score || 0) - parseFloat(a.review_score || 0));
    }

    currentResorts = resorts;
    if (isMapView) {
      if (!leafletMap) initLeafletMap();
      renderMapMarkers(currentResorts, 'resort');
      setTimeout(() => resetMapBounds(), 150);
    }

    if (resorts.length === 0) {
      feed.innerHTML = `<div class="text-center py-10 text-xs text-slate-500">No resorts found matching criteria.</div>`;
      return;
    }

    feed.innerHTML = resorts.map(r => {
      const safeRid = escapeHtml(r.id);
      const safeRName = escapeHtml(r.name);
      const safeRCover = safeUrl(r.cover_image_url, 'https://images.unsplash.com/photo-1540555700478-4be289fbecef?auto=format&fit=crop&w=1200&q=80');
      return `
      <div id="prop-card-${safeRid}" class="property-card bg-white dark:bg-darkcard border border-slate-200 dark:border-darkborder rounded-2xl overflow-hidden shadow-sm hover:shadow-md transition flex flex-col justify-between">
        <div data-click="openPropertyDetail" data-arg0="${safeRid}" data-arg1="resort" class="relative h-44 cursor-pointer overflow-hidden group">
          <img src="${safeRCover}" class="w-full h-full object-cover group-hover:scale-105 transition duration-300" data-fallback-src="https://images.unsplash.com/photo-1540555700478-4be289fbecef?auto=format&fit=crop&w=1200&q=80">
          <div class="absolute inset-0 bg-gradient-to-t from-black/70 via-black/20 to-black/30 pointer-events-none"></div>
          
          <span class="absolute top-2.5 left-2.5 bg-brand text-white border border-white/20 text-[11px] font-bold px-2.5 py-1 rounded-lg shadow-sm flex items-center space-x-1">
            <i class="fa-solid fa-umbrella-beach text-white text-xs"></i>
            <span class="text-white font-bold ml-1">Instant Resort Booking</span>
          </span>

          <span class="absolute bottom-2.5 right-2.5 bg-black/75 backdrop-blur-xs text-white px-2.5 py-1 rounded-lg shadow text-xs font-black">
            From ৳${Math.round(r.starting_price_per_night || 280)} <span class="text-white/70 font-normal text-[10px]">/ night</span>
          </span>
        </div>

        <div class="p-3.5 space-y-2 flex-1 flex flex-col justify-between">
          <div class="space-y-1.5">
            <div data-click="openPropertyDetail" data-arg0="${safeRid}" data-arg1="resort" class="cursor-pointer">
              <div class="flex justify-between items-start gap-2">
                <h4 class="font-extrabold text-sm text-slate-900 dark:text-white truncate flex-1">${safeRName}</h4>
                <span class="text-xs font-bold text-amber-500 flex items-center shrink-0">
                  <i class="fa-solid fa-star mr-1"></i> ★ (${escapeHtml(r.review_score)})
                </span>
              </div>
              <p class="text-[11px] text-slate-500 dark:text-gray-400 mt-0.5 truncate">
                <i class="fa-solid fa-location-dot text-slate-400 mr-1"></i>${escapeHtml(r.city)}, ${escapeHtml(r.country)}
              </p>
            </div>
            <!-- Amenity Chips (High-contrast light/dark badges) -->
            <div class="flex gap-1.5 flex-wrap pt-1">
              ${(r.amenities || []).slice(0, 3).map(a => `<span class="text-[10px] bg-slate-100 dark:bg-white/10 text-slate-800 dark:text-gray-200 border border-slate-200 dark:border-white/10 px-2 py-0.5 rounded font-medium">${escapeHtml(a)}</span>`).join('')}
            </div>
          </div>

          <div class="flex items-center justify-between pt-2.5 border-t border-slate-100 dark:border-darkborder gap-2">
            <button data-click="locateOnMap" data-stop="1" data-arg0="${safeRid}" class="flex-1 py-2 px-3 border border-slate-300 dark:border-white/20 text-black dark:text-white hover:bg-slate-100 dark:hover:bg-white/10 rounded-xl text-xs font-bold transition flex items-center justify-center space-x-1.5">
              <i class="fa-solid fa-location-crosshairs text-xs"></i>
              <span>Show on Map</span>
            </button>
            <button data-click="openPropertyDetail" data-arg0="${safeRid}" data-arg1="resort" class="flex-1 py-2 px-3 bg-brand hover:bg-[#66093F] text-white border border-white/20 font-extrabold rounded-xl text-xs transition flex items-center justify-center space-x-1 shadow-sm">
              <span>View Rooms</span>
            </button>
          </div>
        </div>
      </div>
      `;
    }).join('');
  } catch (e) {
    feed.innerHTML = `<div class="text-center text-xs text-red-500">Error loading resorts</div>`;
  } finally {
    hideSplashScreen();
  }
}

async function showGuideModal(guideId) {
  try {
    const res = await fetch(`${API_BASE}/guides/${encodeURIComponent(guideId)}`);
    const json = await res.json();
    const g = json.data;
    activeGuideModal = g;

    document.getElementById('guideModalPhoto').src = safeUrl(g.profile_photo_url, 'https://images.unsplash.com/photo-1534528741775-53994a69daeb?auto=format&fit=crop&w=400&q=80');
    document.getElementById('guideModalName').innerText = g.full_name;
    document.getElementById('guideModalHeadline').innerText = g.headline;
    document.getElementById('guideModalRating').innerText = `★ ${g.rating} (${g.review_count} reviews)`;
    document.getElementById('guideModalExp').innerText = `${g.years_of_experience} Years`;
    document.getElementById('guideModalRate').innerText = `৳${g.daily_rate}/day`;
    document.getElementById('guideModalLangs').innerText = (g.languages || []).join(', ');
    document.getElementById('guideModalBio').innerText = g.bio;
    document.getElementById('guideModalSpecs').innerHTML = (g.specialties || []).map(s => `<span class="bg-amber-500/20 text-amber-800 dark:text-amber-300 text-[10px] font-bold px-2 py-0.5 rounded-full">${escapeHtml(s)}</span>`).join('');

    document.getElementById('guideBundleBtnText').innerText = "Local Tour Guides Coming Soon — Join VIP Waitlist";
    document.getElementById('guideBundleBtn').className = "w-full bg-slate-100 dark:bg-slate-800 border border-amber-500/40 hover:bg-amber-500 hover:text-black text-amber-600 dark:text-amber-400 font-bold py-3 rounded-xl shadow-xs text-xs transition flex items-center justify-center space-x-2";

    document.getElementById('guideModal').classList.remove('hidden');
  } catch (e) {
    alert("Error loading guide profile");
  }
}

function toggleBundleCurrentGuide() {
  handleGuideWaitlist();
}

function handleGuideWaitlist() {
  const email = prompt("Enter your email address to receive early-access notification when Local Tour Guides launch in Production v1.1:", "traveler@example.com");
  if (email && email.trim()) {
    showToast("🎉 You're on the VIP Waitlist! We'll notify you as soon as Local Tour Guides launch.");
  }
}

function closeGuideModal() {
  document.getElementById('guideModal').classList.add('hidden');
}

async function openPropertyDetail(propId, type = 'resort') {
  try {
    const safePropId = encodeURIComponent(propId);
    const endpoint = type === 'hotel' ? `${API_BASE}/hotels/${safePropId}` : `${API_BASE}/resorts/${safePropId}`;
    const res = await fetch(endpoint);
    const json = await res.json();
    const prop = json.data;
    if (!prop) throw new Error("Property not found");

    activeProperty = prop;
    activeDetailProperty = prop;

    // Collect all images for destination photo gallery (cover image + gallery images)
    activeDetailPhotos = [prop.cover_image_url];
    if (Array.isArray(prop.gallery_images)) {
      prop.gallery_images.forEach(img => {
        if (img && !activeDetailPhotos.includes(img)) activeDetailPhotos.push(img);
      });
    }
    activeDetailPhotoIndex = 0;

    // Select first room type by default if not set
    if (prop.room_types && prop.room_types.length > 0) {
      activeRoom = prop.room_types[0];
    } else {
      activeRoom = null;
    }

    // On production launch branch, guide bundling is deferred to Phase 2
    selectedGuide = null;

    // Header info
    const isResort = (prop.property_type === 'RESORT' || type === 'resort');
    const badgeEl = document.getElementById('detailBadge');
    if (badgeEl) {
      badgeEl.innerText = isResort ? 'Resort Sanctuary' : 'Instant City Hotel';
      badgeEl.className = isResort
        ? 'text-[10px] font-extrabold px-2.5 py-0.5 rounded-md bg-brand text-white border border-white/20 uppercase tracking-wider shrink-0'
        : 'text-[10px] font-extrabold px-2.5 py-0.5 rounded-md bg-slate-900 dark:bg-slate-800 text-brand border border-brand/40 uppercase tracking-wider shrink-0';
    }
    document.getElementById('detailTitle').innerText = prop.name;
    document.getElementById('detailRatingVal').innerText = prop.star_rating || '4.8';
    document.getElementById('detailReviewsCount').innerText = `${prop.review_count || 120} verified guest reviews`;
    document.getElementById('detailAddress').querySelector('span').innerText = `${prop.address}, ${prop.city}, ${prop.country || ''}`;

    // Description & Tagline
    const taglineEl = document.getElementById('detailTagline');
    if (prop.tagline) {
      taglineEl.innerText = `"${prop.tagline}"`;
      taglineEl.classList.remove('hidden');
    } else {
      taglineEl.classList.add('hidden');
    }
    document.getElementById('detailDescription').innerText = prop.description || '';

    // Times & policy
    document.getElementById('detailCheckIn').innerText = prop.check_in_time ? prop.check_in_time.slice(0, 5) : '3:00 PM';
    document.getElementById('detailCheckOut').innerText = prop.check_out_time ? prop.check_out_time.slice(0, 5) : '11:00 AM';
    document.getElementById('detailPolicy').innerText = prop.cancellation_policy || 'Free cancellation up to 48 hours';

    // Amenities
    const amList = document.getElementById('detailAmenitiesList');
    amList.innerHTML = (prop.amenities || []).map(a => `
      <span class="text-xs bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-gray-300 px-3 py-1 rounded-xl font-semibold border border-slate-200 dark:border-slate-700 flex items-center space-x-1.5">
        <i class="fa-solid fa-check text-brand text-[10px]"></i>
        <span>${escapeHtml(a)}</span>
      </span>
    `).join('');

    // Render Hero Image & Thumbnails
    renderGalleryHero();
    renderGalleryThumbnails();

    // Render Available Rooms
    renderDetailRoomsList();

    // Guides section decoupled from property details
    const guideSec = document.getElementById('detailGuideSection');
    if (guideSec) {
      guideSec.classList.add('hidden');
      guideSec.innerHTML = '';
    }

    // Update Bottom Sticky Bar
    updateDetailStickyBar();

    // Show Modal
    document.getElementById('propertyDetailModal').classList.remove('hidden');
  } catch (e) {
    console.error("Error opening property detail:", e);
    showToast("Unable to load destination details.");
  }
}

function closePropertyDetailModal() {
  document.getElementById('propertyDetailModal').classList.add('hidden');
}

function renderGalleryHero() {
  const hero = document.getElementById('detailHeroImage');
  const counter = document.getElementById('detailPhotoCounter');
  const extraPill = document.getElementById('detailExtraImagesCount');
  if (!hero || activeDetailPhotos.length === 0) return;

  hero.src = safeUrl(activeDetailPhotos[activeDetailPhotoIndex], 'https://images.unsplash.com/photo-1566073771259-6a8506099945?auto=format&fit=crop&w=1200&q=80');
  if (counter) counter.innerText = `Photo ${activeDetailPhotoIndex + 1} of ${activeDetailPhotos.length}`;
  if (extraPill) {
    const extraCount = Math.max(0, activeDetailPhotos.length - 1);
    extraPill.innerText = `${extraCount} Extra Image${extraCount !== 1 ? 's' : ''} Provided`;
  }
}

function renderGalleryThumbnails() {
  const row = document.getElementById('detailThumbnailsRow');
  if (!row) return;

  row.innerHTML = activeDetailPhotos.map((url, idx) => {
    const isSelected = idx === activeDetailPhotoIndex;
    return `
      <div data-click="setGalleryHeroImage" data-arg0="${idx}" class="w-16 h-12 sm:w-20 sm:h-14 rounded-xl overflow-hidden shrink-0 cursor-pointer border-2 transition ${isSelected ? 'border-brand ring-2 ring-brand/40 scale-105' : 'border-transparent opacity-70 hover:opacity-100'}">
        <img src="${safeUrl(url, 'https://images.unsplash.com/photo-1566073771259-6a8506099945?auto=format&fit=crop&w=800&q=80')}" class="w-full h-full object-cover">
      </div>
    `;
  }).join('');
}

function setGalleryHeroImage(idx) {
  if (idx < 0 || idx >= activeDetailPhotos.length) return;
  activeDetailPhotoIndex = idx;
  renderGalleryHero();
  renderGalleryThumbnails();
}

function prevGalleryImage() {
  if (activeDetailPhotos.length <= 1) return;
  activeDetailPhotoIndex = (activeDetailPhotoIndex - 1 + activeDetailPhotos.length) % activeDetailPhotos.length;
  renderGalleryHero();
  renderGalleryThumbnails();
}

function nextGalleryImage() {
  if (activeDetailPhotos.length <= 1) return;
  activeDetailPhotoIndex = (activeDetailPhotoIndex + 1) % activeDetailPhotos.length;
  renderGalleryHero();
  renderGalleryThumbnails();
}

function renderDetailRoomsList() {
  const list = document.getElementById('detailRoomsList');
  const badge = document.getElementById('detailRoomsCountBadge');
  if (!list || !activeDetailProperty) return;

  const rooms = activeDetailProperty.room_types || [];
  if (badge) badge.innerText = `${rooms.length} Room Option${rooms.length !== 1 ? 's' : ''}`;

  if (rooms.length === 0) {
    list.innerHTML = `<div class="p-6 text-center text-xs text-slate-500">No active room types found for this destination.</div>`;
    return;
  }

  const { nights } = formatItineraryLabel(itineraryCheckIn, itineraryCheckOut);

  list.innerHTML = rooms.map(r => {
    const isSelected = activeRoom && activeRoom.id === r.id;
    const roomPhotos = (r.images && r.images.length > 0) ? r.images : [activeDetailProperty.cover_image_url];
    const primaryRoomPhoto = safeUrl(roomPhotos[0], 'https://images.unsplash.com/photo-1566073771259-6a8506099945?auto=format&fit=crop&w=800&q=80');
    const nightlyRate = parseFloat(r.current_price_per_night || r.base_price_per_night || 0);
    const estTotal = (nightlyRate * nights).toFixed(2);
    const safeRoomId = escapeHtml(r.id);
    const safeRoomName = escapeHtml(r.name);

    return `
      <div id="room-card-${safeRoomId}" data-click="selectRoomFromList" data-arg0="${safeRoomId}" class="bg-slate-50/70 dark:bg-slate-800/60 border-2 ${isSelected ? 'border-brand ring-2 ring-brand/20 bg-white dark:bg-slate-800' : 'border-slate-200 dark:border-slate-800 hover:border-slate-300 dark:hover:border-slate-700'} rounded-2xl p-3.5 sm:p-4 transition flex flex-col sm:flex-row gap-4 cursor-pointer">
        <!-- Room Image & Photo Gallery Trigger -->
        <div class="sm:w-52 h-36 rounded-xl overflow-hidden relative group shrink-0 bg-slate-900" data-click="openRoomGallery" data-stop="1" data-arg0="${safeRoomId}">
          <img src="${primaryRoomPhoto}" alt="${safeRoomName}" class="w-full h-full object-cover group-hover:scale-105 transition duration-300">
          <div class="absolute inset-0 bg-gradient-to-t from-black/70 via-transparent to-black/20 pointer-events-none"></div>
          
          <!-- Photo badge -->
          <span class="absolute bottom-2 right-2 bg-black/75 backdrop-blur-xs text-white text-[10px] font-bold px-2 py-0.5 rounded-md flex items-center space-x-1 shadow">
            <i class="fa-solid fa-camera"></i>
            <span>${roomPhotos.length} Photo${roomPhotos.length !== 1 ? 's' : ''}</span>
          </span>

          <span class="absolute top-2 left-2 bg-black/60 text-brand text-[9px] font-extrabold px-1.5 py-0.5 rounded backdrop-blur-xs flex items-center space-x-1">
            <i class="fa-solid fa-expand"></i>
            <span>View Photos</span>
          </span>
        </div>

        <!-- Room Info & Specifications -->
        <div class="flex-1 flex flex-col justify-between space-y-2">
          <div>
            <div class="flex items-start justify-between gap-2">
              <div>
                <h5 class="font-extrabold text-sm text-slate-900 dark:text-white">${safeRoomName}</h5>
                <div class="flex items-center space-x-2.5 text-xs text-slate-500 dark:text-gray-400 mt-0.5">
                  <span><i class="fa-solid fa-bed text-slate-400 mr-1"></i>${escapeHtml(r.bed_configuration)}</span>
                  <span>•</span>
                  <span><i class="fa-solid fa-user-group text-slate-400 mr-1"></i>Max ${Number(r.max_occupancy || 1)} Guests</span>
                  ${r.available_rooms !== null && r.available_rooms !== undefined ? `
                    <span>•</span>
                    <span class="text-emerald-600 dark:text-emerald-400 font-bold">${Number(r.available_rooms)} Available</span>
                  ` : ''}
                </div>
              </div>
              <div class="text-right shrink-0">
                <span class="text-sm font-extrabold text-brand leading-none">৳${nightlyRate.toFixed(0)} / nt</span>
                <span class="text-[10px] text-slate-400 block mt-0.5">Est. ৳${estTotal} (${nights} nts)</span>
              </div>
            </div>

            <p class="text-xs text-slate-600 dark:text-gray-300 mt-2 leading-relaxed line-clamp-2">${escapeHtml(r.description || '')}</p>
          </div>

          <!-- Amenities & Selection Button -->
          <div class="pt-2 flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-t border-slate-100 dark:border-slate-700/60">
            <div class="flex gap-1.5 flex-wrap">
              ${(r.amenities || []).slice(0, 4).map(a => `
                <span class="text-[10px] bg-white dark:bg-slate-700 text-slate-600 dark:text-gray-300 px-2 py-0.5 rounded font-medium border border-slate-200/60 dark:border-slate-600">${escapeHtml(a)}</span>
              `).join('')}
            </div>

            <div class="flex items-center space-x-2 shrink-0">
              <button data-click="selectRoomFromList" data-stop="1" data-arg0="${escapeHtml(r.id)}" class="px-3.5 py-1.5 rounded-xl text-xs font-bold transition flex items-center space-x-1.5 ${isSelected ? 'bg-brand text-white border border-white/20 font-extrabold' : 'bg-white dark:bg-slate-700 text-slate-700 dark:text-gray-200 border border-slate-200 dark:border-slate-600 hover:border-brand'}">
                <i class="fa-solid ${isSelected ? 'fa-circle-check text-white' : 'fa-circle text-slate-300'} text-xs"></i>
                <span>${isSelected ? 'Selected' : 'Select Room'}</span>
              </button>
            </div>
          </div>
        </div>
      </div>
    `;
  }).join('');
}

function selectRoomFromList(roomId) {
  if (!activeDetailProperty || !activeDetailProperty.room_types) return;
  const found = activeDetailProperty.room_types.find(r => r.id === roomId);
  if (found) {
    activeRoom = found;
    renderDetailRoomsList();
    updateDetailStickyBar();
  }
}

function updateDetailStickyBar() {
  if (!activeRoom || !activeDetailProperty) return;
  const { nights, label } = formatItineraryLabel(itineraryCheckIn, itineraryCheckOut);
  const nightlyRate = parseFloat(activeRoom.current_price_per_night || activeRoom.base_price_per_night || 0);
  let total = nightlyRate * nights;

  if (selectedGuide) {
    total += parseFloat(selectedGuide.daily_rate || 0) * nights;
  }

  document.getElementById('detailSelectedRoomName').innerText = activeRoom.name;
  document.getElementById('detailSelectedRoomRate').innerText = `৳${nightlyRate.toFixed(0)} / nt`;
  document.getElementById('detailSelectedStaySummary').innerText = `${label}${selectedGuide ? ` • + Guide (${selectedGuide.full_name})` : ''}`;
  document.getElementById('detailTotalEstimate').innerText = `৳${total.toFixed(2)}`;
}

function proceedToCheckoutFromDetail() {
  if (!activeRoom) {
    showToast("Please select a room type first.");
    return;
  }
  closePropertyDetailModal();
  openCheckout();
}

function locateFromDetail() {
  if (!activeDetailProperty) return;
  const id = activeDetailProperty.id;
  closePropertyDetailModal();
  locateOnMap(id);
}

function toggleGuideFromDetail(guideId) {
  handleGuideWaitlist();
}

// --- FULLSCREEN LIGHTBOX VIEWER ---
function openLightbox(photos, startIndex = 0, caption = '') {
  if (!photos || photos.length === 0) return;
  lightboxPhotos = photos;
  lightboxIndex = Math.max(0, Math.min(startIndex, photos.length - 1));

  document.getElementById('lightboxCaption').innerText = caption;
  updateLightboxView();
  document.getElementById('lightboxModal').classList.remove('hidden');

  window.addEventListener('keydown', handleLightboxKeydown);
}

function openLightboxFromDetail() {
  if (!activeDetailPhotos || activeDetailPhotos.length === 0) return;
  openLightbox(activeDetailPhotos, activeDetailPhotoIndex, `${activeDetailProperty.name} - Photo Gallery`);
}

function openRoomGallery(roomId) {
  if (!activeDetailProperty || !activeDetailProperty.room_types) return;
  const room = activeDetailProperty.room_types.find(r => r.id === roomId);
  if (!room) return;

  const photos = (room.images && room.images.length > 0) ? room.images : [activeDetailProperty.cover_image_url];
  openLightbox(photos, 0, `${activeDetailProperty.name} • ${room.name}`);
}

function closeLightbox() {
  document.getElementById('lightboxModal').classList.add('hidden');
  window.removeEventListener('keydown', handleLightboxKeydown);
}

function updateLightboxView() {
  const img = document.getElementById('lightboxImage');
  const counter = document.getElementById('lightboxCounter');
  const thumbs = document.getElementById('lightboxThumbnails');

  if (img) img.src = safeUrl(lightboxPhotos[lightboxIndex], 'https://images.unsplash.com/photo-1566073771259-6a8506099945?auto=format&fit=crop&w=1200&q=80');
  if (counter) counter.innerText = `${lightboxIndex + 1} / ${lightboxPhotos.length}`;

  if (thumbs) {
    thumbs.innerHTML = lightboxPhotos.map((url, idx) => `
      <div data-click="setLightboxIndex" data-arg0="${idx}" class="w-12 h-10 rounded-lg overflow-hidden shrink-0 cursor-pointer border-2 transition ${idx === lightboxIndex ? 'border-brand scale-105' : 'border-transparent opacity-60 hover:opacity-100'}">
        <img src="${safeUrl(url, 'https://images.unsplash.com/photo-1566073771259-6a8506099945?auto=format&fit=crop&w=400&q=80')}" class="w-full h-full object-cover">
      </div>
    `).join('');
  }
}

function setLightboxIndex(idx) {
  if (idx < 0 || idx >= lightboxPhotos.length) return;
  lightboxIndex = idx;
  updateLightboxView();
}

function prevLightboxImage() {
  if (lightboxPhotos.length <= 1) return;
  lightboxIndex = (lightboxIndex - 1 + lightboxPhotos.length) % lightboxPhotos.length;
  updateLightboxView();
}

function nextLightboxImage() {
  if (lightboxPhotos.length <= 1) return;
  lightboxIndex = (lightboxIndex + 1) % lightboxPhotos.length;
  updateLightboxView();
}

function handleLightboxKeydown(e) {
  if (e.key === 'ArrowLeft') prevLightboxImage();
  else if (e.key === 'ArrowRight') nextLightboxImage();
  else if (e.key === 'Escape') closeLightbox();
}

async function openResortDetail(resortId) {
  await openPropertyDetail(resortId, 'resort');
}

async function openHotelDetail(hotelId) {
  await openPropertyDetail(hotelId, 'hotel');
}

let pendingBookingForConfirm = null;

async function openCheckout() {
  pendingBookingForConfirm = null;
  activeCheckoutIdempotencyKey = (window.crypto && crypto.randomUUID)
    ? `web_${crypto.randomUUID()}`
    : `web_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
  const checkInStr = itineraryCheckIn.toISOString().split('T')[0];
  const checkOutStr = itineraryCheckOut.toISOString().split('T')[0];

  // Get Quote
  const quoteBody = {
    property_id: activeProperty.id,
    check_in_date: checkInStr,
    check_out_date: checkOutStr,
    room_items: [{ room_type_id: activeRoom.id, rooms_count: 1 }],
    guide_bundle: selectedGuide ? {
      guide_id: selectedGuide.id,
      service_date: checkInStr,
      duration_days: 1
    } : null
  };

  try {
    const quoteRes = await fetch(`${API_BASE}/bookings/quote`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(quoteBody)
    });
    const quoteJson = await quoteRes.json();
    const q = quoteJson.data;

    document.getElementById('checkoutSummary').innerHTML = `
      <div class="bg-slate-50 dark:bg-darkcard p-3.5 rounded-xl border border-slate-200 dark:border-darkborder flex items-center space-x-3">
        <img src="${safeUrl(activeProperty.cover_image_url, 'https://images.unsplash.com/photo-1566073771259-6a8506099945?auto=format&fit=crop&w=400&q=80')}" class="w-14 h-14 rounded-lg object-cover">
        <div>
          <span class="text-[9px] font-extrabold px-1.5 py-0.5 rounded ${activeProperty.property_type === 'RESORT' ? 'bg-brand/20 text-brand' : 'bg-brand/10 text-brand'}">${escapeHtml(activeProperty.property_type)}</span>
          <h4 class="font-bold text-xs text-slate-900 dark:text-white mt-1">${escapeHtml(activeProperty.name)}</h4>
          <p class="text-[10px] text-slate-500 dark:text-gray-400">${escapeHtml(activeRoom.name)} • ${Number(q.total_nights)} Nights (${escapeHtml(checkInStr)} to ${escapeHtml(checkOutStr)}) • ${(itineraryAdults || 2) + (itineraryChildren || 0)} Guests</p>
        </div>
      </div>

      ${selectedGuide ? `
        <div class="bg-amber-50 border border-amber-200 p-3 rounded-xl flex items-center space-x-3">
          <img src="${safeUrl(selectedGuide.profile_photo_url, 'https://images.unsplash.com/photo-1534528741775-53994a69daeb?auto=format&fit=crop&w=200&q=80')}" class="w-10 h-10 rounded-full object-cover">
          <div class="flex-1">
            <div class="flex items-center space-x-1"><strong class="text-xs text-slate-900 dark:text-white">${escapeHtml(selectedGuide.full_name)}</strong><span class="text-[9px] text-brand font-bold bg-brand/20 px-1 rounded">BUNDLED</span></div>
            <p class="text-[10px] text-slate-500 dark:text-gray-400">Curated Local Expedition (৳${escapeHtml(selectedGuide.daily_rate)})</p>
          </div>
        </div>
      ` : ''}

      <div class="bg-slate-50 dark:bg-darkcard p-3 rounded-xl border border-slate-200 dark:border-darkborder space-y-1.5 text-xs">
        <div class="flex justify-between text-slate-600 dark:text-gray-400"><span>Room (${Number(q.total_nights)} nts)</span><span>৳${escapeHtml(q.room_subtotal)}</span></div>
        ${selectedGuide ? `<div class="flex justify-between text-brand font-bold"><span>Bundled Guide Fee</span><span>+৳${escapeHtml(q.guide_subtotal)}</span></div>` : ''}
        <div class="flex justify-between text-slate-600 dark:text-gray-400"><span>Platform Service Fee (${escapeHtml(q.platform_fee_percentage || 5)}%)</span><span>৳${escapeHtml(q.platform_fee)}</span></div>
        <div class="flex justify-between text-slate-600 dark:text-gray-400"><span>Lodging Tax (${escapeHtml(q.tax_rate_percentage || 8.5)}%)</span><span>৳${escapeHtml(q.tax_amount)}</span></div>
        <div class="border-t border-slate-200 dark:border-darkborder pt-1.5 flex justify-between font-black text-sm text-slate-900 dark:text-white"><span>Total</span><span>৳${escapeHtml(q.total_amount)} ${escapeHtml(q.currency || 'BDT')}</span></div>
        ${q.is_available === false ? `<div class="text-rose-500 font-bold text-[11px] pt-1">${escapeHtml(q.unavailability_reason || 'Selected dates are unavailable.')}</div>` : ''}
      </div>
    `;

    const payBtn = document.getElementById('payBtn');
    if (payBtn) {
      payBtn.disabled = (q.is_available === false);
    }
    document.getElementById('payBtnText').innerText = q.is_available === false ? 'Unavailable for Selected Dates' : `Confirm & Pay ৳${q.total_amount}`;
    document.getElementById('checkoutModal').classList.remove('hidden');
  } catch (e) {
    alert("Quote calculation failed");
  }
}

async function submitBooking() {
  if (!window.currentUser) {
    showToast("Please sign in to complete your reservation.");
    openAuthModal();
    return;
  }
  const checkInStr = itineraryCheckIn.toISOString().split('T')[0];
  const checkOutStr = itineraryCheckOut.toISOString().split('T')[0];
  const totalGuests = (itineraryAdults || 2) + (itineraryChildren || 0);

  const reqBody = {
    property_id: activeProperty.id,
    check_in_date: checkInStr,
    check_out_date: checkOutStr,
    guest_count: totalGuests,
    room_items: [{ room_type_id: activeRoom.id, rooms_count: 1 }],
    idempotency_key: activeCheckoutIdempotencyKey || undefined,
    guide_bundle: selectedGuide ? {
      guide_id: selectedGuide.id,
      service_date: checkInStr,
      duration_days: 1
    } : null
  };

  const payBtn = document.getElementById('payBtn');
  const originalPayHtml = payBtn.innerHTML;

  if (pendingBookingForConfirm) {
    await confirmPendingPayment(pendingBookingForConfirm, payBtn, originalPayHtml);
    return;
  }

  payBtn.disabled = true;
  payBtn.innerHTML = `<i class="fa-solid fa-circle-notch fa-spin text-sm"></i><span>Processing Guaranteed Allocation Lock...</span>`;

  let enteredPendingConfirmation = false;
  try {
    const res = await fetch(`${API_BASE}/bookings`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(reqBody)
    });
    const json = await res.json();
    if (res.status === 201) {
      const booking = json.data;
      if (booking && booking.payment_redirect_url) {
        const safeRedirect = safePaymentRedirectUrl(booking.payment_redirect_url);
        if (!safeRedirect) {
          alert("Blocked untrusted payment redirect URL.");
          return;
        }
        closeCheckoutModal();
        window.location.href = safeRedirect;
        return;
      }
      if (booking && booking.status === 'PENDING' && booking.payment_client_secret) {
        pendingBookingForConfirm = booking;
        enteredPendingConfirmation = true;
        renderPendingPaymentNotice(booking);
        showToast(`Hold reserved (${booking.reservation_code}). Confirm payment to finalize.`);
        return;
      }
      showConfirmedBookingSuccess(booking);
    } else {
      alert(`Booking Error: ${json.detail}`);
    }
  } catch (e) {
    alert("Booking execution failed");
  } finally {
    if (payBtn) {
      payBtn.disabled = false;
      payBtn.innerHTML = originalPayHtml;
      if (enteredPendingConfirmation) {
        const btnTextEl = document.getElementById('payBtnText');
        if (btnTextEl) btnTextEl.innerText = 'Confirm Payment Authorization';
      }
    }
  }
}

function renderPendingPaymentNotice(booking) {
  const summaryEl = document.getElementById('checkoutSummary');
  if (!summaryEl) return;
  summaryEl.innerHTML = `
    <div class="bg-amber-50 dark:bg-amber-950/30 border border-amber-300 dark:border-amber-800 rounded-xl p-4 space-y-2 text-xs">
      <div class="flex items-center justify-between">
        <span class="text-[10px] font-extrabold uppercase tracking-wider text-amber-700 dark:text-amber-300">Pending Payment Authorization</span>
        <span class="font-mono font-bold text-slate-900 dark:text-white">${escapeHtml(booking.reservation_code)}</span>
      </div>
      <p class="text-slate-700 dark:text-gray-300 font-semibold">${escapeHtml(booking.property_name)}</p>
      <p class="text-[11px] text-slate-600 dark:text-gray-400">Your room allocation hold is active. Authorize payment of <strong>৳${escapeHtml(booking.total_amount)} ${escapeHtml(booking.currency || 'BDT')}</strong> to confirm your booking.</p>
    </div>
  `;
}

async function confirmPendingPayment(booking, payBtn, originalPayHtml) {
  payBtn.disabled = true;
  payBtn.innerHTML = `<i class="fa-solid fa-circle-notch fa-spin text-sm"></i><span>Confirming Payment...</span>`;
  try {
    const res = await fetch(`${API_BASE}/bookings/${encodeURIComponent(booking.id)}/confirm-payment`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        transaction_id: booking.payment_transaction_id || null
      })
    });
    const json = await res.json();
    if (res.ok && json.data) {
      pendingBookingForConfirm = null;
      showConfirmedBookingSuccess(json.data);
    } else {
      alert(`Payment Confirmation Error: ${json.detail || 'Could not confirm payment'}`);
    }
  } catch (e) {
    alert("Payment confirmation request failed");
  } finally {
    if (payBtn) {
      payBtn.disabled = false;
      payBtn.innerHTML = originalPayHtml;
    }
  }
}

function showConfirmedBookingSuccess(booking) {
  document.getElementById('successResCode').innerText = booking.reservation_code;
  document.getElementById('successPropName').innerText = booking.property_name;
  if (booking.guide_item) {
    document.getElementById('successGuideRow').classList.remove('hidden');
    document.getElementById('successGuideName').innerText = booking.guide_item.guide_name;
  } else {
    document.getElementById('successGuideRow').classList.add('hidden');
  }
  closeCheckoutModal();
  document.getElementById('successModal').classList.remove('hidden');
}

function closeCheckoutModal() {
  pendingBookingForConfirm = null;
  document.getElementById('checkoutModal').classList.add('hidden');
}

function dismissSuccess() {
  document.getElementById('successModal').classList.add('hidden');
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

function navTo(tab) {
  const exploreBtn = document.getElementById('nav-explore');
  const tripsBtn = document.getElementById('nav-trips');
  const profileBtn = document.getElementById('nav-profile');
  const desktopTripsBtn = document.getElementById('desktopTripsBtn');
  const explorerSection = document.getElementById('explorerSection');
  const myTripsSection = document.getElementById('myTripsSection');

  const activeNav = "flex flex-col items-center justify-center space-y-1 text-black dark:text-white font-extrabold transition flex-1";
  const inactiveNav = "flex flex-col items-center justify-center space-y-1 text-slate-400 hover:text-black dark:hover:text-white font-medium transition flex-1";

  if (tab === 'explore') {
    if (exploreBtn) exploreBtn.className = activeNav;
    if (tripsBtn) tripsBtn.className = inactiveNav;
    if (profileBtn) profileBtn.className = inactiveNav;
    if (desktopTripsBtn) {
      desktopTripsBtn.classList.remove('border-slate-800', 'dark:border-white', 'text-black', 'dark:text-white', 'bg-slate-200', 'dark:bg-white/20');
    }
    if (explorerSection) explorerSection.classList.remove('hidden');
    if (myTripsSection) myTripsSection.classList.add('hidden');
  } else if (tab === 'trips') {
    if (exploreBtn) exploreBtn.className = inactiveNav;
    if (tripsBtn) tripsBtn.className = activeNav;
    if (profileBtn) profileBtn.className = inactiveNav;
    if (desktopTripsBtn) {
      desktopTripsBtn.classList.add('border-slate-800', 'dark:border-white', 'text-black', 'dark:text-white', 'bg-slate-200', 'dark:bg-white/20');
    }
    if (explorerSection) explorerSection.classList.add('hidden');
    if (myTripsSection) myTripsSection.classList.remove('hidden');
    loadMyReservations();
  } else if (tab === 'profile') {
    openAuthModal();
  }
}

async function toggleMyTrips() {
  navTo('trips');
}

function restoreExploreFeed() {
  navTo('explore');
}

async function loadMyReservations() {
  const container = document.getElementById('tripsListContainer');
  if (!container) return;
  if (!window.currentUser) {
    container.innerHTML = `
      <div class="flex flex-col items-center justify-center text-center space-y-3 pt-8 animate-slide-up">
        <div class="w-14 h-14 bg-slate-100 dark:bg-darkcard rounded-full flex items-center justify-center text-brand text-xl shadow-inner">
          <i class="fa-solid fa-lock"></i>
        </div>
        <div>
          <h4 class="font-extrabold text-sm text-slate-900 dark:text-white">Sign in required</h4>
          <p class="text-[11px] text-slate-500 dark:text-gray-400 mt-1 max-w-[220px] mx-auto">Sign in with your account to view reservations and manage bookings.</p>
        </div>
        <button data-click="openAuthModal" class="bg-brand text-white border border-white/20 font-bold text-xs py-2 px-5 rounded-xl shadow hover:bg-[#66093F] transition">Sign In</button>
      </div>
    `;
    return;
  }
  container.innerHTML = `<div class="flex justify-center py-12"><i class="fa-solid fa-circle-notch fa-spin text-brand text-2xl"></i></div>`;

  try {
    const res = await fetch(`${API_BASE}/bookings/my-reservations`, {
      credentials: 'same-origin'
    });
    if (res.status === 401 || res.status === 403) {
      await handleLogout(true);
      return loadMyReservations();
    }
    const json = await res.json();
    const trips = json.data || [];

    if (trips.length === 0) {
      container.innerHTML = `
        <div class="flex flex-col items-center justify-center text-center space-y-3 pt-8 animate-slide-up">
          <div class="w-14 h-14 bg-slate-100 dark:bg-darkcard rounded-full flex items-center justify-center text-slate-400 text-xl shadow-inner">
            <i class="fa-solid fa-suitcase-rolling"></i>
          </div>
          <div>
            <h4 class="font-extrabold text-sm text-slate-900 dark:text-white">No active trips</h4>
            <p class="text-[11px] text-slate-500 dark:text-gray-400 mt-1 max-w-[200px] mx-auto">Book your first sanctuary resort or city hotel stay.</p>
          </div>
          <button data-click="restoreExploreFeed" class="bg-brand text-white border border-white/20 font-bold text-xs py-2 px-5 rounded-xl shadow hover:bg-[#66093F] hover:scale-105 transition">Explore Now</button>
        </div>
      `;
      return;
    }

    const reviewedMap = JSON.parse(localStorage.getItem('plane_reviewed_trips') || '{}');
    currentTripsById = {};
    trips.forEach(t => { currentTripsById[t.id] = t; });

    container.innerHTML = trips.map(t => {
      const isConfirmed = t.status === 'CONFIRMED';
      const isResort = (t.booking_type || '').includes('RESORT');
      const hasReviewed = !!reviewedMap[t.id];
      const reviewRating = Number(reviewedMap[t.id] || 0);
      const safeTid = escapeHtml(t.id);
      return `
        <div class="bg-white dark:bg-darkcard border border-slate-200 dark:border-darkborder rounded-2xl p-3.5 space-y-2.5 shadow-sm text-xs">
          <div class="flex items-center justify-between">
            <span class="text-[9px] font-black uppercase tracking-wider px-2 py-0.5 rounded ${isResort ? 'bg-teal-500/10 text-teal-600 dark:text-teal-400' : 'bg-blue-500/10 text-blue-600 dark:text-blue-400'}">${isResort ? 'Resort Stay' : 'City Hotel'}</span>
            <span class="text-[9px] font-black uppercase px-2 py-0.5 rounded ${isConfirmed ? 'bg-emerald-500/15 text-emerald-600 dark:text-emerald-400' : 'bg-rose-500/15 text-rose-600 dark:text-rose-400'}">${escapeHtml(t.status)}</span>
          </div>
          <div>
            <h4 class="font-black text-sm text-slate-900 dark:text-white">${escapeHtml(t.property_name)}</h4>
            <p class="text-[11px] text-slate-500 dark:text-gray-400 mt-0.5">
              <i class="fa-regular fa-calendar text-brand mr-1"></i>${escapeHtml(t.check_in_date)} → ${escapeHtml(t.check_out_date)} (${Number(t.total_nights)} nights) • ${Number(t.guest_count || 2)} Guests
            </p>
          </div>

          ${t.guide_item ? `
            <div class="bg-amber-500/10 border border-amber-500/20 rounded-xl p-2 flex items-center space-x-2">
              <img src="${safeUrl(t.guide_item.guide_photo_url, 'https://images.unsplash.com/photo-1534528741775-53994a69daeb?auto=format&fit=crop&w=300')}" class="w-8 h-8 rounded-full object-cover">
              <div class="flex-1 min-w-0">
                <p class="text-[10px] font-black text-slate-900 dark:text-white truncate">Bundled Guide: ${escapeHtml(t.guide_item.guide_name)}</p>
                <p class="text-[9px] text-amber-600 dark:text-amber-400 font-semibold">Exclusivity Confirmed for ${escapeHtml(t.guide_item.service_date)}</p>
              </div>
            </div>
          ` : ''}

          <div class="flex items-center justify-between pt-1 border-t border-slate-200 dark:border-darkborder text-[11px]">
            <div class="space-y-0.5">
              <span class="text-[9px] text-slate-400 font-semibold">Booking Reference</span>
              <p class="font-mono font-bold text-slate-800 dark:text-gray-200">${escapeHtml(t.reservation_code)}</p>
            </div>
            <div class="text-right">
              <span class="text-[9px] text-slate-400 font-semibold">Total Paid</span>
              <p class="font-black text-slate-900 dark:text-white">৳${escapeHtml(t.total_amount)} ${escapeHtml(t.currency || 'BDT')}</p>
            </div>
          </div>

          ${isConfirmed ? `
            <div class="pt-1.5 flex items-center space-x-2">
              <button data-click="openVoucherModal" data-arg0="${safeTid}" class="py-1.5 px-2.5 border border-slate-300 dark:border-slate-700 text-slate-700 dark:text-slate-300 hover:border-brand rounded-xl text-[10px] font-bold transition flex items-center space-x-1 shrink-0" title="Printable Travel Voucher">
                <i class="fa-solid fa-receipt text-[9px] text-brand"></i>
                <span>Voucher</span>
              </button>
              ${hasReviewed ? `
                <div class="flex-1 py-1.5 bg-amber-500/10 border border-amber-500/20 text-amber-600 dark:text-amber-400 rounded-xl text-[10px] font-bold text-center flex items-center justify-center space-x-1">
                  <i class="fa-solid fa-star text-[10px]"></i>
                  <span>Reviewed (${reviewRating}★)</span>
                </div>
              ` : `
                <button data-click="openReviewModal" data-arg0="${safeTid}" class="flex-1 py-1.5 bg-brand/15 hover:bg-brand/25 border border-brand/30 text-emerald-900 dark:text-brand rounded-xl text-[10px] font-extrabold transition flex items-center justify-center space-x-1">
                  <i class="fa-solid fa-star text-amber-500 text-[10px]"></i>
                  <span>Write Review</span>
                </button>
              `}
              <button data-click="cancelBooking" data-arg0="${safeTid}" class="py-1.5 px-3 border border-rose-300 dark:border-rose-900/40 text-rose-600 dark:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/20 rounded-xl text-[10px] font-bold transition flex items-center space-x-1 shrink-0">
                <i class="fa-solid fa-ban text-[9px]"></i>
                <span>Cancel</span>
              </button>
            </div>
          ` : ''}
        </div>
      `;
    }).join('');
  } catch (err) {
    document.getElementById('tripsListContainer').innerHTML = `
      <div class="text-center text-rose-500 py-6 text-xs font-semibold">Failed to load reservations. Please retry.</div>
    `;
  }
}

async function cancelBooking(bookingId) {
  if (!confirm("Are you sure you want to cancel this reservation? Room allocation and guide availability will be released immediately.")) {
    return;
  }
  try {
    const res = await fetch(`${API_BASE}/bookings/${encodeURIComponent(bookingId)}/cancel`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      }
    });
    if (res.ok) {
      alert("Reservation successfully cancelled. Room inventory restored and refund initiated.");
      loadMyReservations();
    } else {
      const err = await res.json();
      alert(`Cancellation error: ${err.detail || 'Could not cancel'}`);
    }
  } catch (e) {
    alert("Failed to reach cancellation endpoint.");
  }
}

function restoreExploreFeed() {
  navTo('explore');
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initConsumerApp);
} else {
  initConsumerApp();
}

window.PlanePortal && window.PlanePortal.init('consumer', {
  anonymizeMyAccount,
  cancelBooking,
  changeGuestCount,
  clearSearchInput,
  closeAuthModal,
  closeCheckoutModal,
  closeFiltersModal,
  closeGuideModal,
  closeItineraryModal,
  closeLightbox,
  closePropertyDetailModal,
  closeReviewModal,
  closeVoucherModal,
  dismissSuccess,
  exportMyUserData,
  handleDestinationSearch,
  handleEmailLogin,
  handleFiltersSubmit,
  handleGuideWaitlist,
  handleItinerarySubmit,
  handleLogout,
  handleRegister,
  handleSocialLogin,
  locateFromDetail,
  locateOnMap,
  navTo,
  nextGalleryImage,
  nextLightboxImage,
  openAuthModal,
  openFiltersModal,
  openItineraryModal,
  openLightboxFromDetail,
  openPropertyDetail,
  openReviewModal,
  openRoomGallery,
  openVoucherModal,
  prevGalleryImage,
  prevLightboxImage,
  proceedToCheckoutFromDetail,
  requestOtpCode,
  resetFilters,
  resetMapBounds,
  resetOtpStep,
  restoreExploreFeed,
  selectMinRating,
  selectPaymentMethod,
  selectRoomFromList,
  setGalleryHeroImage,
  setLightboxIndex,
  setReviewRating,
  showGuideModal,
  startPasswordRecovery,
  submitBooking,
  submitOtpVerification,
  submitReview,
  switchAuthMode,
  switchJourney,
  toggleMapView,
  toggleMyTrips,
  toggleSearchAsMapMoves,
  toggleTheme,
  updateItineraryNightsCount,
  printPage: () => window.print()
});
