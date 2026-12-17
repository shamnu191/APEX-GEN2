/* One authenticated workspace, one live browsing context per visited destination.
 * Only the catalog and presentation choices survive a document reload. */
(() => {
  'use strict';
  const payload = document.getElementById('apexFirstPage');
  const initial = JSON.parse(payload.textContent);
  payload.remove();
  const records = new Set();
  const uid = () => crypto.randomUUID?.() || Math.random().toString(36).slice(2) + Date.now().toString(36);
  const address = (s, base = location.href) => new URL(s, base);
  const record = (win) => [...records].find((r) => r.frame.contentWindow === win);
  const byKey = (id) => [...records].find((r) => r.id === id);
  const catalog = new Map(),
    paths = new Map();
  const path = (url) => url.pathname.replace(/\/+$/, '') || '/';
  let home, active, owner, revision, storageKey, settings, preferenceURL, workspace;
  let opening;
  const visible = () => opening?.source || active;
  let order = [],
    generation = 0,
    saved = '',
    queue = Promise.resolve(),
    ending = false;
  const get = (kind, key) => {
    try {
      return JSON.parse(window[kind].getItem(key));
    } catch {
      return null;
    }
  };
  const put = (kind, key, value) => {
    try {
      window[kind].setItem(key, JSON.stringify(value));
    } catch {}
  };
  const list = (keys) => [...new Set(Array.isArray(keys) ? keys : [])].filter((k) => catalog.has(k));
  const ids = () => list([...settings.pinned, ...order]);
  const pref = () => ({ pinned: settings.pinned, layout: settings.layout, density: settings.density });
  const cache = () => put('localStorage', storageKey, settings);
  function session() {
    put('sessionStorage', storageKey, {
      order: list(order),
      active: catalog.has(active?.id) ? active.id : null,
    });
  }
  function persist() {
    cache();
    const value = JSON.stringify(pref());
    if (value === saved) return;
    saved = value;
    const token = visible().frame.contentDocument.querySelector('meta[name="csrf-token"]')?.content;
    queue = queue
      .then(async () => {
        const response = await fetch(preferenceURL, {
          method: 'POST',
          credentials: 'same-origin',
          keepalive: true,
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': token || '',
            Accept: 'application/json',
          },
          body: JSON.stringify({ key: 'workspace_tabs', value: JSON.parse(value) }),
        });
        if (!response.ok || !(await response.json()).ok) throw Error();
      })
      .catch(() => {
        if (value !== saved) return;
        saved = '';
        active?.view?.notice('Tab settings could not sync. Open Settings and save again.');
      });
  }
  // Other browser windows can share a login cookie. Retire those windows'
  // private documents immediately when a different shared login takes over.
  let accountChannel;
  function watchAccount(node) {
    try {
      const actor = node.ownerDocument.body.dataset.workspaceUserId;
      if (!actor || !window.BroadcastChannel) return;
      accountChannel = new BroadcastChannel('apex-shared-login-v1');
      accountChannel.onmessage = (event) => {
        const value = event.data;
        if (ending || !value || (value.actor === actor && !value.logout)) return;
        ending = true;
        for (const r of [...records]) discard(r);
        const link = document.createElement('a');
        link.href = '/';
        link.textContent = 'Your sign-in changed. Return to APEX';
        link.style.cssText = 'display:block;margin:3rem;color:#00755f;font:16px system-ui';
        document.body.replaceChildren(link);
        document.title = 'APEX GEN2';
        history.replaceState(null, '', '/');
        accountChannel.close();
      };
      accountChannel.postMessage({ actor });
    } catch {} // The next authenticated request still verifies access.
  }
  function syncCatalog(cfg, node) {
    if (revision === cfg.catalog_revision && owner) return;
    const first = !owner;
    owner = cfg.cache_scope;
    workspace = cfg.workspace;
    revision = cfg.catalog_revision;
    storageKey = 'apex-tabs-v1:' + workspace + ':' + cfg.user_id + ':' + owner;
    home = address(node.dataset.home);
    preferenceURL = node.dataset.preference;
    catalog.clear();
    paths.clear();
    for (const item of cfg.catalog) {
      if (item.alias_for || !item.url || !item.key) continue;
      const u = address(item.url);
      if (u.origin !== location.origin || (workspace === 'life') !== u.pathname.startsWith('/life/'))
        continue;
      const key = path(u);
      if (key === path(home)) continue;
      const options = paths.get(key) || [];
      if (options.some((id) => catalog.get(id).url === u.href)) continue;
      options.push(item.key);
      paths.set(key, options);
      catalog.set(item.key, {
        id: item.key,
        label: item.name,
        group: item.parent_name,
        icon: item.icon_svg,
        url: u.href,
      });
    }
    const local = first ? get('localStorage', storageKey) : settings;
    const layout = first ? local || cfg.workspace_tabs : settings;
    settings = {
      pinned: list(layout?.pinned),
      layout: layout?.layout === 'wrap' ? 'wrap' : 'single',
      density: layout?.density === 'compact' ? 'compact' : 'comfortable',
      // Only a saved, explicitly expanded layout opens on first paint.
      collapsed: local?.collapsed !== false,
    };
    if (first) {
      watchAccount(node);
      order = list(get('sessionStorage', storageKey)?.order);
      saved = JSON.stringify(pref());
    } else {
      order = list(order);
      for (const r of [...records]) {
        if (!r.id || r.id.startsWith('@') || catalog.has(r.id)) continue;
        if (r === active) {
          end(home.href);
          return;
        }
        discard(r);
      }
    }
    cache();
    generation++;
  }
  function destination(u) {
    if (u.origin !== location.origin || (workspace === 'life') !== u.pathname.startsWith('/life/')) return;
    const key = path(u);
    if (key === path(home)) return '@home';
    const options = paths.get(key);
    if (options) {
      return (
        options.find((id) => catalog.get(id).url === u.href) ||
        options.find((id) => {
          const link = address(catalog.get(id).url);
          return (
            link.hash === u.hash && [...link.searchParams].every(([k, v]) => u.searchParams.get(k) === v)
          );
        }) ||
        options[0]
      );
    }
    if (/^\/(?:life\/)?modules(?:\/[^/]+)?$/.test(key)) return '@hub:' + key;
  }
  function end(url) {
    if (ending) return;
    ending = true;
    for (const r of records) r.frame.inert = true;
    location.replace(url);
  }
  function discard(r) {
    if (!records.delete(r)) return;
    if (opening && (r === opening.source || r === opening.target)) finishOpening(opening.target);
    r.frame.remove();
    try {
      for (const k of Object.keys(sessionStorage)) {
        if (k.startsWith('apex153:') && k.includes(':visit:' + r.token + ':')) sessionStorage.removeItem(k);
      }
    } catch {}
  }
  function frame(id, url) {
    const el = document.createElement('iframe');
    const r = { id, token: uid(), frame: el, url, loaded: false, view: null };
    records.add(r);
    el.title = catalog.get(id)?.label || 'APEX GEN2';
    el.id = 'apexView-' + r.token;
    el.inert = true;
    el.addEventListener('load', () => {
      if (!records.has(r)) return;
      try {
        const win = el.contentWindow;
        if (win.location.href === 'about:blank') return;
        finishOpening(r); // Also release for non-module documents such as an HTTP error.
        if (
          /^\/(?:life\/)?(?:login|logout|choose-workspace|auth\/|reset-password)/.test(win.location.pathname)
        ) {
          end(win.location.href);
          return;
        }
        if (!el.contentDocument.getElementById('apexWorkspaceTabs')) {
          // A forbidden or expired destination cannot leave other views available.
          if (
            el.contentDocument.querySelector('form [name="password"]') ||
            /403|forbidden|access denied/i.test(el.contentDocument.title)
          )
            end(home?.href || '/');
          else if (!r.view && records.size > 1) fallback(r);
        }
        if (r.view) {
          r.loaded = true;
          syncURL(r);
        }
      } catch {
        if (r === active) end(home?.href || '/');
      }
    });
    return r;
  }
  function fallback(r) {
    const back = document.createElement('button');
    back.textContent = '← Back to workspace';
    back.type = 'button';
    back.onclick = () => close(r.id);
    r.frame.contentDocument.body.prepend(back);
  }
  function syncURL(r, push = false) {
    if (ending || r !== active || !records.has(r)) return;
    if (r.view) {
      const win = r.frame.contentWindow;
      if (win.location.origin === location.origin) r.url = win.location.href;
      document.title = win.document.title || 'APEX GEN2';
    }
    const data = { apexTab: r.token };
    if (push || history.state?.apexTab !== r.token || location.href !== r.url)
      history[push ? 'pushState' : 'replaceState'](data, '', r.url);
  }
  // Keep the outgoing shell visible while the destination is still blank.
  // A late load from an earlier visit cannot take focus or dismiss a newer one.
  function finishOpening(target) {
    if (opening?.target !== target) return;
    const { source, release } = opening;
    opening = null;
    source.frame.inert = true;
    release();
    if (!ending && target === active && records.has(target)) target.frame.inert = false;
  }
  function startOpening(source, target) {
    if (!source?.view || !records.has(source) || target === source || target.loaded || target.view) return;
    const stay = () => {
      if (opening?.target !== target) return;
      activate(source, false);
      // Only abandon an uninitialized GET. Never discard a live document or form.
      if (!target.view && !target.loaded) {
        discard(target);
        order = order.filter((id) => id !== target.id);
        generation++;
        session();
        draw();
      }
    };
    const release = source.frame.contentWindow.ApexModuleLoading?.tabTransition?.(
      target.url, catalog.get(target.id)?.label, stay,
    );
    if (release) opening = { source, target, release };
  }
  function draw() {
    const view = active?.view || opening?.source.view;
    if (!view) return;
    view.paint(
      { ...settings, active: active.id, open: list(order), pinned: [...settings.pinned] },
      [...catalog.values()],
      generation,
    );
  }
  function activate(r, push = true) {
    if (ending || !records.has(r)) return;
    const old = active;
    if (old !== r) {
      const prior = visible();
      if (opening) finishOpening(opening.target);
      if (old && records.has(old)) {
        old.view?.depart();
        old.frame.inert = true;
      }
      active = r;
      startOpening(prior, r);
    }
    r.frame.inert = Boolean(opening);
    if (opening) opening.source.frame.inert = false;
    draw();
    syncURL(r, push);
    session();
    if (old !== r && r.loaded) r.frame.contentWindow.focus();
  }
  function open(id, url, replace = false, push = true) {
    if (ending) return;
    let r = byKey(id);
    if (r && replace && r.url !== url) {
      if (r.view && !r.view.canClose()) return;
      discard(r);
      r = null;
    }
    if (!r) {
      r = frame(id, url);
      order = list([...order, id]);
      r.frame.src = url;
      document.body.append(r.frame);
      generation++;
    }
    if (r !== active) activate(r, push);
    else if (!push) syncURL(r);
  }
  function close(id) {
    const r = byKey(id),
      current = r && r === active;
    if (r?.view && !r.view.canClose()) return;
    const wasPinned = settings.pinned.includes(id);
    settings.pinned = settings.pinned.filter((k) => k !== id);
    order = order.filter((k) => k !== id);
    generation++;
    const next = byKey(ids().find((k) => byKey(k)?.loaded)) || byKey('@home');
    if (current && wasPinned) persist();
    if (r) discard(r);
    if (current) {
      active = null;
      if (next && records.has(next)) activate(next, false);
      else open('@home', home.href, false, false);
    } else {
      if (wasPinned) persist();
      session();
      draw();
    }
  }
  function route(r, url, fromChrome = false) {
    if (ending || (r !== active && r !== opening?.source)) return false;
    const u = address(url, r.url),
      id = destination(u);
    if (!id) return false;
    const m = catalog.get(id);
    const explicit =
      !fromChrome &&
      !!m &&
      ([...u.searchParams].some(
        ([key, value]) =>
          !['workspace', 'origin_workspace'].includes(key) && address(m.url).searchParams.get(key) !== value,
      ) ||
        (u.hash && u.hash !== address(m.url).hash));
    if (id === r.id && !fromChrome) return false;
    open(id, fromChrome && m ? m.url : u.href, explicit);
    return true;
  }
  function cycle(e) {
    if (
      e.defaultPrevented ||
      !e.altKey ||
      e.ctrlKey ||
      e.metaKey ||
      e.shiftKey ||
      e.isComposing ||
      !(e.code === 'KeyQ' || e.key?.toLowerCase() === 'q' || e.key === 'Tab')
    )
      return;
    const loaded = ids().filter((k) => byKey(k)?.loaded);
    if (loaded.length < 2) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    activate(byKey(loaded[(loaded.indexOf(active.id) + 1) % loaded.length]));
  }
  window.addEventListener('keydown', cycle, true);
  window.addEventListener('popstate', (e) => {
    if (!owner || ending) return;
    const r = [...records].find((item) => item.token === e.state?.apexTab);
    if (r) activate(r, false);
    else {
      // A closed visit can never supply a search, selected record or draft.
      const id = destination(address(location.href)),
        m = catalog.get(id);
      if (m) open(id, m.url, false, false);
      else open('@home', home.href, false, false);
    }
  });
  // Frozen documents must not resurrect a prior login after Back/Forward.
  window.addEventListener('pagehide', (event) => {
    if (event.persisted) document.body.inert = true;
  });
  window.addEventListener('pageshow', (event) => {
    if (event.persisted) location.reload();
  });
  window.ApexTabHost = Object.freeze({
    scope: (win) => {
      const r = record(win);
      return r ? 'visit:' + r.token + ':' : '';
    },
    attach(win, cfg, node, view) {
      const r = record(win);
      if (!r || !cfg?.cache_scope || !cfg.catalog || ending) return;
      if (owner && (cfg.cache_scope !== owner || workspace !== cfg.workspace)) {
        end(win.location.href);
        return;
      }
      syncCatalog(cfg, node);
      if (!records.has(r) || ending) return;
      r.view = view;
      if (opening?.target === r) {
        // Hand off to the destination's own essential-data and error states.
        win.document.addEventListener('DOMContentLoaded', () => finishOpening(r), { once: true });
      }
      r.url = win.location.href;
      const nav = destination(address(r.url));
      const source = cfg.catalog.find((m) => m.active && catalog.has(m.key));
      const actual = nav || source?.key;
      if (!r.id) r.id = actual || '@page:' + r.token;
      else if (actual && actual !== r.id) {
        const old = byKey(actual);
        const wasActive = active === r;
        order = order.filter((id) => id !== r.id);
        generation++;
        if (old && old !== r) {
          // A late redirect may retire its own view. It must never steal
          // focus or replace an unrelated foreground transaction.
          if (!wasActive || !r.id.startsWith('@drill:') || (old.view && !old.view.canClose())) {
            discard(r);
            if (wasActive) activate(old, false);
            else {
              session();
              draw();
            }
            return;
          }
          discard(old);
        }
        r.id = actual;
      }
      order = list([...order, r.id]);
      r.frame.title = catalog.get(r.id)?.label || win.document.title;
      win.addEventListener('keydown', cycle, true);
      win.addEventListener(
        'pagehide',
        () => {
          if (r.view === view) {
            r.loaded = false;
            r.view = null;
          }
        },
        { once: true },
      );
      win.navigation?.addEventListener('currententrychange', () => syncURL(r));
      win.addEventListener('popstate', () => syncURL(r));
      if (!active || r === active) activate(r, false);
      else
        view.paint(
          { ...settings, active: r.id, open: list(order), pinned: [...settings.pinned] },
          [...catalog.values()],
          generation,
        );
      const valid = () => records.has(r) && r.view === view && !ending;
      return Object.freeze({
        get active() {
          return valid() && active === r;
        },
        open: (url, chrome = false) => valid() && route(r, url, chrome),
        drill: (url) => {
          if (!valid()) return false;
          if (active !== r) return true;
          const target = address(url, r.url);
          if (
            target.origin !== location.origin ||
            (workspace === 'life') !== target.pathname.startsWith('/life/')
          )
            return false;
          const id = destination(target);
          open(id || '@drill:' + uid(), target.href, true);
          return true;
        },
        choose: (id) => {
          if (valid() && catalog.has(id)) open(id, catalog.get(id).url);
        },
        reload: () => {
          if (!valid() || active !== r || !r.view.canClose()) return;
          // Use a fresh GET in this view only. Never resubmit a previous form POST.
          const target = address(r.url);
          target.hash = '';
          win.ApexModuleLoading?.tabTransition?.(target.href, catalog.get(r.id)?.label);
          win.location.replace(target.href);
        },
        close: (id) => {
          if (valid()) close(id);
        },
        toggle: () => {
          if (valid()) {
            settings.collapsed = !settings.collapsed;
            cache();
            draw();
          }
        },
        arrange: (draft, temporary) => {
          if (!valid()) return;
          const old = ids();
          settings.pinned = list(draft.pinned);
          settings.layout = draft.layout;
          settings.density = draft.density;
          order = list([...(temporary || []), ...old]).filter(
            (id) => !settings.pinned.includes(id) && (byKey(id) || order.includes(id)),
          );
          generation++;
          persist();
          session();
          draw();
        },
        otherDrafts: () => [...records].some((peer) => peer !== r && peer.view?.dirty()),
        revoke: () => {
          if (valid()) end(home.href);
        },
        logout: () => {
          if (valid()) accountChannel?.postMessage({ logout: true });
        },
        leave: (url) => {
          if (valid()) location.assign(url);
        },
        notify: (data) => {
          if (valid()) for (const peer of records) if (peer !== r && peer.view) peer.view.notify(data);
        },
      });
    },
  });
  const first = frame(null, location.href);
  document.body.append(first.frame);
  first.frame.inert = false;
  const doc = first.frame.contentDocument;
  doc.open();
  doc.write(initial);
  doc.close();
})();
