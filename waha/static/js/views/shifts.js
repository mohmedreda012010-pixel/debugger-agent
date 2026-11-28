import { api } from '../api.js';
import { ctx } from '../app.js';
import { $, $$, bal, empty, esc, loading, modal, money, opts, SHIFT, toast, withPin } from '../ui.js';

export async function render(view) {
  const cs = ctx.meta.current_shift;
  view.innerHTML = `
    <div class="card">
      <div class="card-title">فتح / تعديل شفت</div>
      <form id="open-form" class="grid3">
        <label>التاريخ<input type="date" name="date" value="${esc(cs.date)}" required></label>
        <label>الشفت<select name="shift_type">${opts([{ code: 'day', name: SHIFT.day }, { code: 'night', name: SHIFT.night }], cs.type)}</select></label>
        <label>نقدية البداية في الدرج<input type="number" name="opening_cash" step="0.01" min="0" inputmode="decimal"></label>
        <label>وقت البداية<input type="time" name="start_time"></label>
        <label>وقت النهاية<input type="time" name="end_time"></label>
        <label>ملاحظات<input name="notes"></label>
        <div class="row-end span3"><button class="btn gold">حفظ الشفت</button></div>
      </form>
    </div>
    <div class="card"><div class="card-title">مقارنة شفت النهار بشفت الليل</div>
      <form id="cmp" class="inline"><input type="date" name="date" value="${esc(cs.date)}"><button class="btn ghost sm">عرض</button></form>
      <div id="cmp-res"></div></div>
    <div class="card"><div class="card-title">الشفتات السابقة</div><div id="shift-list">${loading()}</div></div>`;
  $('#open-form').onsubmit = async (e) => {
    e.preventDefault();
    const f = Object.fromEntries([...new FormData(e.target)].filter(([, v]) => v !== ''));
    try { await api('/api/shifts/open', { method: 'POST', body: f, cacheable: false }); toast('تم حفظ الشفت', 'success'); list(); }
    catch (ex) { toast(ex.message, 'error'); }
  };
  $('#cmp').onsubmit = (e) => { e.preventDefault(); compare(new FormData(e.target).get('date')); };
  compare(cs.date);
  list();

  async function compare(date) {
    const r = await api(`/api/reports/daily?date=${date}`);
    const col = (s) => s.exists ? `<div class="kv2"><span>الإيرادات</span><b>${money(s.summary.revenue)}</b><span>المصروفات</span><b>${money(s.summary.expenses)}</b>
        <span>المشتريات</span><b>${money(s.summary.purchases)}</b><span>إجمالي المنصرف</span><b>${money(s.summary.cash_out)}</b></div>${bal(s.summary.result)}
        <p class="small muted">${s.shift.status_name} · ${s.transactions.length} عملية</p>` : '<p class="muted">لا توجد عمليات</p>';
    $('#cmp-res').innerHTML = `<p>${esc(r.weekday)} ${esc(r.date)}</p><div class="grid two">
      <div class="sub-card"><b>${SHIFT.day}</b>${col(r.day)}</div><div class="sub-card"><b>${SHIFT.night}</b>${col(r.night)}</div></div>
      ${r.comparison ? `<p>الأعلى إيراداً: <b>${esc(r.comparison.higher_revenue)}</b> بفارق ${money(r.comparison.revenue_difference)}</p>` : ''}
      <p>إجمالي اليوم: ${bal(r.total.result)}</p>`;
  }

  async function list() {
    const shifts = await api('/api/shifts');
    $('#shift-list').innerHTML = shifts.length ? `<table class="tbl"><thead><tr><th>التاريخ</th><th>الشفت</th><th>الوقت</th><th>الحالة</th><th></th></tr></thead><tbody>
      ${shifts.map((s) => `<tr><td>${esc(s.shift_date)}</td><td>${SHIFT[s.shift_type]}</td><td>${esc(s.start_time || '')} - ${esc(s.end_time || '')}</td>
        <td><span class="pill ${s.status === 'open' ? 'green' : 'gray'}">${s.status === 'open' ? 'مفتوح' : 'مغلق'}</span></td>
        <td class="actions"><a class="btn ghost sm" href="#/reports/shift/${s.shift_date}/${s.shift_type}">التقرير</a>
        ${s.status === 'open' ? `<button class="btn gold sm" data-close-shift="${s.id}">إغلاق</button>` : `<button class="btn ghost sm" data-reopen="${s.id}">إعادة فتح</button>`}</td></tr>`).join('')}
      </tbody></table>` : empty('لا توجد شفتات بعد — تُنشأ تلقائياً مع أول عملية');
    $$('[data-close-shift]').forEach((b) => { b.onclick = () => closeShift(Number(b.dataset.closeShift)); });
    $$('[data-reopen]').forEach((b) => { b.onclick = async () => {
      try { const r = await withPin((pin) => api(`/api/shifts/${b.dataset.reopen}/reopen`, { method: 'POST', pin, cacheable: false })); if (r) { toast('تمت إعادة فتح الشفت', 'success'); list(); } }
      catch (e) { toast(e.message, 'error'); }
    }; });
  }

  async function closeShift(id) {
    const r = await api(`/api/reports/shift?shift_id=${id}`);
    const res = await modal(`<h3>إغلاق ${esc(r.shift.name)} ${esc(r.shift.shift_date)}</h3>
      <dl class="kv"><dt>نقدية البداية</dt><dd>${money(r.opening_cash)}</dd><dt>الإيرادات</dt><dd>${money(r.summary.revenue)}</dd>
      <dt>المنصرف النقدي</dt><dd>${money(r.summary.cash_out)}</dd><dt>توريد للخزنة</dt><dd>${money(r.summary.cash_drops)}</dd>
      <dt>النقدية المتوقعة في الدرج</dt><dd><b>${money(r.expected_cash)}</b></dd></dl>
      <form><label>النقدية الفعلية في الدرج (جرد الدرج)<input type="number" step="0.01" min="0" inputmode="decimal" name="counted"></label>
      <p id="diff"></p><label>ملاحظات<input name="notes"></label>
      <div class="row-end"><button type="button" class="btn ghost" data-close="x">رجوع</button><button class="btn gold">إغلاق الشفت</button></div></form>`, {
      onMount(el, close) {
        const inp = el.querySelector('[name=counted]');
        inp.oninput = () => {
          if (inp.value === '') { el.querySelector('#diff').textContent = ''; return; }
          const d = Math.round(Number(inp.value) * 100) - r.expected_cash;
          el.querySelector('#diff').innerHTML = d === 0 ? '✔ مطابق' : d > 0 ? `زيادة في الدرج: <b>${money(d)}</b>` : `<span class="bal bal-neg">عجز في الدرج: ${money(d)}</span>`;
        };
        el.querySelector('form').onsubmit = (e) => { e.preventDefault(); close({ counted_cash: inp.value === '' ? null : Number(inp.value), notes: el.querySelector('[name=notes]').value || null }); };
      },
    });
    if (!res) return;
    try { await api(`/api/shifts/${id}/close`, { method: 'POST', body: res, cacheable: false }); toast('تم إغلاق الشفت', 'success'); list(); }
    catch (e) { toast(e.message, 'error'); }
  }
}
