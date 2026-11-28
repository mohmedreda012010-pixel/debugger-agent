// طبقة البيانات: الاتصال بالخادم + التخزين المحلي (IndexedDB) للعمل دون إنترنت + المزامنة.
const DB_NAME = 'waha-offline';
let _db;

function idb() {
  if (_db) return Promise.resolve(_db);
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => {
      const d = req.result;
      d.createObjectStore('outbox', { keyPath: 'client_uuid' });
      d.createObjectStore('cache', { keyPath: 'url' });
    };
    req.onsuccess = () => { _db = req.result; resolve(_db); };
    req.onerror = () => reject(req.error);
  });
}

async function store(name, mode, fn) {
  const d = await idb();
  return new Promise((resolve, reject) => {
    const t = d.transaction(name, mode);
    const s = t.objectStore(name);
    const r = fn(s);
    t.oncomplete = () => resolve(r && r.result !== undefined ? r.result : undefined);
    t.onerror = () => reject(t.error);
  });
}

export const outbox = {
  add: (op) => store('outbox', 'readwrite', (s) => s.put(op)),
  all: () => store('outbox', 'readonly', (s) => s.getAll()),
  remove: (id) => store('outbox', 'readwrite', (s) => s.delete(id)),
};
const cache = {
  put: (url, data) => store('cache', 'readwrite', (s) => s.put({ url, data, at: Date.now() })).catch(() => {}),
  get: (url) => store('cache', 'readonly', (s) => s.get(url)).catch(() => null),
};

export function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID();
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    return (c === 'x' ? r : (r & 0x3) | 0x8).toString(16);
  });
}

export class ApiError extends Error {
  constructor(message, status, code, details) {
    super(message); this.status = status; this.code = code; this.details = details || {};
  }
}

const state = { token: localStorage.getItem('waha_token') || '', online: navigator.onLine, listeners: new Set() };
export const session = {
  get token() { return state.token; },
  set(token) { state.token = token; token ? localStorage.setItem('waha_token', token) : localStorage.removeItem('waha_token'); },
  onChange(fn) { state.listeners.add(fn); },
  emit(ev) { state.listeners.forEach((f) => f(ev)); },
};

export async function api(path, { method = 'GET', body, pin, raw, cacheable = method === 'GET', form } = {}) {
  const headers = {};
  if (state.token) headers.Authorization = 'Bearer ' + state.token;
  if (pin) headers['X-PIN'] = pin;
  let payload;
  if (form) payload = form;
  else if (body !== undefined) { headers['Content-Type'] = 'application/json'; payload = JSON.stringify(body); }
  let res;
  try {
    res = await fetch(path, { method, headers, body: payload });
  } catch (e) {
    setOnline(false);
    if (cacheable) {
      const c = await cache.get(path);
      if (c) return Object.assign(structuredClone(c.data), { __offline: true, __cachedAt: c.at });
    }
    throw new ApiError('لا يوجد اتصال بالإنترنت', 0, 'offline');
  }
  setOnline(true);
  if (raw) {
    if (!res.ok) throw await toError(res);
    return res;
  }
  if (!res.ok) {
    const err = await toError(res);
    if (err.status === 401 && err.code === 'auth') { session.set(''); session.emit('logout'); }
    throw err;
  }
  const data = await res.json();
  if (cacheable) cache.put(path, data);
  return data;
}

async function toError(res) {
  let j = {};
  try { j = await res.json(); } catch (_) {}
  return new ApiError(j.error || `خطأ ${res.status}`, res.status, j.code, j.details);
}

function setOnline(v) {
  if (state.online !== v) { state.online = v; session.emit(v ? 'online' : 'offline'); }
}
export const isOnline = () => state.online;

// تسجيل عملية: يُرسل للخادم مباشرة، وعند انقطاع الإنترنت يُحفظ على الجهاز ويُزامَن لاحقاً بنفس المعرّف (لا تكرار).
const OP_PATHS = { 'transaction.create': '/api/transactions', 'stock.move': '/api/inventory/move', 'worker.entry': '/api/workers/entries' };
export async function submitOp(type, payload) {
  const client_uuid = payload.client_uuid || uuid();
  payload = { ...payload, client_uuid };
  try {
    return { ok: true, data: await api(OP_PATHS[type], { method: 'POST', body: payload, cacheable: false }) };
  } catch (e) {
    if (e.code === 'offline') {
      await outbox.add({ client_uuid, type, payload, created_at: new Date().toISOString(), status: 'pending' });
      session.emit('outbox');
      return { ok: true, queued: true };
    }
    throw e;
  }
}

let syncing = false;
export async function syncOutbox() {
  if (syncing || !state.token) return null;
  syncing = true; // قبل أي انتظار، حتى لا تبدأ مزامنتان معاً
  try {
    const ops = (await outbox.all()).filter((o) => o.status === 'pending');
    if (!ops.length) return null;
    const res = await api('/api/sync', { method: 'POST', body: { ops: ops.map(({ client_uuid, type, payload }) => ({ client_uuid, type, payload })) }, cacheable: false });
    let applied = 0, rejected = 0;
    for (const r of res.results) {
      const op = ops.find((o) => o.client_uuid === r.client_uuid);
      if (r.status === 'applied' || r.status === 'duplicate_ignored') { await outbox.remove(r.client_uuid); applied++; }
      else if (op) { op.status = 'rejected'; op.error = r.error; await outbox.add(op); rejected++; }
    }
    session.emit('outbox');
    return { applied, rejected };
  } catch (e) {
    return null;
  } finally { syncing = false; }
}

window.addEventListener('online', () => { setOnline(true); syncOutbox(); });
window.addEventListener('offline', () => setOnline(false));
setInterval(() => { if (navigator.onLine) syncOutbox(); }, 30000);
