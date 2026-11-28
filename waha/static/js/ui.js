// أدوات الواجهة: التنسيق، الرسائل، النوافذ، طلب رمز PIN.
import { api } from './api.js';

export const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

// عرض المبلغ بدون إشارة موجب أو سالب
export function money(cents) {
  const v = Math.abs(Number(cents || 0)) / 100;
  return v.toLocaleString('en-US', { maximumFractionDigits: 2 }) + ' ج';
}
export const qty = (q) => (q === null || q === undefined || q === '' ? '' : Number(q).toLocaleString('en-US', { maximumFractionDigits: 3 }));
export const bal = (b) => (b ? `<span class="bal bal-${b.label === 'عجز' || b.label === 'صافي عجز نقدي' || b.label === 'عليه للمطعم' || b.label === 'عجز في الدرج' || b.label === 'صافي مصروف' ? 'neg' : b.amount ? 'pos' : 'zero'}">${esc(b.text)}</span>` : '');
export const SHIFT = { day: 'شفت النهار', night: 'شفت الليل' };

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

export function toast(msg, type = 'info', ms = 3500) {
  const box = $('#toasts');
  const el = document.createElement('div');
  el.className = `toast toast-${type}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.classList.add('hide'), ms);
  setTimeout(() => el.remove(), ms + 400);
}

export function modal(html, { onMount, wide } = {}) {
  return new Promise((resolve) => {
    const wrap = document.createElement('div');
    wrap.className = 'modal-wrap';
    wrap.innerHTML = `<div class="modal ${wide ? 'wide' : ''}" role="dialog" aria-modal="true">${html}</div>`;
    document.body.appendChild(wrap);
    const close = (v) => { wrap.remove(); resolve(v); };
    wrap.addEventListener('click', (e) => {
      if (e.target === wrap) close(null);
      const b = e.target.closest('[data-close]');
      if (b) close(b.dataset.close === 'ok' ? true : null);
    });
    onMount && onMount(wrap.firstElementChild, close);
    const f = wrap.querySelector('input,textarea,select');
    f && setTimeout(() => f.focus(), 50);
  });
}

export function confirmBox(title, text, okLabel = 'تأكيد', danger = false) {
  return modal(`<h3>${esc(title)}</h3><p>${esc(text)}</p>
    <div class="row-end"><button class="btn ghost" data-close="cancel">رجوع</button>
    <button class="btn ${danger ? 'danger' : 'gold'}" data-close="ok">${esc(okLabel)}</button></div>`);
}

// يطلب رمز PIN ويتحقق منه على الخادم. يعيد الرمز أو null.
export function askPin(reason = 'هذه العملية محمية. أدخل رمز PIN') {
  return modal(`<h3>🔒 رمز PIN</h3><p>${esc(reason)}</p>
    <form class="pin-form"><input type="password" inputmode="numeric" pattern="[0-9]*" maxlength="8" autocomplete="off" class="pin-input" required>
    <p class="err" hidden></p>
    <div class="row-end"><button type="button" class="btn ghost" data-close="cancel">إلغاء</button><button class="btn gold">تأكيد</button></div></form>`, {
    onMount(el, close) {
      el.querySelector('form').addEventListener('submit', async (e) => {
        e.preventDefault();
        const pin = el.querySelector('input').value.trim();
        try {
          await api('/api/pin/verify', { method: 'POST', body: { pin }, cacheable: false });
          close(pin);
        } catch (err) {
          const p = el.querySelector('.err'); p.hidden = false; p.textContent = err.message;
        }
      });
    },
  });
}

// ينفذ طلباً محمياً: يحاول أولاً (قد تكون نافذة PIN مفتوحة)، وإن طُلب PIN يسأل المالك ثم يعيد المحاولة.
export async function withPin(fn) {
  try { return await fn(undefined); } catch (e) {
    if (e.code !== 'pin_required') throw e;
    const pin = await askPin();
    if (!pin) return null;
    return fn(pin);
  }
}

export function opts(list, sel, valueKey = 'code', labelKey = 'name') {
  return list.map((x) => `<option value="${esc(x[valueKey])}" ${String(x[valueKey]) === String(sel) ? 'selected' : ''}>${esc(x[labelKey])}</option>`).join('');
}

export function download(blob, filename) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}

export function empty(text) { return `<div class="empty">${esc(text)}</div>`; }
export function loading() { return '<div class="loading"><span class="spinner"></span> جارِ التحميل…</div>'; }
