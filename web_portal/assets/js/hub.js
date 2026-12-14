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

// Hero Search & Journey Navigation
let activeHeroJourney = 'hotel';

function setHeroJourney(journey) {
  activeHeroJourney = journey;
  const hotelBtn = document.getElementById('heroTabHotel');
  const resortBtn = document.getElementById('heroTabResort');
  const label = document.getElementById('heroSearchBtnLabel');
  const input = document.getElementById('heroDestinationInput');

  if (journey === 'hotel') {
    hotelBtn.className = "flex-1 sm:flex-none px-5 py-2.5 rounded-xl text-xs font-black transition flex items-center justify-center space-x-2 bg-brand text-white border border-white/20 shadow-sm";
    resortBtn.className = "flex-1 sm:flex-none px-5 py-2.5 rounded-xl text-xs font-bold transition flex items-center justify-center space-x-2 text-slate-600 dark:text-slate-300 hover:text-black dark:hover:text-white";
    if (label) label.innerText = "Search Hotels";
    if (input) input.placeholder = "Where to? (e.g. Dhaka, Gulshan, Banani)";
  } else {
    resortBtn.className = "flex-1 sm:flex-none px-5 py-2.5 rounded-xl text-xs font-black transition flex items-center justify-center space-x-2 bg-brand text-white border border-white/20 shadow-sm";
    hotelBtn.className = "flex-1 sm:flex-none px-5 py-2.5 rounded-xl text-xs font-bold transition flex items-center justify-center space-x-2 text-slate-600 dark:text-slate-300 hover:text-black dark:hover:text-white";
    if (label) label.innerText = "Search Resorts & Guides";
    if (input) input.placeholder = "Where to? (e.g. Gazipur, Padma, Sreepur)";
  }
}

function quickFillHero(dest) {
  const input = document.getElementById('heroDestinationInput');
  if (input) input.value = dest;
}

function handleHeroSearch(e) {
  e.preventDefault();
  const input = document.getElementById('heroDestinationInput');
  const query = input ? input.value.trim() : '';
  const params = new URLSearchParams();
  params.set('journey', activeHeroJourney);
  if (query) {
    params.set('destination', query);
  }
  window.location.href = `/consumer?${params.toString()}`;
}

// Sync icon with current theme on load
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

window.PlanePortal && window.PlanePortal.init('hub', { handleHeroSearch, quickFillHero, setHeroJourney, toggleTheme });
