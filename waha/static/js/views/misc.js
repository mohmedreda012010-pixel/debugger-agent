import { api, outbox, session, syncOutbox } from '../api.js';
import { applyTheme, ctx, go, loadMeta } from '../app.js';
import { $, $$, confirmBox, download, empty, esc, loading, toast, withPin } from '../ui.js';

const LINK = { transaction: (r) => `#/tx/${r.id}`, worker: (r) => `#/worker/${r.id}`, inventory_item: (r) => `#/item/${r.id}`,
  shift: () => '#/shifts', department: (r) => `#/reports/department`, supplier: () => '#/reports/suppliers' };
const TYPE = { transaction: 'عملية', worker: 'عامل', inventory_item: 'صنف', shift: 'شفت', department: 'قسم', supplier: 'مورد' };

export async function renderSearch(view) {
  view.innerHTML = `<form class="card inline" id="sf"><input name="q" placeholder="اسم صنف، عامل، مورد، مبلغ، تاريخ (2026-11-26)، قسم، شفت…" autofocus>
    <button class="btn gold">بحث</button></form><div class="card" id="sr">${empty('اكتب كلمة للبحث — أو اسأل المساعد الذكي عن أي معلومة')}</div>`;
  const q = sessionStorage.getItem('waha_q');
  if (q) { $('#sf').q.value = q; run(q); }
  $('#sf').onsubmit = (e) => { e.preventDefault(); run(e.target.q.value); };
  async function run(text) {
    sessionStorage.setItem('waha_q', text);
    $('#sr').innerHTML = loading();
    const r = await api('/api/search?q=' + encodeURIComponent(text));
    $('#sr').innerHTML = r.results.length ? `<p class="muted small">${r.total} نتيجة</p><ul class="results">${r.results.map((x) => `<li><a href="${(LINK[x.type] || (() => '#'))(x)}">
      <span class="pill gray">${TYPE[x.type] || ''}</span> <b>${esc(x.title)}</b><small>${esc(x.subtitle || '')} · ${esc(x.why)}</small></a></li>`).join('')}</ul>` : empty('لا توجد نتائج');
  }
}

export async function renderAudit(view) {
  view.innerHTML = loading();
  const list = await api('/api/audit?limit=200');
  view.innerHTML = `<div class="card"><p class="muted small">كل عملية إنشاء أو تعديل أو إلغاء محفوظة هنا بصورة كاملة قبل وبعد. يمكن استرجاع أي تعديل أو إلغاء تم بالخطأ.</p>
    ${list.length ? `<table class="tbl"><thead><tr><th>#</th><th>الوقت</th><th>النوع</th><th>الإجراء</th><th>الوصف</th><th>المصدر</th><th></th></tr></thead><tbody>
    ${list.map((a) => `<tr><td>${a.id}</td><td class="small">${esc(a.created_at)}</td><td>${esc(a.entity_name)}</td><td>${esc(a.action_name)}</td>
      <td class="small">${a.entity === 'transaction' ? `<a href="#/tx/${a.entity_id}">#${a.entity_id}</a> ` : ''}${esc(a.summary || '')}</td><td class="small">${esc(a.source)}</td>
      <td>${a.restorable ? `<button class="btn ghost sm" data-r="${a.id}">↩️ استرجاع</button>` : a.reverted_by ? '<span class="pill gray">مسترجع</span>' : ''}</td></tr>`).join('')}</tbody></table>` : empty('السجل فارغ')}</div>`;
  $$('[data-r]', view).forEach((b) => { b.onclick = async () => {
    if (!(await confirmBox('استرجاع', 'إرجاع العملية لحالتها قبل هذا الإجراء؟', 'استرجاع'))) return;
    try { const r = await withPin((pin) => api(`/api/audit/${b.dataset.r}/restore`, { method: 'POST', pin, cacheable: false })); if (r) { toast('تم الاسترجاع', 'success'); renderAudit(view); } }
    catch (e) { toast(e.message, 'error', 6000); }
  }; });
}

export async function renderSettings(view) {
  const s = ctx.meta.settings;
  const ops = await outbox.all().catch(() => []);
  view.innerHTML = `
    <form class="card form" id="set-form"><div class="card-title">الإعدادات العامة</div><div class="grid3">
      <label>اسم المطعم<input name="restaurant_name" value="${esc(s.restaurant_name)}"></label>
      <label>اللون الأساسي<input type="color" name="theme_primary" value="${esc(s.theme_primary)}"></label>
      <label>اللون الذهبي<input type="color" name="theme_accent" value="${esc(s.theme_accent)}"></label>
      <label>بداية شفت النهار<input type="time" name="day_shift_start" value="${esc(s.day_shift_start)}"></label>
      <label>نهاية شفت النهار<input type="time" name="day_shift_end" value="${esc(s.day_shift_end)}"></label>
      <label>الاحتفاظ بالنسخ التلقائية (أيام)<input type="number" min="1" name="backup_keep_days" value="${esc(s.backup_keep_days)}"></label>
      <input type="hidden" name="night_shift_start"><input type="hidden" name="night_shift_end"></div>
      <div class="row-end"><button type="button" class="btn ghost" id="reset-theme">الألوان الافتراضية</button><button class="btn gold">حفظ</button></div></form>

    <div class="card"><div class="card-title">💾 النسخ الاحتياطي والاسترجاع</div>
      <p class="small muted">نسخة تلقائية مشفرة كل يوم على الخادم. يمكنك تنزيل نسخة والاحتفاظ بها، أو استرجاع أي نسخة (تُحفظ نسخة أمان من الوضع الحالي قبل الاسترجاع).</p>
      <div class="row-end"><label class="btn ghost">⬆️ استرجاع من ملف<input type="file" id="up-file" accept=".wbak" hidden></label><button class="btn gold" id="mk-backup">إنشاء نسخة الآن</button></div>
      <div id="bk-list">${loading()}</div></div>

    <div class="card"><div class="card-title">📡 عمليات محفوظة على الجهاز (بدون إنترنت)</div>
      ${ops.length ? `<table class="tbl"><tbody>${ops.map((o) => `<tr><td class="small">${esc(o.created_at.slice(0, 16).replace('T', ' '))}</td><td>${esc({ 'transaction.create': 'عملية مالية', 'stock.move': 'حركة مخزن', 'worker.entry': 'قيد عامل' }[o.type])}</td>
        <td>${o.status === 'rejected' ? `<span class="bal bal-neg">مرفوضة: ${esc(o.error)}</span>` : 'بانتظار المزامنة'}</td><td><button class="btn ghost sm" data-del="${esc(o.client_uuid)}">حذف</button></td></tr>`).join('')}</tbody></table>
        <div class="row-end"><button class="btn gold sm" id="sync-now">مزامنة الآن</button></div>` : '<p class="muted">لا توجد عمليات معلقة — كل البيانات متزامنة ✔</p>'}</div>

    <form class="card form" id="cred"><div class="card-title">🔐 كلمة المرور ورمز PIN</div><div class="grid3">
      <label>كلمة المرور الحالية<input type="password" name="old_password" required autocomplete="current-password"></label>
      <label>كلمة مرور جديدة (اختياري)<input type="password" name="new_password" minlength="8" autocomplete="new-password"></label>
      <label>رمز PIN جديد (اختياري)<input type="password" name="new_pin" inputmode="numeric" pattern="[0-9]{4,8}"></label></div>
      <div class="row-end"><button class="btn gold">تحديث</button></div></form>

    <div class="card"><div class="row-end"><a class="btn ghost" href="#/audit">🛡️ سجل المراجعة</a><button class="btn danger" id="logout">تسجيل الخروج</button></div></div>`;

  const sf = $('#set-form');
  sf.onsubmit = async (e) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(sf));
    f.night_shift_start = f.day_shift_end; f.night_shift_end = f.day_shift_start;
    try { const r = await withPin((pin) => api('/api/settings', { method: 'PUT', body: f, pin, cacheable: false })); if (r) { applyTheme(r); await loadMeta(); toast('تم الحفظ', 'success'); } }
    catch (ex) { toast(ex.message, 'error'); }
  };
  sf.theme_primary.oninput = sf.theme_accent.oninput = () => applyTheme({ theme_primary: sf.theme_primary.value, theme_accent: sf.theme_accent.value });
  $('#reset-theme').onclick = () => { sf.theme_primary.value = '#0b1a33'; sf.theme_accent.value = '#d4a843'; sf.theme_primary.oninput(); };

  const loadBk = async () => {
    const list = await api('/api/backups', { cacheable: false });
    $('#bk-list').innerHTML = list.length ? `<table class="tbl"><tbody>${list.map((b) => `<tr><td class="small">${esc(b.filename)}</td><td class="small">${(b.size_bytes / 1024).toFixed(0)} KB</td>
      <td class="actions"><button class="btn ghost sm" data-dl="${esc(b.filename)}">تنزيل</button><button class="btn ghost sm" data-rs="${esc(b.filename)}">استرجاع</button></td></tr>`).join('')}</tbody></table>` : empty('لا توجد نسخ بعد');
    $$('[data-dl]').forEach((b) => { b.onclick = async () => {
      try { const res = await withPin((pin) => api(`/api/backups/${b.dataset.dl}/download`, { raw: true, pin })); if (res) download(await res.blob(), b.dataset.dl); } catch (e) { toast(e.message, 'error'); }
    }; });
    $$('[data-rs]').forEach((b) => { b.onclick = async () => {
      if (!(await confirmBox('استرجاع نسخة احتياطية', 'سيتم استبدال كل البيانات الحالية بالنسخة المختارة. سيتم حفظ نسخة أمان من الوضع الحالي أولاً.', 'استرجاع', true))) return;
      try { const r = await withPin((pin) => api(`/api/backups/${b.dataset.rs}/restore`, { method: 'POST', pin, cacheable: false })); if (r) { toast('تم الاسترجاع', 'success'); await loadMeta(); loadBk(); } } catch (e) { toast(e.message, 'error'); }
    }; });
  };
  loadBk().catch((e) => { $('#bk-list').innerHTML = `<p class="err">${esc(e.message)}</p>`; });
  $('#mk-backup').onclick = async () => {
    try { const r = await withPin((pin) => api('/api/backups', { method: 'POST', pin, cacheable: false })); if (r) { toast('تم إنشاء النسخة', 'success'); loadBk(); } } catch (e) { toast(e.message, 'error'); }
  };
  $('#up-file').onchange = async (e) => {
    const file = e.target.files[0]; if (!file) return;
    if (!(await confirmBox('استرجاع من ملف', `استبدال كل البيانات بمحتوى ${file.name}؟`, 'استرجاع', true))) return;
    const fd = new FormData(); fd.append('file', file);
    try { const r = await withPin((pin) => api('/api/backups/upload-restore', { method: 'POST', form: fd, pin, cacheable: false })); if (r) { toast('تم الاسترجاع', 'success'); await loadMeta(); loadBk(); } } catch (ex) { toast(ex.message, 'error'); }
  };
  $$('[data-del]').forEach((b) => { b.onclick = async () => {
    if (!(await confirmBox('حذف', 'حذف هذه العملية من الجهاز نهائياً (لم تصل للخادم)؟', 'حذف', true))) return;
    await outbox.remove(b.dataset.del); session.emit('outbox'); renderSettings(view);
  }; });
  const sn = $('#sync-now');
  if (sn) sn.onclick = async () => { const r = await syncOutbox(); toast(r ? `تمت مزامنة ${r.applied}، مرفوض ${r.rejected}` : 'لا يوجد اتصال', r ? 'success' : 'error'); renderSettings(view); };
  $('#cred').onsubmit = async (e) => {
    e.preventDefault();
    const f = Object.fromEntries([...new FormData(e.target)].filter(([, v]) => v));
    try { const r = await withPin((pin) => api('/api/credentials', { method: 'POST', body: f, pin, cacheable: false })); if (r) { toast('تم التحديث', 'success'); e.target.reset(); } } catch (ex) { toast(ex.message, 'error'); }
  };
  $('#logout').onclick = async () => {
    try { await api('/api/logout', { method: 'POST', cacheable: false }); } catch (_) {}
    session.set(''); ctx.meta = null; go('chat'); location.reload();
  };
}
