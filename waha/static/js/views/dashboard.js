import { api } from '../api.js';
import { bal, empty, esc, loading, money, SHIFT } from '../ui.js';

export async function render(view) {
  view.innerHTML = loading();
  const d = await api('/api/dashboard');
  const shiftCard = (type, s, status) => `
    <div class="card stat-card">
      <div class="card-title">${SHIFT[type]} <span class="pill ${status === 'closed' ? 'gray' : status ? 'green' : 'gray'}">${status === 'closed' ? 'مغلق' : status ? 'مفتوح' : 'لم يبدأ'}</span></div>
      ${s ? `<div class="kv2"><span>الإيرادات</span><b>${money(s.revenue)}</b><span>المنصرف</span><b>${money(s.cash_out)}</b></div>${bal(s.result)}` : '<p class="muted">لا توجد عمليات</p>'}
      <a class="link" href="#/reports/shift/${d.current_shift.date}/${type}">تفاصيل الشفت ←</a>
    </div>`;
  view.innerHTML = `
    ${d.__offline ? '<div class="note">بيانات محفوظة من آخر اتصال</div>' : ''}
    <div class="dash-head"><div><h2>${esc(d.weekday)} ${esc(d.today)}</h2><span class="muted">الشفت الحالي: ${esc(d.current_shift.name)}</span></div>
      <a class="btn gold" href="#/chat">💬 كلّم المحاسب</a></div>
    <div class="grid stats">
      <div class="card stat"><span>إيرادات اليوم</span><b class="gold-t">${money(d.today_summary.revenue)}</b></div>
      <div class="card stat"><span>مصروفات اليوم (كل المنصرف)</span><b>${money(d.today_summary.cash_out)}</b></div>
      <div class="card stat"><span>نتيجة اليوم</span>${bal(d.today_summary.result)}</div>
      <div class="card stat"><span>إيرادات الشهر</span><b class="gold-t">${money(d.month.revenue)}</b></div>
      <div class="card stat"><span>منصرف الشهر</span><b>${money(d.month.cash_out)}</b></div>
      <div class="card stat"><span>نتيجة الشهر</span>${bal(d.month.result)}</div>
    </div>
    <div class="grid two">${shiftCard('day', d.day_shift, d.day_shift_status)}${shiftCard('night', d.night_shift, d.night_shift_status)}</div>
    <div class="grid two">
      <div class="card"><div class="card-title">📦 حالة المخازن</div>
        <div class="kv2"><span>قيمة المخزون</span><b>${money(d.inventory.total_value)}</b><span>عدد الأصناف</span><b>${d.inventory.items_count}</b></div>
        <div class="card-sub">الأصناف الناقصة</div>
        ${d.inventory.low_items.length ? `<ul class="list">${d.inventory.low_items.map((i) => `<li>⚠️ ${esc(i.name)}: ${i.quantity} ${esc(i.unit)} (الحد ${i.min})</li>`).join('')}</ul>` : '<p class="muted">لا توجد أصناف ناقصة</p>'}
        <a class="link" href="#/inventory">المخازن ←</a></div>
      <div class="card"><div class="card-title">👷 مستحقات العمال</div>
        <div class="kv2"><span>إجمالي المستحق للعمال</span><b>${money(d.workers_due.total_due)}</b><span>عدد العمال</span><b>${d.workers_due.count}</b></div>
        <div class="card-sub">سلف مفتوحة</div>
        ${d.workers_due.with_advances.length ? `<ul class="list">${d.workers_due.with_advances.map((w) => `<li>${esc(w.name)}: ${money(w.open_advances)}</li>`).join('')}</ul>` : '<p class="muted">لا توجد سلف مفتوحة</p>'}
        <a class="link" href="#/workers">العمال ←</a></div>
    </div>
    <div class="card"><div class="card-title">🔔 تنبيهات الأخطاء المالية</div>
      ${d.alerts.length ? `<ul class="alerts">${d.alerts.map((a) => `<li class="al-${a.level}">${esc(a.message)}${a.ref?.transaction_id ? ` <a href="#/tx/${a.ref.transaction_id}">عرض</a>` : ''}</li>`).join('')}</ul>` : '<p class="muted">لا توجد تنبيهات ✔</p>'}</div>
    <div class="card"><div class="card-title">🕑 آخر العمليات المسجلة</div>
      ${d.recent.length ? `<div class="tx-list">${d.recent.map(txRow).join('')}</div>` : empty('لم تُسجل أي عمليات بعد')}
      <a class="link" href="#/transactions">كل العمليات ←</a></div>`;
}

export function txRow(t) {
  return `<a class="tx-row k-${t.kind}" href="#/tx/${t.id}">
    <div><b>${esc(t.kind_name)} — ${esc(t.department_name)}</b>
      <small>${esc(t.shift_name)} ${esc(t.shift_date || t.txn_date)} · #${t.id}${t.description ? ' · ' + esc(t.description) : ''}${t.items?.length ? ' · ' + t.items.map((i) => esc(i.name)).join('، ') : ''}</small></div>
    <b class="amt">${money(t.total)}</b></a>`;
}
