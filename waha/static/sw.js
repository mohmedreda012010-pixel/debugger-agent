// Service Worker: تشغيل التطبيق دون إنترنت (الواجهة محفوظة على الجهاز). البيانات تُخزن في IndexedDB.
const VERSION = 'waha-v1';
const SHELL = [
  '/', '/static/css/app.css', '/static/js/app.js', '/static/js/api.js', '/static/js/ui.js',
  '/static/js/views/chat.js', '/static/js/views/dashboard.js', '/static/js/views/record.js', '/static/js/views/shifts.js',
  '/static/js/views/inventory.js', '/static/js/views/workers.js', '/static/js/views/reports.js', '/static/js/views/misc.js',
  '/static/icons/icon.svg', '/static/icons/icon-192.png', '/manifest.webmanifest',
];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(VERSION).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.pathname.startsWith('/api/')) return; // البيانات دائماً من الخادم
  if (url.origin.includes('fonts.g')) {
    e.respondWith(caches.open(VERSION).then(async (c) => (await c.match(e.request)) || fetch(e.request).then((r) => { c.put(e.request, r.clone()); return r; })));
    return;
  }
  if (url.origin !== location.origin) return;
  // الشبكة أولاً (لأحدث نسخة) ثم النسخة المحفوظة عند انقطاع الإنترنت
  e.respondWith(fetch(e.request).then((r) => {
    if (r.ok) { const copy = r.clone(); caches.open(VERSION).then((c) => c.put(e.request.mode === 'navigate' ? '/' : e.request, copy)); }
    return r;
  }).catch(async () => (await caches.match(e.request.mode === 'navigate' ? '/' : e.request)) || caches.match('/')));
});
