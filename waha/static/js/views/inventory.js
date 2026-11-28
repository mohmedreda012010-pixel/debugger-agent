import { api, submitOp } from '../api.js';
import { ctx, loadMeta } from '../app.js';
import { $, $$, empty, esc, loading, modal, money, opts, qty, toast, withPin } from '../ui.js';
import { txRow } from './dashboard.js';

export async function render(view) {
  view.innerHTML = `
    <div class="tabs" id="inv-tabs">
      <button data-t="items" class="active">الأصناف والأرصدة</button><button data-t="move">حركة مخزن</button>
      <button data-t="count">جرد فعلي</button><button data-t="receive">استلام مشتريات</button><button data-t="new">صنف جديد</button>
    </div><div id="inv-body"></div>`;
  const tabs = { items, move, count, receive, newItem };
  $('#inv-tabs').onclick = (e) => {
    const b = e.target.closest('button'); if (!b) return;
    $$('#inv-tabs button').forEach((x) => x.classList.toggle('active', x === b));
    (tabs[b.dataset.t] || newItem)($('#inv-body'));
  };
  items($('#inv-body'));
}

async function items(box) {
  box.innerHTML = `<div class="card"><form class="inline" id="inv-q"><input name="q" placeholder="ابحث باسم الصنف أو الكود">
    <select name="location"><option value="">كل المخازن</option>${opts(ctx.meta.locations, '')}</select>
    <label class="check"><input type="checkbox" name="low_only" value="true"> الناقص فقط</label><button class="btn ghost sm">بحث</button></form>
    <div id="inv-list">${loading()}</div></div>`;
  const load = async () => {
    const p = new URLSearchParams([...new FormData($('#inv-q'))].filter(([, v]) => v));
    const r = await api('/api/inventory/items?' + p);
    const v = r.valuation;
    $('#inv-list').innerHTML = `<div class="kv2 summary-line"><span>قيمة المخزون</span><b>${money(v.total_value)}</b>
      ${Object.entries(v.by_location).map(([k, x]) => `<span>${esc(k)}</span><b>${money(x)}</b>`).join('')}</div>
      ${r.items.length ? `<table class="tbl"><thead><tr><th>الكود</th><th>الصنف</th><th>الرصيد</th><th>التوزيع</th><th>سعر الشراء</th><th>سعر البيع</th><th>القيمة</th><th></th></tr></thead><tbody>
      ${r.items.map((i) => `<tr class="${i.low ? 'low' : ''}"><td>${esc(i.code)}</td><td><b>${esc(i.name)}</b>${i.low ? ' <span class="pill red">ناقص</span>' : ''}</td>
        <td>${qty(i.total_quantity)} ${esc(i.unit)}</td><td class="small">${i.stock.map((s) => `${esc(s.name)}: ${qty(s.quantity)}`).join('<br>')}</td>
        <td>${money(i.purchase_price)}</td><td>${money(i.sale_price)}</td><td>${money(i.stock_value)}</td>
        <td class="actions"><a class="btn ghost sm" href="#/item/${i.id}">كشف حركة</a></td></tr>`).join('')}</tbody></table>` : empty('لا توجد أصناف')}`;
  };
  $('#inv-q').onsubmit = (e) => { e.preventDefault(); load(); };
  load();
}

function itemOptions() { return ctx.meta.items.map((i) => `<option value="${esc(i.name)}">${esc(i.code)}</option>`).join(''); }

function move(box) {
  const m = ctx.meta;
  box.innerHTML = `<form class="card form" id="mv">
    <p class="note">حركات المخزن لا تُحتسب كمصروف نقدي. إذا كانت الإضافة مشتريات مدفوعة سجّلها من «تسجيل عملية» كشراء مخزون.</p>
    <div class="grid3">
      <label>العملية<select name="operation" id="mv-op"><option value="issue">صرف لقسم (استهلاك داخلي)</option><option value="transfer">تحويل بين مخازن</option><option value="add">إضافة بدون دفع (رصيد / استلام)</option></select></label>
      <label>الصنف<input name="item" list="inv-items" required></label><datalist id="inv-items">${itemOptions()}</datalist>
      <label>الكمية<input name="quantity" type="number" step="0.001" min="0.001" inputmode="decimal" required></label>
      <label data-for="issue transfer">من مخزن<select name="from_location">${opts(m.locations, 'main_store')}</select></label>
      <label data-for="transfer add">إلى مخزن<select name="to_location">${opts(m.locations, 'kitchen')}</select></label>
      <label data-for="issue">للقسم<select name="to_department">${opts(m.departments.filter((d) => !['workers', 'expenses', 'supplies', 'main_store'].includes(d.code)), 'kitchen')}</select></label>
      <label>التاريخ<input type="date" name="date" value="${esc(m.current_shift.date)}"></label>
      <label data-for="issue">الشفت<select name="shift_type">${opts([{ code: 'day', name: 'شفت النهار' }, { code: 'night', name: 'شفت الليل' }], m.current_shift.type)}</select></label>
      <label data-for="add">وحدة القياس (لصنف جديد)<input name="unit"></label>
    </div>
    <label>ملاحظة<input name="note"></label>
    <label class="check" data-for="add"><input type="checkbox" name="create_if_missing" value="true"> أنشئ الصنف إذا لم يكن موجوداً</label>
    <div class="row-end"><button class="btn gold">تسجيل الحركة</button></div></form>`;
  const sync = () => { const op = $('#mv-op').value; $$('[data-for]', box).forEach((el) => { el.hidden = !el.dataset.for.split(' ').includes(op); }); };
  $('#mv-op').onchange = sync; sync();
  $('#mv').onsubmit = async (e) => {
    e.preventDefault();
    const op = $('#mv-op').value;
    const f = Object.fromEntries([...new FormData(e.target)].filter(([k, v]) => v !== '' && ($(`[name=${k}]`, box).closest('[data-for]')?.hidden !== true)));
    f.quantity = Number(f.quantity); f.create_if_missing = !!f.create_if_missing;
    if (op !== 'issue') delete f.shift_type;
    try {
      const r = await submitOp('stock.move', f);
      toast(r.queued ? 'تم الحفظ على الجهاز — سيُزامَن عند عودة الإنترنت' : 'تم تسجيل الحركة', r.queued ? 'warn' : 'success');
      e.target.reset(); sync(); loadMeta();
    } catch (ex) { toast(ex.message, 'error', 6000); }
  };
}

async function count(box) {
  const m = ctx.meta;
  box.innerHTML = `<form class="card form" id="cnt"><div class="grid3">
    <label>المخزن<select name="location" id="cnt-loc">${opts(m.locations, 'main_store')}</select></label>
    <label>التاريخ<input type="date" name="date" value="${esc(m.current_shift.date)}"></label><label>ملاحظات<input name="notes"></label></div>
    <div id="cnt-lines">${loading()}</div><div class="row-end"><button class="btn gold">اعتماد الجرد وتسوية الفروق</button></div></form>
    <div class="card"><div class="card-title">آخر عمليات الجرد</div><div id="cnt-hist"></div></div>`;
  const loadLines = async () => {
    const r = await api('/api/inventory/items?location=' + $('#cnt-loc').value);
    const all = await api('/api/inventory/items');
    const inLoc = new Set(r.items.map((i) => i.id));
    const rows = [...r.items, ...all.items.filter((i) => !inLoc.has(i.id)).map((i) => ({ ...i, total_quantity: 0 }))];
    $('#cnt-lines').innerHTML = rows.length ? `<table class="tbl"><thead><tr><th>الصنف</th><th>الرصيد المسجل</th><th>الرصيد الفعلي</th><th>الفرق</th></tr></thead><tbody>
      ${rows.map((i) => `<tr><td>${esc(i.name)}</td><td>${qty(i.total_quantity)} ${esc(i.unit)}</td>
        <td><input class="cnt-in" type="number" step="0.001" min="0" inputmode="decimal" data-item="${esc(i.name)}" data-sys="${i.total_quantity}" placeholder="اتركه فارغاً لعدم الجرد"></td><td class="cnt-diff"></td></tr>`).join('')}</tbody></table>`
      : empty('لا توجد أصناف');
    $$('.cnt-in', box).forEach((inp) => { inp.oninput = () => {
      const td = inp.closest('tr').querySelector('.cnt-diff');
      if (inp.value === '') { td.textContent = ''; return; }
      const d = Math.round((Number(inp.value) - Number(inp.dataset.sys)) * 1000) / 1000;
      td.innerHTML = d === 0 ? '✔ مطابق' : d > 0 ? `زيادة ${qty(d)}` : `<span class="bal bal-neg">عجز ${qty(d)}</span>`;
    }; });
  };
  $('#cnt-loc').onchange = loadLines;
  loadLines();
  const hist = await api('/api/inventory/counts');
  $('#cnt-hist').innerHTML = hist.length ? hist.map((c) => `<details><summary>${esc(c.count_date)} — ${esc(c.location)} (${c.lines.length} صنف)</summary>
    <table class="tbl"><tbody>${c.lines.map((l) => `<tr><td>${esc(l.name)}</td><td>مسجل ${qty(l.system_quantity)}</td><td>فعلي ${qty(l.actual_quantity)}</td>
    <td>${l.difference ? (l.difference > 0 ? 'زيادة ' : 'عجز ') + qty(l.difference) + ' (' + money(l.value_difference) + ')' : 'مطابق'}</td></tr>`).join('')}</tbody></table></details>`).join('') : empty('لا يوجد');
  $('#cnt').onsubmit = async (e) => {
    e.preventDefault();
    const lines = $$('.cnt-in', box).filter((i) => i.value !== '').map((i) => ({ item: i.dataset.item, actual_quantity: Number(i.value) }));
    if (!lines.length) return toast('أدخل الرصيد الفعلي لصنف واحد على الأقل', 'error');
    const f = Object.fromEntries(new FormData(e.target));
    try {
      const r = await api('/api/inventory/count', { method: 'POST', body: { ...f, lines }, cacheable: false });
      const diffs = r.lines.filter((l) => l.difference);
      toast(diffs.length ? `تم الجرد — ${diffs.length} صنف به فروق وتمت التسوية` : 'تم الجرد — كل الأرصدة مطابقة', 'success', 5000);
      count(box);
    } catch (ex) { toast(ex.message, 'error'); }
  };
}

async function receive(box) {
  box.innerHTML = loading();
  const list = await api('/api/inventory/pending-receipts');
  box.innerHTML = `<div class="card"><div class="card-title">مشتريات لم تُضف للمخزن بعد</div>
    ${list.length ? `<div class="tx-list">${list.map((t) => `<div class="recv-row">${txRow(t)}<button class="btn gold sm" data-recv="${t.id}">📥 تأكيد الاستلام</button></div>`).join('')}</div>` : empty('لا توجد مشتريات معلقة')}</div>`;
  $$('[data-recv]', box).forEach((b) => { b.onclick = async () => {
    const t = list.find((x) => x.id === Number(b.dataset.recv));
    const res = await modal(`<h3>استلام مشتريات #${t.id}</h3><p>أكد الكميات المستلمة فعلاً:</p>
      <form><table class="tbl"><tbody>${t.items.map((i) => `<tr><td>${esc(i.name)}</td>
        <td><input type="number" step="0.001" min="0" name="q-${i.id}" value="${i.quantity ?? ''}" required placeholder="الكمية"></td>
        <td><input name="u-${i.id}" value="${esc(i.unit || '')}" placeholder="الوحدة" required></td></tr>`).join('')}</tbody></table>
      <label>المخزن<select name="location">${opts(ctx.meta.locations, '')}</select></label>
      <div class="row-end"><button type="button" class="btn ghost" data-close="x">رجوع</button><button class="btn gold">تأكيد</button></div></form>`, {
      onMount(el, close) { el.querySelector('form').onsubmit = (e) => { e.preventDefault(); close(Object.fromEntries(new FormData(e.target))); }; },
    });
    if (!res) return;
    const lines = t.items.map((i) => ({ item_line_id: i.id, quantity: Number(res['q-' + i.id]), unit: res['u-' + i.id] }));
    try { const r = await api(`/api/inventory/receive/${t.id}`, { method: 'POST', body: { location: res.location, lines }, cacheable: false }); toast(`تم استلام ${r.received_items} صنف`, 'success'); loadMeta(); receive(box); }
    catch (e) { toast(e.message, 'error'); }
  }; });
}

function newItem(box) {
  box.innerHTML = `<form class="card form" id="ni"><div class="grid3">
    <label>اسم الصنف<input name="name" required></label><label>الكود (اختياري — يُولد تلقائياً)<input name="code"></label>
    <label>وحدة القياس<input name="unit" list="units-dl" required></label>
    <label>سعر الشراء<input name="purchase_price" type="number" step="0.01" min="0"></label>
    <label>سعر البيع<input name="sale_price" type="number" step="0.01" min="0"></label>
    <label>المورد<input name="supplier"></label>
    <label>الحد الأدنى للمخزون<input name="min_quantity" type="number" step="0.001" min="0"></label>
    <label>الرصيد الافتتاحي<input name="initial_quantity" type="number" step="0.001" min="0"></label>
    <label>في مخزن<select name="location">${opts(ctx.meta.locations, 'main_store')}</select></label></div>
    <div class="row-end"><button class="btn gold">إضافة الصنف</button></div></form>`;
  $('#ni').onsubmit = async (e) => {
    e.preventDefault();
    const f = Object.fromEntries([...new FormData(e.target)].filter(([, v]) => v !== ''));
    try { const r = await api('/api/inventory/items', { method: 'POST', body: f, cacheable: false }); toast(`تمت إضافة ${r.name} (${r.code})`, 'success'); e.target.reset(); loadMeta(); }
    catch (ex) { toast(ex.message, 'error'); }
  };
}

export async function renderItem(view, id) {
  view.innerHTML = loading();
  const r = await api(`/api/inventory/items/${id}/ledger`);
  const it = r.item;
  view.innerHTML = `<div class="card"><div class="card-title">${esc(it.name)} <small class="muted">${esc(it.code)}</small> ${it.low ? '<span class="pill red">ناقص</span>' : ''}</div>
    <div class="kv2"><span>الرصيد الكلي</span><b>${qty(it.total_quantity)} ${esc(it.unit)}</b><span>القيمة</span><b>${money(it.stock_value)}</b>
    <span>سعر الشراء</span><b>${money(it.purchase_price)}</b><span>سعر البيع</span><b>${money(it.sale_price)}</b>
    <span>الحد الأدنى</span><b>${qty(it.min_quantity)}</b><span>المورد</span><b>${esc(it.supplier_name || '—')}</b>
    ${it.stock.map((s) => `<span>${esc(s.name)}</span><b>${qty(s.quantity)}</b>`).join('')}</div>
    <div class="row-end"><button class="btn ghost" id="edit-item">✏️ تعديل بيانات الصنف</button></div></div>
    <div class="card"><div class="card-title">كشف الحركة</div>
    ${r.movements.length ? `<table class="tbl"><thead><tr><th>التاريخ</th><th>الحركة</th><th>الكمية</th><th>من</th><th>إلى</th><th>الرصيد بعدها</th><th>ملاحظة</th></tr></thead><tbody>
    ${r.movements.map((m) => `<tr><td>${esc(m.move_date)}</td><td>${esc(m.type_name)} <small class="muted">${esc(m.direction)}</small></td><td>${qty(m.quantity)}</td>
      <td>${esc(m.from_location || '')}</td><td>${esc(m.to_location || m.to_department || '')}</td><td>${qty(m.balance_after)}</td>
      <td class="small">${esc(m.note || '')}${m.transaction_id ? ` <a href="#/tx/${m.transaction_id}">#${m.transaction_id}</a>` : ''}</td></tr>`).join('')}</tbody></table>` : empty('لا توجد حركات')}</div>`;
  $('#edit-item').onclick = async () => {
    const res = await modal(`<h3>تعديل ${esc(it.name)}</h3><form class="grid2">
      <label>الاسم<input name="name" value="${esc(it.name)}"></label><label>الوحدة<input name="unit" value="${esc(it.unit)}"></label>
      <label>سعر الشراء<input name="purchase_price" type="number" step="0.01" value="${it.purchase_price / 100}"></label>
      <label>سعر البيع<input name="sale_price" type="number" step="0.01" value="${it.sale_price / 100}"></label>
      <label>الحد الأدنى<input name="min_quantity" type="number" step="0.001" value="${it.min_quantity}"></label>
      <label>المورد<input name="supplier" value="${esc(it.supplier_name || '')}"></label>
      <div class="row-end span2"><button type="button" class="btn ghost" data-close="x">رجوع</button><button class="btn gold">حفظ</button></div></form>`, {
      onMount(el, close) { el.querySelector('form').onsubmit = (e) => { e.preventDefault(); close(Object.fromEntries(new FormData(e.target))); }; },
    });
    if (!res) return;
    try { const ok = await withPin((pin) => api(`/api/inventory/items/${id}`, { method: 'PUT', body: { ...res, version: it.version }, pin, cacheable: false })); if (ok) { toast('تم الحفظ', 'success'); renderItem(view, id); } }
    catch (e) { toast(e.message, 'error'); }
  };
}
