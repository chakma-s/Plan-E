(function () {
  // Apply persisted UI theme before first paint (theme preference only — no tokens/PII).
  try {
    const savedTheme = localStorage.getItem('plane_theme');
    if (savedTheme === 'dark') {
      document.documentElement.classList.add('dark');
    } else {
      document.documentElement.classList.remove('dark');
    }
    // Purge any legacy client-side JWT/PII localStorage keys (migrated to HttpOnly cookies).
    for (const legacyKey of [
      'plane_user_token',
      'plane_user_info',
      'plane_vendor_token',
      'plane_vendor_user',
      'plane_admin_token',
      'plane_admin_user',
    ]) {
      localStorage.removeItem(legacyKey);
    }
  } catch (_) {}

  function readCookie(name) {
    const prefix = `${name}=`;
    const parts = document.cookie ? document.cookie.split(';') : [];
    for (let i = 0; i < parts.length; i += 1) {
      const item = parts[i].trim();
      if (item.startsWith(prefix)) {
        return decodeURIComponent(item.slice(prefix.length));
      }
    }
    return '';
  }

  function extractArgs(el, ev, passMode) {
    if (passMode === 'checked') return [Boolean(el.checked)];
    if (passMode === 'value') return [el.value];
    if (passMode === 'event') return [ev];

    const args = [];
    for (let i = 0; i < 6; i += 1) {
      const key = `arg${i}`;
      if (!(key in el.dataset)) break;
      const raw = el.dataset[key];
      const kind = el.dataset[`t${i}`] || 'str';
      if (kind === 'num') {
        args.push(Number(raw));
      } else if (kind === 'bool') {
        args.push(raw === 'true');
      } else {
        args.push(raw);
      }
    }
    return args;
  }

  function installPortalFetch(portalContext) {
    if (!portalContext || portalContext === 'hub') return;
    if (window.__planeFetchWrapped) return;
    window.__planeFetchWrapped = true;

    const nativeFetch = window.fetch.bind(window);
    window.fetch = function (input, init) {
      const urlStr = typeof input === 'string' ? input : (input && input.url) || '';
      const isApiCall =
        urlStr.startsWith('/api/') ||
        urlStr.includes('/api/v1/');
      if (!isApiCall) {
        return nativeFetch(input, init);
      }

      const opts = Object.assign({}, init || {});
      opts.credentials = 'same-origin';

      const headers = new Headers(opts.headers || {});
      // Never send bearer Authorization tokens from browser JS; rely on HttpOnly cookies.
      headers.delete('Authorization');
      headers.set('X-Portal-Context', portalContext);

      const method = (opts.method || 'GET').toUpperCase();
      if (!['GET', 'HEAD', 'OPTIONS'].includes(method)) {
        const csrfToken = readCookie(`plane_${portalContext}_csrf`);
        if (csrfToken) {
          headers.set('X-CSRF-Token', csrfToken);
        }
      }
      opts.headers = headers;
      return nativeFetch(input, opts);
    };
  }

  function bindDeclarativeHandlers(actions) {
    document.addEventListener('click', (e) => {
      const el = e.target.closest('[data-click]');
      if (!el) return;
      if (el.dataset.stop === '1') {
        e.stopPropagation();
      }
      const fnName = el.dataset.click;
      const fn = actions[fnName];
      if (typeof fn === 'function') {
        const args = extractArgs(el, e, el.dataset.pass);
        fn(...args);
      }
      if (el.dataset.then && typeof actions[el.dataset.then] === 'function') {
        actions[el.dataset.then]();
      }
    });

    document.addEventListener('change', (e) => {
      const el = e.target.closest('[data-change]');
      if (!el) return;
      const fn = actions[el.dataset.change];
      if (typeof fn === 'function') {
        fn(...extractArgs(el, e, el.dataset.pass));
      }
    });

    document.addEventListener('input', (e) => {
      const el = e.target.closest('[data-input]');
      if (!el) return;
      const fn = actions[el.dataset.input];
      if (typeof fn === 'function') {
        fn(...extractArgs(el, e, el.dataset.pass));
      }
    });

    document.addEventListener('submit', (e) => {
      const form = e.target.closest('[data-submit]');
      if (!form) return;
      e.preventDefault();
      const fn = actions[form.dataset.submit];
      if (typeof fn === 'function') {
        fn(e);
      }
    });

    document.addEventListener(
      'error',
      (e) => {
        const target = e.target;
        if (target && target.tagName === 'IMG' && target.dataset && target.dataset.fallbackSrc) {
          const fallback = target.dataset.fallbackSrc;
          delete target.dataset.fallbackSrc;
          target.src = fallback;
        }
      },
      true
    );
  }

  window.PlanePortal = {
    init(portalContext, actionsRegistry) {
      installPortalFetch(portalContext);
      bindDeclarativeHandlers(actionsRegistry || {});
    },
    readCookie,
  };
})();
