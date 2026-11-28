import { api } from '../api.js';
import { ctx } from '../app.js';
import { $, bal, download, empty, esc, loading, money, opts, qty, SHIFT, toast } from '../ui.js';

const TYPES = [
  ['daily', 'تقرير يومي'], ['week', 'تقرير أسبوعي'], ['month', 'تقرير شهري'], ['year', 'تقرير سنوي'], ['shift', 'تقرير شفت'],
  ['department', 'تقرير قسم'], ['items', 'تفصيلي بالأصناف'], ['workers', 'تقرير العمال'], ['inventory', 'تقرير المخازن'],
  ['suppliers', 'تقرير الموردين'], ['expenses', 'تقرير المصروفات'], ['revenue', 'تقرير الإيرادات'], ['compare', 'مقارنة فترات'], ['custom', 'فترة مخصصة'],
];
const RANGE = new Set(['items', 'workers', 'suppliers', 'expenses', 'revenue', 'department', 'custom']);
const SHARE_TEXT = new Set(['daily', 'week', 'month', 'year', 'custom']);

export async function render(view, kind, a, b) {
  const m = ctx.meta;
  kind = kind || sessionStorage.getItem('waha_rep') || 'daily';
  const today = m.today;
  const monthStart = today.slice(0, 8) + '01';
  view.innerHTML = `
    <form class="card filters no-print" id="rep-form">
      <label>نوع التقرير<select name="kind" id="rep-kind">${TYPES.map(([k, n]) => `<option value="${k}" ${k === kind ? 'selected' : ''}>${n}</option>`).join('')}</select></label>
      <label data-show="daily week month year shift">التاريخ<input type="date" name="date" value="${esc(kind === 'shift' && a ? a : today)}"></label>
      <label data-show="items workers suppliers expenses revenue department custom">من<input type="date" name="date_from" value="${monthStart}"></label>
      <label data-show="items workers suppliers expenses revenue department custom">إلى<input type="date" name="date_to" value="${today}"></label>
      <label data-show="shift week month year custom department expenses revenue items">الشفت<select name="shift_type"><option value="">الكل</option>${opts([{ code: 'day', name: SHIFT.day }, { code: 'night', name: SHIFT.night }], kind === 'shift' ? (b || 'day') : '')}</select></label>
      <label data-show="department week month year custom expenses revenue items">القسم<select name="department"><option value="">كل الأقسام</option>${opts(m.departments, kind === 'department' ? 'kitchen' : '')}</select></label>
      <label data-show="items">اسم الصنف<input name="item"></label>
      <label data-show="compare">الفترة الأولى من<input type="date" name="a_from"></label><label data-show="compare">إلى<input type="date" name="a_to"></label>
      <label data-show="compare">الفترة الثانية من<input type="date" name="b_from" value="${monthStart}"></label><label data-show="compare">إلى<input type="date" name="b_to" value="${today}"></label>
      <button class="btn gold">عرض التقرير</button>
    </form>
    <div class="row-end no-print" id="rep-actions" hidden>
      <button class="btn ghost" id="x-excel">📗 تصدير Excel</button>
      <button class="btn ghost" id="x-print">🖨️ طباعة / حفظ PDF</button>
      <button class="btn ghost" id="x-wa">🟢 مشاركة واتساب</button>
    </div>
    <div id="rep-out" class="report"></div>`;
  const form = $('#rep-form');
  const syncFields = () => {
    const k = $('#rep-kind').value;
    form.querySelectorAll('[data-show]').forEach((el) => { el.hidden = !el.dataset.show.split(' ').includes(k); });
  };
  // افتراضي للمقارنة: الشهر السابق مقابل الحالي
  const d = new Date(monthStart); d.setMonth(d.getMonth() - 1);
  const prevStart = d.toISOString().slice(0, 10);
  const prevEnd = new Date(new Date(monthStart) - 86400000).toISOString().slice(0, 10);
  form.a_from.value = prevStart; form.a_to.value = prevEnd;
  $('#rep-kind').onchange = syncFields; syncFields();
  form.onsubmit = (e) => { e.preventDefault(); run(); };

  const params = () => {
    const k = $('#rep-kind').value;
    const p = new URLSearchParams();
    form.querySelectorAll('[name]').forEach((el) => {
      if (el.name === 'kind' || el.closest('[data-show]')?.hidden || el.value === '') return;
      p.set(el.name, el.value);
    });
    if (k === 'department' && !p.get('department')) p.set('department', 'kitchen');
    return [k, p];
  };

  async function run() {
    const [k, p] = params();
    sessionStorage.setItem('waha_rep', k);
    const out = $('#rep-out');
    out.innerHTML = loading();
    try {
      const r = await api(`/api/reports/${k}?${p}`);
      out.innerHTML = header(k, r) + (RENDER[k] || RENDER.period)(r);
      $('#rep-actions').hidden = false;
      $('#x-wa').hidden = !SHARE_TEXT.has(k);
    } catch (e) { out.innerHTML = `<div class="card error-card">${esc(e.message)}</div>`; $('#rep-actions').hidden = true; }
  }
  $('#x-excel').onclick = async () => {
    const [k, p] = params();
    try {
      const res = await api(`/api/reports/${k}/excel?${p}`, { raw: true });
      const blob = await res.blob();
      const name = `waha-${k}-${p.get('date') || p.get('date_from') || today}.xlsx`;
      download(blob, name);
    } catch (e) { toast(e.message, 'error'); }
  };
  $('#x-print').onclick = () => window.print();
  $('#x-wa').onclick = async () => {
    const [k, p] = params();
    try {
      const { text } = await api(`/api/reports/${k}/text?${p}`, { cacheable: false });
      if (navigator.share && matchMedia('(pointer:coarse)').matches) {
        try { await navigator.share({ text }); return; } catch (_) { /* fallback */ }
      }
      window.open('https://wa.me/?text=' + encodeURIComponent(text), '_blank', 'noopener');
    } catch (e) { toast(e.message, 'error'); }
  };
  run();
}

function header(k, r) {
  const name = ctx.meta.settings.restaurant_name || 'واحة العرب';
  const t = TYPES.find(([x]) => x === k)?.[1] || '';
  const per = r.period ? `${r.period.from} إلى ${r.period.to}` : r.summary?.period ? `${r.summary.period.from} إلى ${r.summary.period.to}` : r.date ? `${r.weekday} ${r.date}` : '';
  return `<div class="rep-head"><img src="/static/icons/icon.svg" alt=""><div><b>${esc(name)}</b><span>${esc(t)} ${esc(per)}</span></div></div>`;
}

function summaryBlock(s) {
  return `<div class="card"><div class="kv2">
    <span>الإيرادات</span><b class="gold-t">${money(s.revenue)}</b><span>المصروفات النقدية</span><b>${money(s.expenses)}</b>
    <span>المشتريات والتوريدات</span><b>${money(s.purchases)}</b><span>منها آجل للموردين</span><b>${money(s.supplier_credit)}</b>
    <span>السلف</span><b>${money(s.advances)}</b><span>الرواتب</span><b>${money(s.salaries)}</b>
    <span>توريد نقدية للخزنة</span><b>${money(s.cash_drops)}</b><span>إجمالي المنصرف النقدي</span><b>${money(s.cash_out)}</b>
    <span>استهلاك داخلي من المخزن (غير نقدي)</span><b>${money(s.internal_consumption_value)}</b><span>عدد العمليات</span><b>${s.transactions_count}</b>
  </div><div class="big-bal">${bal(s.result)}</div></div>
  <div class="card"><div class="card-title">حساب كل قسم</div><table class="tbl"><thead><tr><th>القسم</th><th>الإيرادات</th><th>المصروفات</th><th>المشتريات</th><th>للعمال</th><th>إجمالي المنصرف</th><th>النتيجة</th></tr></thead><tbody>
    ${s.departments.map((d) => `<tr><td>${esc(d.name)}</td><td>${money(d.revenue)}</td><td>${money(d.expense)}</td><td>${money(d.purchases)}</td><td>${money(d.workers_paid)}</td><td>${money(d.cash_out)}</td><td>${bal(d.result)}</td></tr>`).join('') || '<tr><td colspan="7">لا توجد عمليات</td></tr>'}
  </tbody></table></div>
  ${s.shifts.length ? `<div class="card"><div class="card-title">حسب الشفت</div><table class="tbl"><tbody>${s.shifts.map((x) => `<tr><td>${esc(x.name)}</td><td>إيراد ${money(x.revenue)}</td><td>منصرف ${money(x.cash_out)}</td><td>${bal(x.result)}</td></tr>`).join('')}</tbody></table></div>` : ''}`;
}

function itemsBlock(items, title = 'تفاصيل الأصناف') {
  return `<div class="card"><div class="card-title">${title}</div>${items?.length ? `<table class="tbl"><thead><tr><th>الصنف</th><th>القسم</th><th>الكمية</th><th>عدد المرات</th><th>الإجمالي</th></tr></thead><tbody>
    ${items.map((i) => `<tr><td>${esc(i.name)}</td><td>${esc(i.department)}</td><td>${i.quantity ? qty(i.quantity) + ' ' + esc(i.unit || '') : '—'}</td><td>${i.times}</td><td>${money(i.total)}</td></tr>`).join('')}
    </tbody></table>` : empty('لا توجد أصناف')}</div>`;
}

function txTable(list) {
  return list?.length ? `<table class="tbl"><thead><tr><th>#</th><th>القسم</th><th>النوع</th><th>الأصناف / البيان</th><th>المبلغ</th></tr></thead><tbody>
    ${list.map((t) => `<tr><td><a href="#/tx/${t.id}">${t.id}</a></td><td>${esc(t.department_name)}</td><td>${esc(t.kind_name)}</td>
    <td class="small">${t.items.map((i) => `${esc(i.name)} ${money(i.total)}`).join('، ') || esc(t.description || '')}</td><td>${money(t.total)}</td></tr>`).join('')}</tbody></table>` : empty('لا توجد عمليات');
}

function shiftBlock(s) {
  if (!s.exists) return empty('لا توجد عمليات مسجلة في هذا الشفت');
  return `<div class="card"><div class="card-title">${esc(s.shift.name)} — ${esc(s.shift.weekday)} ${esc(s.shift.shift_date)} <span class="pill ${s.shift.status === 'open' ? 'green' : 'gray'}">${esc(s.shift.status_name)}</span></div>
    <div class="kv2"><span>الوقت</span><b>${esc(s.shift.start_time || '')} - ${esc(s.shift.end_time || '')}</b><span>نقدية البداية</span><b>${money(s.opening_cash)}</b>
    <span>النقدية المتوقعة</span><b>${money(s.expected_cash)}</b><span>النقدية الفعلية</span><b>${s.counted_cash === null ? 'لم تُجرد' : money(s.counted_cash)}</b></div>
    ${s.cash_difference ? `<p>فرق الدرج: ${bal(s.cash_difference)}</p>` : ''}${s.shift.notes ? `<p>ملاحظات: ${esc(s.shift.notes)}</p>` : ''}</div>
    ${summaryBlock(s.summary)}<div class="card"><div class="card-title">العمليات</div>${txTable(s.transactions)}</div>${itemsBlock(s.items)}`;
}

const RENDER = {
  daily: (r) => `${summaryBlock(r.total)}
    ${r.comparison ? `<div class="card"><div class="card-title">مقارنة الشفتين</div><p>الأعلى إيراداً: <b>${esc(r.comparison.higher_revenue)}</b> بفارق ${money(r.comparison.revenue_difference)}</p></div>` : ''}
    <h3>${SHIFT.day}</h3>${shiftBlock(r.day)}<h3>${SHIFT.night}</h3>${shiftBlock(r.night)}`,
  shift: (r) => shiftBlock(r),
  period: (r) => `${summaryBlock(r.summary)}
    <div class="card"><div class="card-title">تفصيل يومي</div>${r.daily.length ? `<table class="tbl"><thead><tr><th>التاريخ</th><th>اليوم</th><th>الإيرادات</th><th>المنصرف</th><th>النتيجة</th></tr></thead><tbody>
      ${r.daily.map((d) => `<tr><td>${esc(d.date)}</td><td>${esc(d.weekday)}</td><td>${money(d.revenue)}</td><td>${money(d.cash_out)}</td><td>${d.net >= 0 ? 'فائض' : 'عجز'} ${money(d.net)}</td></tr>`).join('')}</tbody></table>` : empty('لا توجد بيانات')}</div>
    ${itemsBlock(r.items)}`,
  items: (r) => itemsBlock(r.items),
  workers: (r) => `<div class="card"><table class="tbl"><thead><tr><th>العامل</th><th>حضور</th><th>غياب</th><th>إجازات</th><th>المستحق</th><th>مكافآت</th><th>خصومات</th><th>سلف</th><th>مدفوع</th><th>الرصيد</th></tr></thead><tbody>
    ${r.workers.map((w) => `<tr><td>${esc(w.name)}</td><td>${qty(w.attendance_days)}</td><td>${qty(w.absence_days)}</td><td>${qty(w.leave_days + w.unpaid_leave_days)}</td><td>${money(w.earned)}</td>
    <td>${money(w.bonuses)}</td><td>${money(w.deductions)}</td><td>${money(w.advances)}</td><td>${money(w.paid)}</td><td>${bal(w.balance)}</td></tr>`).join('')}
    <tr class="total"><td>الإجمالي</td><td></td><td></td><td></td><td>${money(r.totals.earned)}</td><td>${money(r.totals.bonuses)}</td><td>${money(r.totals.deductions)}</td><td>${money(r.totals.advances)}</td><td>${money(r.totals.paid)}</td><td></td></tr></tbody></table></div>`,
  inventory: (r) => `<div class="card"><div class="kv2"><span>قيمة المخزون</span><b>${money(r.valuation.total_value)}</b><span>الأصناف الناقصة</span><b>${r.valuation.low_items.length}</b></div>
    <table class="tbl"><thead><tr><th>الكود</th><th>الصنف</th><th>الكمية</th><th>الحد الأدنى</th><th>سعر الشراء</th><th>القيمة</th><th>الحالة</th></tr></thead><tbody>
    ${r.items.map((i) => `<tr class="${i.low ? 'low' : ''}"><td>${esc(i.code)}</td><td>${esc(i.name)}</td><td>${qty(i.total_quantity)} ${esc(i.unit)}</td><td>${qty(i.min_quantity)}</td><td>${money(i.purchase_price)}</td><td>${money(i.stock_value)}</td><td>${i.low ? 'ناقص' : 'متوفر'}</td></tr>`).join('')}</tbody></table></div>`,
  suppliers: (r) => `<div class="card">${r.suppliers.length ? `<table class="tbl"><thead><tr><th>المورد</th><th>عدد العمليات</th><th>الإجمالي</th><th>المدفوع</th><th>الآجل</th></tr></thead><tbody>
    ${r.suppliers.map((s) => `<tr><td>${esc(s.name)}</td><td>${s.n}</td><td>${money(s.total)}</td><td>${money(s.paid)}</td><td>${money(s.credit)}</td></tr>`).join('')}</tbody></table>` : empty('لا توجد عمليات مع موردين')}</div>`,
  expenses: (r) => `<div class="card"><div class="kv2"><span>إجمالي المنصرف</span><b>${money(r.total_paid)}</b></div>
    <table class="tbl"><thead><tr><th>#</th><th>التاريخ</th><th>الشفت</th><th>القسم</th><th>النوع</th><th>المبلغ</th><th>البيان</th></tr></thead><tbody>
    ${r.transactions.map((t) => `<tr><td><a href="#/tx/${t.id}">${t.id}</a></td><td>${esc(t.txn_date)}</td><td>${esc(t.shift_name)}</td><td>${esc(t.department)}</td><td>${esc(t.kind_name)}</td><td>${money(t.paid_amount)}</td><td>${esc(t.description || '')}</td></tr>`).join('')}</tbody></table></div>${itemsBlock(r.items)}`,
  revenue: (r) => `<div class="card"><div class="kv2"><span>إجمالي الإيرادات</span><b class="gold-t">${money(r.total)}</b></div>
    <table class="tbl"><thead><tr><th>#</th><th>التاريخ</th><th>الشفت</th><th>القسم</th><th>المبلغ</th><th>البيان</th></tr></thead><tbody>
    ${r.transactions.map((t) => `<tr><td><a href="#/tx/${t.id}">${t.id}</a></td><td>${esc(t.txn_date)}</td><td>${esc(t.shift_name)}</td><td>${esc(t.department)}</td><td>${money(t.total)}</td><td>${esc(t.description || '')}</td></tr>`).join('')}</tbody></table></div>`,
  compare: (r) => `<div class="card"><p>الفترة الأولى: ${esc(r.first.from)} إلى ${esc(r.first.to)} — الفترة الثانية: ${esc(r.second.from)} إلى ${esc(r.second.to)}</p>
    <table class="tbl"><thead><tr><th>البند</th><th>الأولى</th><th>الثانية</th><th>التغير</th></tr></thead><tbody>
    ${r.metrics.map((x) => `<tr><td>${esc(x.name)}</td><td>${money(x.first)}</td><td>${money(x.second)}</td><td>${esc(x.direction)} ${x.difference ? money(x.difference) : ''}${x.percent !== null ? ` (${x.percent}%)` : ''}</td></tr>`).join('')}</tbody></table></div>`,
};
RENDER.week = RENDER.period; RENDER.month = RENDER.period; RENDER.year = RENDER.period; RENDER.custom = RENDER.period; RENDER.department = RENDER.period;
