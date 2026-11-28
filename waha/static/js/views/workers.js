import { api, submitOp } from '../api.js';
import { ctx, loadMeta } from '../app.js';
import { $, $$, bal, confirmBox, empty, esc, loading, modal, money, opts, qty, toast, withPin } from '../ui.js';

const CASH = new Set(['advance', 'payment']);
const DAYS = new Set(['attendance', 'absence', 'leave', 'unpaid_leave']);

export async function render(view) {
  view.innerHTML = loading();
  const ws = await api('/api/workers');
  const totalDue = ws.reduce((a, w) => a + Math.max(w.balance.net, 0), 0);
  view.innerHTML = `
    <div class="row-end"><button class="btn ghost" id="att-all">✅ تسجيل حضور جماعي</button><button class="btn gold" id="add-w">＋ عامل جديد</button></div>
    <div class="card"><div class="kv2"><span>عدد العمال</span><b>${ws.length}</b><span>إجمالي المستحق للعمال</span><b>${money(totalDue)}</b>
      <span>إجمالي السلف المفتوحة</span><b>${money(ws.reduce((a, w) => a + w.balance.open_advances, 0))}</b></div></div>
    <div class="grid cards">${ws.length ? ws.map((w) => `<a class="card worker-card" href="#/worker/${w.id}">
      <b>${esc(w.name)}</b><small class="muted">${esc(w.salary_type_name)} — ${money(w.salary_amount)}</small>
      <div class="kv2 small"><span>حضور</span><b>${qty(w.balance.attendance_days)}</b><span>غياب</span><b>${qty(w.balance.absence_days)}</b>
      <span>سلف مفتوحة</span><b>${money(w.balance.open_advances)}</b></div>${bal(w.balance.balance)}</a>`).join('') : empty('لا يوجد عمال — أضف أول عامل')}</div>`;
  $('#add-w').onclick = () => workerForm().then((ok) => ok && render(view));
  $('#att-all').onclick = async () => {
    if (!ws.length) return;
    const res = await modal(`<h3>حضور جماعي</h3><form><label>التاريخ<input type="date" name="date" value="${esc(ctx.meta.today)}"></label>
      ${ws.map((w) => `<label class="check"><input type="checkbox" name="w" value="${esc(w.name)}" checked> ${esc(w.name)}</label>`).join('')}
      <div class="row-end"><button type="button" class="btn ghost" data-close="x">رجوع</button><button class="btn gold">تسجيل</button></div></form>`, {
      onMount(el, close) { el.querySelector('form').onsubmit = (e) => { e.preventDefault(); const fd = new FormData(e.target); close({ date: fd.get('date'), names: fd.getAll('w') }); }; },
    });
    if (!res) return;
    let ok = 0; const errs = [];
    for (const n of res.names) {
      try { await submitOp('worker.entry', { worker: n, type: 'attendance', date: res.date }); ok++; } catch (e) { errs.push(e.message); }
    }
    toast(`تم تسجيل حضور ${ok} عامل` + (errs.length ? ` — ${errs.length} لم يُسجل: ${errs[0]}` : ''), errs.length ? 'warn' : 'success', 6000);
    render(view);
  };
}

async function workerForm(w) {
  const res = await modal(`<h3>${w ? 'تعديل بيانات ' + esc(w.name) : 'عامل جديد'}</h3><form class="grid2">
    <label>الاسم<input name="name" value="${esc(w?.name || '')}" required></label><label>رقم الهاتف (اختياري — يُحفظ مشفراً)<input name="phone" inputmode="tel" value="${esc(w?.phone || '')}"></label>
    <label>نوع الراتب<select name="salary_type">${opts([{ code: 'daily', name: 'يومي' }, { code: 'monthly', name: 'شهري' }], w?.salary_type || 'daily')}</select></label>
    <label>قيمة الراتب (جنيه)<input name="salary_amount" type="number" step="0.01" min="0" value="${w ? w.salary_amount / 100 : ''}" required></label>
    <label>تاريخ بدء العمل<input type="date" name="start_date" value="${esc(w?.start_date || ctx.meta.today)}"></label>
    <label>ملاحظات<input name="notes" value="${esc(w?.notes || '')}"></label>
    ${w ? `<label class="check"><input type="checkbox" name="active" ${w.active ? 'checked' : ''}> نشط</label>` : ''}
    <div class="row-end span2"><button type="button" class="btn ghost" data-close="x">رجوع</button><button class="btn gold">حفظ</button></div></form>`, {
    onMount(el, close) { el.querySelector('form').onsubmit = (e) => { e.preventDefault(); const f = Object.fromEntries(new FormData(e.target)); if (w) f.active = !!f.active; close(f); }; },
  });
  if (!res) return false;
  try {
    if (w) {
      const r = await withPin((pin) => api(`/api/workers/${w.id}`, { method: 'PUT', body: { ...res, version: w.version }, pin, cacheable: false }));
      if (!r) return false;
    } else await api('/api/workers', { method: 'POST', body: res, cacheable: false });
    toast('تم الحفظ', 'success'); loadMeta(); return true;
  } catch (e) { toast(e.message, 'error'); return false; }
}

export async function renderWorker(view, id) {
  view.innerHTML = loading();
  const w = await api(`/api/workers/${id}`);
  const b = w.balance;
  const types = ctx.meta.worker_entry_types;
  view.innerHTML = `
    <div class="card"><div class="card-title">${esc(w.name)} <span class="pill ${w.active ? 'green' : 'gray'}">${w.active ? 'نشط' : 'متوقف'}</span></div>
      <div class="kv2"><span>نوع الراتب</span><b>${esc(w.salary_type_name)}</b><span>الراتب</span><b>${money(w.salary_amount)}</b>
      <span>الهاتف</span><b>${esc(w.phone || '—')}</b><span>تاريخ البدء</span><b>${esc(w.start_date)}</b></div>
      <div class="row-end"><button class="btn ghost sm" id="edit-w">✏️ تعديل</button></div></div>
    <div class="card"><div class="card-title">الحساب حتى اليوم</div>
      <div class="kv2"><span>أيام الحضور</span><b>${qty(b.attendance_days)}</b><span>أيام الغياب</span><b>${qty(b.absence_days)}</b>
      <span>إجازات مدفوعة</span><b>${qty(b.leave_days)}</b><span>إجازات بدون أجر</span><b>${qty(b.unpaid_leave_days)}</b>
      <span>المستحق من العمل</span><b>${money(b.earned)}</b><span>المكافآت</span><b>${money(b.bonuses)}</b>
      <span>الخصومات</span><b>${money(b.deductions)}</b><span>السلف</span><b>${money(b.advances)}</b>
      <span>المدفوع</span><b>${money(b.paid)}</b><span>سلف مفتوحة</span><b>${money(b.open_advances)}</b></div>
      <div class="big-bal">${bal(b.balance)}</div></div>
    <form class="card form" id="entry"><div class="card-title">تسجيل قيد</div><div class="grid3">
      <label>النوع<select name="type" id="e-type">${Object.entries(types).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('')}</select></label>
      <label>التاريخ<input type="date" name="date" value="${esc(ctx.meta.today)}"></label>
      <label data-k="days">عدد الأيام<input name="days" type="number" step="0.5" min="0.5" value="1"></label>
      <label data-k="amount">المبلغ (جنيه)<input name="amount" type="number" step="0.01" min="0"></label>
      <label data-k="cash">الشفت<select name="shift_type">${opts([{ code: 'day', name: 'شفت النهار' }, { code: 'night', name: 'شفت الليل' }], ctx.meta.current_shift.type)}</select></label>
      <label>ملاحظة<input name="note"></label></div>
      <p class="small muted" id="e-hint"></p>
      <div class="row-end"><button class="btn gold">تسجيل</button></div></form>
    <div class="card"><div class="card-title">سجل القيود</div>
      ${w.entries.length ? `<table class="tbl"><thead><tr><th>التاريخ</th><th>النوع</th><th>الأيام / المبلغ</th><th>ملاحظة</th><th></th></tr></thead><tbody>
      ${w.entries.map((e) => `<tr class="${e.status === 'void' ? 'void' : ''}"><td>${esc(e.entry_date)}</td><td>${esc(e.type_name)}</td>
        <td>${e.amount ? money(e.amount) : qty(e.days) + ' يوم'}</td><td class="small">${esc(e.note || '')}${e.transaction_id ? ` <a href="#/tx/${e.transaction_id}">#${e.transaction_id}</a>` : ''}</td>
        <td>${e.status === 'active' ? `<button class="btn ghost sm" data-void="${e.id}">إلغاء</button>` : '<span class="pill gray">ملغى</span>'}</td></tr>`).join('')}</tbody></table>` : empty('لا توجد قيود')}</div>`;
  const sync = () => {
    const t = $('#e-type').value;
    $('[data-k=days]').hidden = !DAYS.has(t);
    $('[data-k=amount]').hidden = DAYS.has(t);
    $('[data-k=cash]').hidden = !CASH.has(t);
    $('#e-hint').textContent = CASH.has(t) ? 'يُسجل تلقائياً كمبلغ نقدي خارج من قسم العمال (مرة واحدة فقط) ويُخصم من رصيد العامل.' : '';
  };
  $('#e-type').onchange = sync; sync();
  $('#edit-w').onclick = () => workerForm(w).then((ok) => ok && renderWorker(view, id));
  $('#entry').onsubmit = async (ev) => {
    ev.preventDefault();
    const f = Object.fromEntries(new FormData(ev.target));
    const body = { worker: w.id, type: f.type, date: f.date, note: f.note || null };
    if (DAYS.has(f.type)) body.days = Number(f.days || 1); else body.amount = Number(f.amount);
    if (CASH.has(f.type)) body.shift_type = f.shift_type;
    const send = async (extra = {}) => {
      try {
        const r = await submitOp('worker.entry', { ...body, ...extra });
        toast(r.queued ? 'تم الحفظ على الجهاز — سيُزامَن لاحقاً' : 'تم التسجيل', r.queued ? 'warn' : 'success');
        renderWorker(view, id);
      } catch (e) {
        if (e.code === 'duplicate' && CASH.has(f.type) && await confirmBox('تكرار محتمل', e.message + ' هل هي عملية جديدة؟', 'نعم، جديدة')) return send({ allow_duplicate: true });
        toast(e.message, 'error', 6000);
      }
    };
    send();
  };
  $$('[data-void]', view).forEach((btn) => { btn.onclick = async () => {
    if (!(await confirmBox('إلغاء القيد', 'سيتم إلغاء القيد (والمبلغ النقدي المرتبط إن وجد). يمكن استرجاعه من سجل المراجعة.', 'إلغاء القيد', true))) return;
    try { const r = await withPin((pin) => api(`/api/workers/entries/${btn.dataset.void}/void`, { method: 'POST', body: { reason: 'إلغاء من ملف العامل' }, pin, cacheable: false })); if (r) renderWorker(view, id); }
    catch (e) { toast(e.message, 'error'); }
  }; });
}
