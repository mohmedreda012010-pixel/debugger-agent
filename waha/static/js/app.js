import { api, isOnline, outbox, session, syncOutbox } from './api.js';
import { $, esc, toast } from './ui.js';
import * as chat from './views/chat.js';
import * as dashboard from './views/dashboard.js';
import * as record from './views/record.js';
import * as shifts from './views/shifts.js';
import * as inventory from './views/inventory.js';
import * as workers from './views/workers.js';
import * as reports from './views/reports.js';
import * as misc from './views/misc.js';

export const ctx = { meta: null };

const ROUTES = {
  chat: { view: chat.render, title: 'المساعد الذكي', icon: '💬' },
  dashboard: { view: dashboard.render, title: 'لوحة التحكم', icon: '📊' },
  record: { view: record.renderForm, title: 'تسجيل عملية', icon: '➕' },
  transactions: { view: record.renderList, title: 'العمليات', icon: '📋' },
  tx: { view: record.renderDetail, title: 'تفاصيل العملية', hidden: true },
  shifts: { view: shifts.render, title: 'الشفتات', icon: '🕐' },
  inventory: { view: inventory.render, title: 'المخازن', icon: '📦' },
  item: { view: inventory.renderItem, title: 'كشف حركة صنف', hidden: true },
  workers: { view: workers.render, title: 'العمال', icon: '👷' },
  worker: { view: workers.renderWorker, title: 'ملف عامل', hidden: true },
  reports: { view: reports.render, title: 'التقارير', icon: '📑' },
  search: { view: misc.renderSearch, title: 'البحث', icon: '🔍' },
  audit: { view: misc.renderAudit, title: 'سجل المراجعة', icon: '🛡️' },
  settings: { view: misc.renderSettings, title: 'الإعدادات', icon: '⚙️' },
};
const TABS = ['chat', 'dashboard', 'record', 'reports'];

export function go(path) { location.hash = '#/' + path; }

export async function loadMeta() {
  ctx.meta = await api('/api/meta');
  applyTheme(ctx.meta.settings);
  return ctx.meta;
}

export function applyTheme(s) {
  if (!s) return;
  const r = document.documentElement.style;
  if (s.theme_primary) r.setProperty('--navy', s.theme_primary);
  if (s.theme_accent) r.setProperty('--gold', s.theme_accent);
  localStorage.setItem('waha_theme', JSON.stringify({ p: s.theme_primary, a: s.theme_accent }));
}

function shell() {
  const nav = Object.entries(ROUTES).filter(([, r]) => !r.hidden)
    .map(([k, r]) => `<a href="#/${k}" data-route="${k}"><span class="ic">${r.icon}</span><span>${esc(r.title)}</span></a>`).join('');
  const tabs = TABS.map((k) => `<a href="#/${k}" data-route="${k}"><span class="ic">${ROUTES[k].icon}</span><span>${esc(ROUTES[k].title)}</span></a>`).join('')
    + '<button id="more-btn" type="button"><span class="ic">☰</span><span>المزيد</span></button>';
  $('#app').innerHTML = `
    <aside class="sidebar" id="sidebar">
      <div class="brand"><img src="/static/icons/icon.svg" alt=""><div><b>دفتر واحة العرب</b><small>للمأكولات البدوية</small></div></div>
      <nav>${nav}</nav>
      <div class="side-foot"><span id="net-state"></span></div>
    </aside>
    <div class="backdrop" id="backdrop"></div>
    <main class="main">
      <header class="topbar"><h1 id="page-title"></h1><div class="top-actions">
        <span id="outbox-badge" class="badge warn" hidden></span>
        <a class="icon-btn" href="#/search" title="بحث">🔍</a></div></header>
      <div id="offline-bar" class="offline-bar" hidden>أنت غير متصل بالإنترنت — العمليات تُحفظ على الجهاز وتُزامَن تلقائياً عند عودة الاتصال</div>
      <section id="view" class="view"></section>
    </main>
    <nav class="tabbar">${tabs}</nav>`;
  $('#more-btn').onclick = () => document.body.classList.toggle('nav-open');
  $('#backdrop').onclick = () => document.body.classList.remove('nav-open');
}

async function route() {
  if (!session.token) return renderAuth();
  if (!$('#view')) shell();
  if (!ctx.meta) {
    try { await loadMeta(); } catch (e) { if (!session.token) return renderAuth(); toast(e.message, 'error'); }
  }
  document.body.classList.remove('nav-open');
  const [name, ...rest] = (location.hash.replace(/^#\/?/, '') || 'chat').split('/');
  const r = ROUTES[name] || ROUTES.chat;
  document.querySelectorAll('[data-route]').forEach((a) => a.classList.toggle('active', a.dataset.route === name));
  $('#page-title').textContent = r.title;
  document.title = `${r.title} — دفتر واحة العرب`;
  const view = $('#view');
  view.className = 'view view-' + name;
  try {
    await r.view(view, ...rest.map(decodeURIComponent));
  } catch (e) {
    view.innerHTML = `<div class="card error-card">${esc(e.message)}</div>`;
  }
}

async function renderAuth() {
  $('#app').innerHTML = '<div class="auth-wrap"><div class="auth-card" id="auth"></div></div>';
  let st = { owner_exists: true };
  try { st = await api('/api/status', { cacheable: false }); } catch (e) { /* offline */ }
  const box = $('#auth');
  const setup = !st.owner_exists;
  box.innerHTML = `
    <img class="auth-logo" src="/static/icons/icon.svg" alt="">
    <h2>دفتر واحة العرب الذكي</h2><p class="muted">واحة العرب للمأكولات البدوية</p>
    ${setup ? '<p class="note">أول تشغيل: أنشئ حساب المالك. لا يمكن إنشاء حساب آخر بعد ذلك.</p>' : ''}
    <form id="auth-form">
      <label>اسم المستخدم<input name="username" autocomplete="username" required></label>
      <label>كلمة المرور<input name="password" type="password" autocomplete="${setup ? 'new-password' : 'current-password'}" minlength="${setup ? 8 : 1}" required></label>
      ${setup ? `<label>تأكيد كلمة المرور<input name="password2" type="password" required></label>
        <label>رمز PIN (4 إلى 8 أرقام) — يُطلب عند التعديل والحذف<input name="pin" type="password" inputmode="numeric" pattern="[0-9]{4,8}" required></label>` : ''}
      <p class="err" hidden></p>
      <button class="btn gold block">${setup ? 'إنشاء حساب المالك' : 'دخول'}</button>
    </form>`;
  $('#auth-form').onsubmit = async (e) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    const err = $('.err', box);
    try {
      if (setup && f.password !== f.password2) throw new Error('كلمتا المرور غير متطابقتين');
      const r = await api(setup ? '/api/setup' : '/api/login', { method: 'POST', body: f, cacheable: false });
      session.set(r.token);
      ctx.meta = null;
      $('#app').innerHTML = '';
      location.hash = '#/chat';
      route();
    } catch (ex) { err.hidden = false; err.textContent = ex.message; }
  };
}

async function refreshBadges() {
  const ops = await outbox.all().catch(() => []);
  const b = $('#outbox-badge');
  if (b) {
    const pending = ops.filter((o) => o.status === 'pending').length;
    const rejected = ops.filter((o) => o.status === 'rejected').length;
    b.hidden = !ops.length;
    b.textContent = pending ? `${pending} بانتظار المزامنة` : `${rejected} مرفوضة — راجعها`;
    b.onclick = () => go('settings');
  }
  const off = $('#offline-bar');
  if (off) off.hidden = isOnline();
  const ns = $('#net-state');
  if (ns) ns.textContent = isOnline() ? '🟢 متصل' : '🔴 غير متصل';
}

session.onChange(async (ev) => {
  if (ev === 'logout') { ctx.meta = null; renderAuth(); return; }
  if (ev === 'online') {
    const r = await syncOutbox();
    if (r && r.applied) toast(`تمت مزامنة ${r.applied} عملية`, 'success');
    if (r && r.rejected) toast(`${r.rejected} عملية رفضها الخادم — راجعها في الإعدادات`, 'error', 6000);
  }
  refreshBadges();
});

window.addEventListener('hashchange', route);
window.addEventListener('load', () => {
  try {
    const t = JSON.parse(localStorage.getItem('waha_theme') || 'null');
    if (t) applyTheme({ theme_primary: t.p, theme_accent: t.a });
  } catch (_) {}
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
  route().then(() => { refreshBadges(); syncOutbox().then(refreshBadges); });
});
