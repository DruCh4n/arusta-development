import './style.css';
import { sb, q, loadMe, type Me, type Row } from './supa';
import { esc, icon, guideBtn, toast, busy } from './ui';
import { WEB_PAGES, areaOf, type Ctx, type Page } from './web/pages';
import { PHONE_PAGES } from './m/pages';
import { roleNameOf } from './web/roles';

const app = document.getElementById('app')!;
let ctx: Ctx | null = null;
let cleanup: (() => void) | void;
let badgeTimer = 0;

const isPhone = () => window.matchMedia('(max-width: 760px)').matches;

function parseHash(): { path: string; params: URLSearchParams } {
  const raw = location.hash.replace(/^#/, '') || '/';
  const [path, qs] = raw.split('?');
  return { path, params: new URLSearchParams(qs ?? '') };
}

function go(path: string) {
  if (location.hash === '#' + path) route();
  else location.hash = path;
}

function homeFor(me: Me): string {
  if (me.people_role === 'staff') return '/m/home';
  if (me.people_role === 'store_device') return '/clock';
  return isPhone() && me.employee_id ? '/m/home' : '/home';
}

// Links sent to applicants, new hires, bosses and signers open without a login.
const PUBLIC_PATHS = ['/apply', '/join', '/assess', '/sign'];
function publicRoute(): boolean {
  const { path, params } = parseHash();
  if (!PUBLIC_PATHS.includes(path)) return false;
  if (typeof cleanup === 'function') cleanup();
  cleanup = undefined;
  document.querySelectorAll('.modal-wrap').forEach((m) => m.remove());
  import('./public/public').then((m) => m.renderPublic(app, path, params));
  return true;
}

// The last login's menu and shops, so the shop till still opens when the internet is down.
const CTX_KEY = 'pragma.ctx';
const offlineCtx = (): Ctx | null => { try { return JSON.parse(localStorage.getItem(CTX_KEY) ?? 'null'); } catch { return null; } };
const netDown = (e?: unknown) => !navigator.onLine || e instanceof TypeError || /failed to fetch|networkerror|load failed|network request failed/i.test((e as Error)?.message ?? '');

async function boot() {
  if (publicRoute()) return;
  const { data } = await sb.auth.getSession().catch(() => ({ data: { session: null } }));
  if (!data.session) {
    const saved = offlineCtx();
    if (saved && !navigator.onLine && localStorage.getItem('arusta.auth')) { ctx = saved; toast('No internet: using the copy saved on this device.', 'bad'); return route(); }
    return renderLogin();
  }
  try {
    const me = await loadMe();
    if (!me) {
      await sb.auth.signOut();
      return renderLogin('This login has no access to Pragma. Ask your People team.');
    }
    const stores = await q<Row[]>(sb.from('stores').select('id, code, name, area, is_test, active').order('name'));
    const hr = ['admin', 'pt', 'ops_head'].includes(me.people_role);
    ctx = {
      me,
      stores: stores.filter((s) => s.active),
      scopeStores: stores.filter((s) => s.active && (hr || me.store_ids.includes(s.id))),
    };
    localStorage.setItem(CTX_KEY, JSON.stringify(ctx));
    route();
  } catch (e) {
    const saved = offlineCtx();
    if (saved && netDown(e) && saved.me.user_id === data.session.user.id) { ctx = saved; toast('No internet: using the copy saved on this device.', 'bad'); return route(); }
    app.innerHTML = `<div class="center-msg"><p>${esc((e as Error).message)}</p><button class="btn" onclick="location.reload()">Try again</button></div>`;
  }
}

function route() {
  if (publicRoute()) return;
  if (!ctx) return void boot();
  if (typeof cleanup === 'function') cleanup();
  cleanup = undefined;
  document.querySelectorAll('.modal-wrap').forEach((m) => m.remove());
  const { path, params } = parseHash();
  const me = ctx.me;

  if (path.startsWith('/m/')) {
    const key = path.slice(3) || 'home';
    const page = PHONE_PAGES.find((p) => p.key === key);
    if (!page || !me.employee_id) return go(homeFor(me));
    return renderPhone(page, params);
  }
  const key = path.slice(1) || '';
  const page = WEB_PAGES.find((p) => p.key === key);
  if (!page || !me.pages.includes(page.key)) return go(homeFor(me));
  renderWeb(page, params);
}

// ── Web shell (desktop admin) ───────────────────────────────────────────
function renderWeb(page: Page, params: URLSearchParams) {
  const me = ctx!.me;
  const area = areaOf(page);
  const mine = WEB_PAGES.filter((p) => me.pages.includes(p.key));
  const firstOf = (a: string) => mine.find((p) => areaOf(p) === a);
  const hrStart = firstOf('hr'), posStart = firstOf('pos');
  const sw = hrStart && posStart
    ? `<div class="area-switch" role="tablist" aria-label="Switch area">
        <a role="tab" href="#/${hrStart.key}" class="${area === 'hr' ? 'on' : ''}" aria-selected="${area === 'hr'}">${icon('users')}HR</a>
        <a role="tab" href="#/${posStart.key}" class="${area === 'pos' ? 'on' : ''}" aria-selected="${area === 'pos'}">${icon('receipt')}POS</a></div>`
    : '';
  const sections = [...new Set(mine.filter((p) => areaOf(p) === area).map((p) => p.section))];
  const nav = sections
    .map((sec) => {
      const items = mine.filter((p) => areaOf(p) === area && p.section === sec);
      if (!items.length) return '';
      return `<div class="nav-sec">${esc(sec)}</div>` +
        items.map((p) => `<a href="#/${p.key}" class="nav-item ${p.key === page.key ? 'on' : ''}">${icon(p.icon)}<span>${esc(p.title)}</span><b class="badge" data-badge="${p.key}" hidden></b></a>`).join('');
    })
    .join('');
  app.innerHTML = `<div class="shell">
    <aside class="side" id="side">
      <a class="brand" href="#/${(area === 'pos' ? posStart : hrStart)?.key ?? 'home'}"><img src="./icon.svg" alt="" width="28" height="28"/><span>Pragma<small>${area === 'pos' ? 'POS' : 'HR'}</small></span></a>
      ${sw}
      <nav>${nav}</nav>
      <div class="side-foot">
        ${me.employee_id ? `<a class="nav-item" href="#/m/home">${icon('phone')}<span>Phone app</span></a>` : ''}
        <div class="who"><b>${esc(me.display_name)}</b><span>${esc(roleNameOf(me.people_role))}</span></div>
        <button class="nav-item" data-signout>${icon('logout')}<span>Sign out</span></button>
      </div>
    </aside>
    <div class="main">
      <header class="top"><button class="icon-btn menu-btn" data-menu aria-label="Menu">${icon('menu')}</button>
        <h1>${esc(page.title)}</h1>${guideBtn(page.key)}<span class="grow"></span><span class="tz">WIB · ${esc(new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Jakarta', weekday: 'short', day: 'numeric', month: 'short' }).format(new Date()))}</span></header>
      <section class="page" id="page"></section>
    </div></div>`;
  wireShell();
  const el = document.getElementById('page')!;
  Promise.resolve(page.render(el, ctx!, params)).then((c) => (cleanup = c ?? undefined));
  refreshBadges();
}

async function refreshBadges() {
  clearTimeout(badgeTimer);
  if (!ctx || !['admin', 'pt', 'ops_head', 'am'].includes(ctx.me.people_role)) return;
  try {
    const { data } = await sb.rpc('my_badges');
    const b = (data as Row[])?.[0] ?? {};
    for (const [k, v] of Object.entries({ review: b.review, corrections: b.corrections, leave: b.leave, claims: b.claims, 'shift-changes': b.shifts, promotions: b.promotions, 'data-updates': b.data_changes, 'photo-requests': b.photos, assets: b.asset_requests })) {
      document.querySelectorAll<HTMLElement>(`[data-badge="${k}"]`).forEach((el) => {
        el.hidden = !v;
        el.textContent = String(v ?? '');
      });
    }
    const { data: pb } = await sb.rpc('people_badges');
    const h = (pb as Row[])?.[0] ?? {};
    for (const [k, v] of Object.entries({ recruitment: h.applications, onboarding: h.onboarding, 'probation-reviews': h.reviews, outbox: h.outbox })) {
      document.querySelectorAll<HTMLElement>(`[data-badge="${k}"]`).forEach((el) => { el.hidden = !v; el.textContent = String(v ?? ''); });
    }
  } catch { /* badges are best effort */ }
  badgeTimer = window.setTimeout(refreshBadges, 60_000);
}
window.addEventListener('arusta:badges', () => refreshBadges());

// ── Phone shell (staff app) ─────────────────────────────────────────────
function renderPhone(page: Page, params: URLSearchParams) {
  const me = ctx!.me;
  const tabs = PHONE_PAGES.filter((p) => p.tab);
  const manager = me.people_role !== 'staff' && me.people_role !== 'store_device';
  app.innerHTML = `<div class="phone-shell">
    <header class="ptop"><div><small>${esc(page.key === 'home' ? greeting() : 'Pragma')}</small><h1>${esc(page.key === 'home' ? me.display_name.split(' ')[0] : page.title)}</h1></div>
      ${guideBtn('m-' + page.key)}${manager && !isPhone() ? `<a class="icon-btn" href="#/home" title="Web version">${icon('monitor')}</a>` : ''}</header>
    <main class="pbody" id="page"></main>
    <nav class="ptabs">${tabs.map((p) => `<a href="#/m/${p.key}" class="${p.key === page.key ? 'on' : ''}">${icon(p.icon)}<span>${esc(p.title)}</span></a>`).join('')}</nav>
  </div>`;
  const el = document.getElementById('page')!;
  Promise.resolve(page.render(el, ctx!, params)).then((c) => (cleanup = c ?? undefined));
}

function greeting() {
  const h = Number(new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Jakarta', hour: 'numeric', hour12: false }).format(new Date()));
  return h < 11 ? 'Good morning' : h < 15 ? 'Good afternoon' : h < 19 ? 'Good evening' : 'Good night';
}


function wireShell() {
  app.querySelector('[data-signout]')?.addEventListener('click', signOut);
  app.querySelector('[data-menu]')?.addEventListener('click', () => document.getElementById('side')?.classList.toggle('open'));
  app.querySelectorAll('.side .nav-item').forEach((a) => a.addEventListener('click', () => document.getElementById('side')?.classList.remove('open')));
}

export async function signOut() {
  localStorage.removeItem(CTX_KEY);
  await sb.auth.signOut();
  ctx = null;
  location.hash = '';
  renderLogin();
}

// ── Login ───────────────────────────────────────────────────────────────
function renderLogin(msg = '') {
  app.innerHTML = `<div class="login">
    <form class="login-card">
      <img src="./icon.svg" alt="" width="44" height="44"/>
      <h1>Pragma</h1>
      <p class="muted">Schedules, clock-in, attendance and the shop till. Sign in with the email your People team gave you.</p>
      ${msg ? `<div class="note bad">${esc(msg)}</div>` : ''}
      <label>Email<input type="email" name="email" autocomplete="username" required /></label>
      <label>Password<input type="password" name="password" autocomplete="current-password" required minlength="8" /></label>
      <button class="btn primary block">Sign in</button>
      <p class="tiny muted">Test system · sample data only · <a href="../">About the product</a></p>
    </form></div>`;
  const form = app.querySelector('form')!;
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(form);
    const btn = form.querySelector('button')!;
    busy(btn, true, 'Signing in…');
    const { error } = await sb.auth.signInWithPassword({ email: String(fd.get('email')).trim(), password: String(fd.get('password')) });
    busy(btn, false);
    if (error) return toast(error.message === 'Invalid login credentials' ? 'Wrong email or password.' : error.message, 'bad');
    boot();
  });
}

window.addEventListener('hashchange', route);
sb.auth.onAuthStateChange((ev) => {
  if (ev === 'SIGNED_OUT' && ctx) {
    ctx = null;
    renderLogin();
  }
});
boot();

if ('serviceWorker' in navigator && import.meta.env.PROD) {
  navigator.serviceWorker.register('./sw.js').catch(() => {});
}
