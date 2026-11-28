import { api, submitOp } from '../api.js';
import { ctx, go } from '../app.js';
import { $, $$, confirmBox, empty, esc, loading, modal, money, opts, qty, SHIFT, toast, withPin } from '../ui.js';
import { txRow } from './dashboard.js';

const KIND_HELP = {
  revenue: 'إيراد / مبيعات القسم (نقدية داخلة)',
  expense: 'مصروف نقدي — سجّل تفاصيل الأصناف',
  purchase: 'شراء بضاعة — يمكن إضافتها للمخزن بعد تأكيد الاستلام',
  supply: 'توريد من مورد — يمكن أن يكون جزء منه آجل',
  cash_drop: 'توريد نقدية للخزنة/المالك — ليس مصروفاً',
};
const toPounds = (c) => (c === null || c === undefined ? '' : c / 100);

export async function renderForm(view, editId) {
  const m = ctx.meta;
  let tx = null;
  if (editId) tx = await api(`/api/transactions/${editId}`);
  const cs = m.current_shift;
  view.innerHTML = `
    <form class="card form" id="tx-form" autocomplete="off">
      ${tx ? `<div class="note">تعديل العملية رقم ${tx.id} — يتطلب رمز PIN ويُحفظ الأصل في سجل المراجعة</div>` : ''}
      <div class="grid3">
        <label>التاريخ<input type="date" name="shift_date" value="${esc(tx ? tx.shift_date : cs.date)}" required></label>
        <label>الشفت<select name="shift_type">${opts([{ code: 'day', name: SHIFT.day }, { code: 'night', name: SHIFT.night }], tx ? tx.shift_type : cs.type)}</select></label>
        <label>القسم<select name="department" id="f-dept">${opts(m.departments.filter((d) => d.code !== 'workers'), tx ? tx.department_code : 'kitchen')}</select></label>
      </div>
      <div class="grid2">
        <label>نوع العملية<select name="kind" id="f-kind"></select><small class="muted" id="kind-help"></small></label>
        <label>المورد (اختياري)<input name="supplier" list="suppliers-dl" value="${esc(tx?.supplier_name || '')}"></label>
      </div>
      <datalist id="suppliers-dl">${m.suppliers.map((s) => `<option value="${esc(s.name)}">`).join('')}</datalist>
      <datalist id="items-dl">${m.items.map((s) => `<option value="${esc(s.name)}">`).join('')}</datalist>
      <label>البيان<input name="description" value="${esc(tx?.description || '')}" placeholder="مثال: مشتريات السوق الصبح"></label>

      <div id="items-box">
        <div class="items-head"><b>تفاصيل الأصناف</b><span class="muted small" id="items-req"></span></div>
        <div class="items-table" id="items"></div>
        <button type="button" class="btn ghost sm" id="add-item">＋ إضافة صنف</button>
      </div>

      <div class="totals">
        <label>المبلغ الإجمالي (جنيه)<input name="total" id="f-total" type="number" step="0.01" min="0" inputmode="decimal" value="${tx ? toPounds(tx.total) : ''}"></label>
        <div class="sum-box"><span>مجموع الأصناف</span><b id="items-sum">0 ج</b></div>
      </div>
      <div class="mismatch" id="mismatch" hidden>
        <p id="mismatch-text"></p>
        <label>توضيح الفرق (مطلوب لاعتماد العملية)<input name="difference_note" id="f-diffnote" value="${esc(tx?.difference_note || '')}"></label>
      </div>
      <div id="purchase-box" hidden class="grid2">
        <label>المدفوع نقداً (اتركه فارغاً إذا دُفع بالكامل)<input name="paid_amount" type="number" step="0.01" min="0" value="${tx && tx.paid_amount !== tx.total ? toPounds(tx.paid_amount) : ''}"></label>
        <div><label class="check"><input type="checkbox" name="receive_to_stock" id="f-receive" ${tx?.received_location ? 'checked' : ''}> تم الاستلام — أضف الأصناف للمخزن</label>
          <label id="loc-wrap" hidden>المخزن<select name="stock_location">${opts(m.locations, tx?.received_location || '')}</select></label></div>
      </div>
      <label>ملاحظات<textarea name="notes" rows="2">${esc(tx?.notes || '')}</textarea></label>
      <p class="err" id="form-err" hidden></p>
      <div class="row-end">
        ${tx ? `<a class="btn ghost" href="#/tx/${tx.id}">رجوع</a>` : '<button type="reset" class="btn ghost">مسح</button>'}
        <button class="btn gold" id="save-btn">${tx ? 'حفظ التعديل' : 'تسجيل العملية'}</button>
      </div>
    </form>`;

  const form = $('#tx-form');
  const deptSel = $('#f-dept'), kindSel = $('#f-kind');
  const fillKinds = (sel) => {
    const dept = m.departments.find((d) => d.code === deptSel.value);
    const kinds = m.kind_rules[deptSel.value].filter((k) => !['advance', 'salary'].includes(k));
    kindSel.innerHTML = kinds.map((k) => `<option value="${k}" ${k === sel ? 'selected' : ''}>${esc(m.kinds[k])}</option>`).join('');
    if (!sel && kinds.includes('expense') && dept.code !== 'bathroom') kindSel.value = kinds.includes('revenue') ? 'revenue' : 'expense';
    update();
  };
  const update = () => {
    const dept = m.departments.find((d) => d.code === deptSel.value);
    const k = kindSel.value;
    $('#kind-help').textContent = KIND_HELP[k] || '';
    const itemized = ['expense', 'purchase', 'supply'].includes(k);
    const required = itemized && dept.requires_items;
    $('#items-req').textContent = required ? 'إلزامي — لا يُقبل الإجمالي فقط' : 'اختياري';
    $('#items-box').hidden = dept.code === 'bathroom' && !itemRows().length;
    $('#purchase-box').hidden = !['purchase', 'supply'].includes(k);
    $('#loc-wrap').hidden = !$('#f-receive').checked;
    if (required && !itemRows().length) addRow();
    recalc();
  };
  deptSel.onchange = () => fillKinds();
  kindSel.onchange = update;
  $('#f-receive').onchange = update;
  $('#add-item').onclick = () => addRow();
  $('#f-total').oninput = recalc;
  form.onreset = () => setTimeout(() => { $('#items').innerHTML = ''; fillKinds(); }, 0);

  (tx?.items || []).forEach((i) => addRow({ name: i.name, quantity: i.quantity, unit: i.unit, unit_price: toPounds(i.unit_price), total: toPounds(i.total), supplier: i.supplier_name, notes: i.notes }));
  fillKinds(tx?.kind);

  form.onsubmit = async (e) => {
    e.preventDefault();
    const err = $('#form-err'); err.hidden = true;
    const f = Object.fromEntries(new FormData(form));
    const items = itemRows().map(readRow).filter((i) => i.name || i.total);
    const body = {
      shift_date: f.shift_date, shift_type: f.shift_type, department: f.department, kind: f.kind,
      total: f.total === '' ? null : Number(f.total), items, difference_note: f.difference_note || null,
      supplier: f.supplier || null, description: f.description || null, notes: f.notes || null,
      paid_amount: f.paid_amount === '' || f.paid_amount === undefined ? null : Number(f.paid_amount),
      receive_to_stock: !!f.receive_to_stock, stock_location: f.receive_to_stock ? f.stock_location : null,
    };
    const btn = $('#save-btn'); btn.disabled = true;
    try {
      if (tx) {
        const r = await withPin((pin) => api(`/api/transactions/${tx.id}`, { method: 'PUT', body: { ...body, version: tx.version }, pin, cacheable: false }));
        if (r) { toast('تم حفظ التعديل', 'success'); go(`tx/${tx.id}`); }
      } else {
        await create(body);
      }
    } catch (ex) {
      err.hidden = false; err.textContent = ex.message;
    } finally { btn.disabled = false; }
  };

  async function create(body) {
    try {
      const r = await submitOp('transaction.create', body);
      if (r.queued) toast('لا يوجد إنترنت — تم الحفظ على الجهاز وسيُزامَن تلقائياً', 'warn', 5000);
      else toast(`تم تسجيل العملية رقم ${r.data.id}`, 'success');
      form.reset();
    } catch (ex) {
      if (ex.code === 'duplicate') {
        const ok = await confirmBox('عملية مكررة؟', ex.message + ' هل هذه عملية جديدة فعلاً؟', 'نعم، سجلها كعملية جديدة');
        if (ok) return create({ ...body, allow_duplicate: true });
        return;
      }
      throw ex;
    }
  }

  function itemRows() { return $$('.item-row', $('#items')); }
  function addRow(v = {}) {
    const row = document.createElement('div');
    row.className = 'item-row';
    row.innerHTML = `
      <input class="i-name" placeholder="الصنف" list="items-dl" value="${esc(v.name || '')}">
      <input class="i-qty" type="number" step="0.001" min="0" inputmode="decimal" placeholder="الكمية" value="${esc(v.quantity ?? '')}">
      <input class="i-unit" placeholder="الوحدة" list="units-dl" value="${esc(v.unit || '')}">
      <input class="i-price" type="number" step="0.01" min="0" inputmode="decimal" placeholder="سعر الوحدة" value="${esc(v.unit_price ?? '')}">
      <input class="i-total" type="number" step="0.01" min="0" inputmode="decimal" placeholder="الإجمالي" value="${esc(v.total ?? '')}">
      <button type="button" class="i-del" title="حذف الصنف">✕</button>`;
    const q = $('.i-qty', row), p = $('.i-price', row), t = $('.i-total', row);
    let totalTouched = !!v.total && !(v.quantity && v.unit_price);
    t.oninput = () => { totalTouched = t.value !== ''; recalc(); };
    const auto = () => { if (!totalTouched && q.value && p.value) t.value = Math.round(Number(q.value) * Number(p.value) * 100) / 100; recalc(); };
    q.oninput = auto; p.oninput = auto;
    $('.i-del', row).onclick = () => { row.remove(); recalc(); };
    $('#items').appendChild(row);
  }
  function readRow(row) {
    const g = (c) => $(c, row).value.trim();
    return { name: g('.i-name'), quantity: g('.i-qty') === '' ? null : Number(g('.i-qty')), unit: g('.i-unit') || null,
      unit_price: g('.i-price') === '' ? null : Number(g('.i-price')), total: g('.i-total') === '' ? null : Number(g('.i-total')) };
  }
  function recalc() {
    const rows = itemRows().map(readRow);
    const sum = Math.round(rows.reduce((a, r) => a + (r.total ?? (r.quantity && r.unit_price ? r.quantity * r.unit_price : 0)), 0) * 100);
    $('#items-sum').textContent = money(sum);
    const totalV = $('#f-total').value;
    const total = totalV === '' ? null : Math.round(Number(totalV) * 100);
    const mm = $('#mismatch');
    // تنبيه خطأ حسابي داخل صنف: الكمية × السعر ≠ الإجمالي
    let mathErr = '';
    itemRows().forEach((row) => {
      const r = readRow(row);
      const bad = r.quantity && r.unit_price && r.total !== null && Math.abs(r.quantity * r.unit_price - r.total) > 1;
      row.classList.toggle('bad', !!bad);
      if (bad) mathErr = `خطأ حسابي في «${r.name}»: ${qty(r.quantity)} × ${r.unit_price} = ${qty(r.quantity * r.unit_price)} وليس ${r.total}`;
    });
    if (rows.length && total !== null && total !== sum) {
      mm.hidden = false;
      $('#mismatch-text').textContent = `⚠️ مجموع الأصناف ${money(sum)} لا يساوي الإجمالي ${money(total)} — الفرق ${money(total - sum)} ${total > sum ? 'زيادة في الإجمالي' : 'زيادة في الأصناف'}. صحح الأرقام أو وضّح سبب الفرق.`;
      $('#f-diffnote').required = true;
    } else {
      mm.hidden = true; $('#f-diffnote').required = false;
    }
    const fe = $('#form-err');
    if (mathErr) { fe.hidden = false; fe.textContent = mathErr; } else if (fe.textContent.startsWith('خطأ حسابي في «')) fe.hidden = true;
  }
  if (!document.getElementById('units-dl')) {
    const dl = document.createElement('datalist'); dl.id = 'units-dl';
    dl.innerHTML = ['كيلو', 'جرام', 'كرتونة', 'قطعة', 'علبة', 'لتر', 'شيكارة', 'كيس', 'باكو', 'دستة', 'زجاجة', 'طبق', 'خرطوشة'].map((u) => `<option value="${u}">`).join('');
    document.body.appendChild(dl);
  }
}

export async function renderList(view) {
  const m = ctx.meta;
  const p = new URLSearchParams(sessionStorage.getItem('waha_tx_filters') || '');
  view.innerHTML = `
    <form class="card filters" id="flt">
      <label>من<input type="date" name="date_from" value="${esc(p.get('date_from') || '')}"></label>
      <label>إلى<input type="date" name="date_to" value="${esc(p.get('date_to') || '')}"></label>
      <label>الشفت<select name="shift_type"><option value="">الكل</option>${opts([{ code: 'day', name: SHIFT.day }, { code: 'night', name: SHIFT.night }], p.get('shift_type'))}</select></label>
      <label>القسم<select name="department"><option value="">الكل</option>${opts(m.departments, p.get('department'))}</select></label>
      <label>النوع<select name="kind"><option value="">الكل</option>${Object.entries(m.kinds).map(([k, v]) => `<option value="${k}" ${p.get('kind') === k ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select></label>
      <label class="check"><input type="checkbox" name="include_void" value="true" ${p.get('include_void') ? 'checked' : ''}> إظهار الملغاة</label>
      <button class="btn gold sm">عرض</button>
    </form>
    <div class="card"><div id="tx-results">${loading()}</div></div>`;
  const load = async () => {
    const fd = new URLSearchParams([...new FormData($('#flt'))].filter(([, v]) => v));
    sessionStorage.setItem('waha_tx_filters', fd.toString());
    const list = await api('/api/transactions?' + fd.toString() + '&limit=300');
    $('#tx-results').innerHTML = list.length ? `<div class="tx-list">${list.map((t) => txRow(t).replace('class="tx-row', `class="tx-row ${t.status === 'void' ? 'void' : ''}`)).join('')}</div>` : empty('لا توجد عمليات بهذه الفلاتر');
  };
  $('#flt').onsubmit = (e) => { e.preventDefault(); load(); };
  load();
}

export async function renderDetail(view, id) {
  view.innerHTML = loading();
  const t = await api(`/api/transactions/${id}`);
  const restorable = t.history.filter((h) => h.restorable);
  view.innerHTML = `
    <div class="card">
      <div class="card-title">${esc(t.kind_name)} — ${esc(t.department_name)} <span class="pill ${t.status === 'void' ? 'red' : 'green'}">${t.status === 'void' ? 'ملغاة' : 'سارية'}</span></div>
      <dl class="kv">
        <dt>رقم العملية</dt><dd>${t.id}</dd>
        <dt>الشفت</dt><dd>${esc(t.shift_name)} — ${esc(t.shift_date)} (${t.shift_status === 'closed' ? 'مغلق' : 'مفتوح'})</dd>
        <dt>الإجمالي</dt><dd><b>${money(t.total)}</b></dd>
        ${t.items.length ? `<dt>مجموع الأصناف</dt><dd>${money(t.items_total)}</dd>` : ''}
        ${t.credit_amount ? `<dt>المدفوع</dt><dd>${money(t.paid_amount)}</dd><dt>آجل</dt><dd>${money(t.credit_amount)}</dd>` : ''}
        ${t.difference_note ? `<dt>توضيح الفرق</dt><dd>${esc(t.difference_note)}</dd>` : ''}
        ${t.supplier_name ? `<dt>المورد</dt><dd>${esc(t.supplier_name)}</dd>` : ''}
        ${t.worker_name ? `<dt>العامل</dt><dd><a href="#/worker/${t.worker_id}">${esc(t.worker_name)}</a></dd>` : ''}
        ${t.description ? `<dt>البيان</dt><dd>${esc(t.description)}</dd>` : ''}
        ${t.notes ? `<dt>ملاحظات</dt><dd>${esc(t.notes)}</dd>` : ''}
        ${t.void_reason ? `<dt>سبب الإلغاء</dt><dd>${esc(t.void_reason)}</dd>` : ''}
        <dt>المخزن</dt><dd>${t.received_location ? 'تمت الإضافة للمخزن' : ['purchase', 'supply'].includes(t.kind) ? 'لم يتم الاستلام بعد' : '—'}</dd>
        <dt>مصدر التسجيل</dt><dd>${{ ui: 'يدوي', ai: 'المساعد الذكي', sync: 'مزامنة من جهاز غير متصل', system: 'النظام' }[t.source]}</dd>
        <dt>آخر تحديث</dt><dd>${esc(t.updated_at)} (نسخة ${t.version})</dd>
      </dl>
      ${t.items.length ? `<table class="tbl"><thead><tr><th>الصنف</th><th>الكمية</th><th>سعر الوحدة</th><th>الإجمالي</th><th>المورد</th></tr></thead><tbody>
        ${t.items.map((i) => `<tr><td>${esc(i.name)}</td><td>${i.quantity ? qty(i.quantity) + ' ' + esc(i.unit || '') : '—'}</td><td>${i.unit_price ? money(i.unit_price) : '—'}</td><td>${money(i.total)}</td><td>${esc(i.supplier_name || '')}</td></tr>`).join('')}
      </tbody></table>` : ''}
      <div class="row-end">
        ${t.status === 'active' && !['advance', 'salary'].includes(t.kind) ? `<a class="btn ghost" href="#/record/${t.id}">✏️ تعديل</a>` : ''}
        ${t.status === 'active' && ['purchase', 'supply'].includes(t.kind) && !t.received_location ? '<button class="btn ghost" id="receive">📥 تأكيد الاستلام للمخزن</button>' : ''}
        ${t.status === 'active' ? '<button class="btn danger" id="void">🗑️ إلغاء العملية</button>' : ''}
      </div>
    </div>
    <div class="card"><div class="card-title">🛡️ سجل التعديلات</div>
      <ul class="history">${t.history.map((h) => `<li><b>${esc(h.action_name)}</b> — ${esc(h.created_at)} <small class="muted">(${esc(h.source)})</small><br>${esc(h.summary || '')}
        ${h.restorable && t.status !== 'void' || (h.action === 'void' && !h.reverted_by) ? `<button class="btn ghost sm" data-restore="${h.id}">↩️ استرجاع</button>` : ''}
        ${h.reverted_by ? '<span class="pill gray">تم الاسترجاع</span>' : ''}</li>`).join('')}</ul></div>`;
  void restorable;
  const voidBtn = $('#void');
  if (voidBtn) voidBtn.onclick = async () => {
    const reason = await modal(`<h3>إلغاء العملية #${t.id}</h3><p>الإلغاء محفوظ في سجل المراجعة ويمكن استرجاعه.</p>
      <form><label>سبب الإلغاء<input name="r" required></label><div class="row-end"><button type="button" class="btn ghost" data-close="x">رجوع</button><button class="btn danger">إلغاء العملية</button></div></form>`, {
      onMount(el, close) { el.querySelector('form').onsubmit = (e) => { e.preventDefault(); close(el.querySelector('input').value); }; },
    });
    if (!reason) return;
    try {
      const r = await withPin((pin) => api(`/api/transactions/${t.id}/void`, { method: 'POST', body: { reason, version: t.version }, pin, cacheable: false }));
      if (r) { toast('تم الإلغاء', 'success'); renderDetail(view, id); }
    } catch (e) { toast(e.message, 'error', 6000); }
  };
  const rc = $('#receive');
  if (rc) rc.onclick = async () => {
    try { const r = await api(`/api/inventory/receive/${t.id}`, { method: 'POST', body: {}, cacheable: false }); toast(`تم استلام ${r.received_items} صنف في ${r.location}`, 'success'); renderDetail(view, id); }
    catch (e) { toast(e.message, 'error', 6000); }
  };
  $$('[data-restore]', view).forEach((b) => { b.onclick = async () => {
    if (!(await confirmBox('استرجاع', 'سيتم إرجاع العملية لحالتها قبل هذا التغيير، مع حفظ الحالة الحالية في السجل.', 'استرجاع'))) return;
    try {
      const r = await withPin((pin) => api(`/api/audit/${b.dataset.restore}/restore`, { method: 'POST', pin, cacheable: false }));
      if (r) { toast('تم الاسترجاع', 'success'); renderDetail(view, id); }
    } catch (e) { toast(e.message, 'error', 6000); }
  }; });
}
