import { api } from '../api.js';
import { $, askPin, esc, money, qty, toast } from '../ui.js';

let convId = Number(localStorage.getItem('waha_conv') || 0) || null;
let busy = false;

const SUGGESTIONS = [
  'سجل في شفت الليل المطبخ 3500 جنيه',
  'المطبخ صرف 1500 لحمة و800 فراخ و450 أرز',
  'العامل أحمد أخد سلفة 500 جنيه',
  'اعرض حساب يوم الخميس',
  'كام إجمالي مصروفات الشهر؟',
  'كام استهلاك اللحمة الشهر ده؟',
  'مين عليه سلف؟',
  'إيه الأصناف الناقصة في المخزن؟',
];

export async function render(view) {
  view.innerHTML = `
    <div class="chat">
      <div class="chat-head">
        <span class="muted small">أكتب أو اتكلم كأنك بتكلم المحاسب. لا شيء يُحفظ إلا بعد ضغطك «موافق».</span>
        <button class="btn ghost sm" id="new-conv">محادثة جديدة</button>
      </div>
      <div class="chat-log" id="chat-log"></div>
      <div class="chips" id="chips">${SUGGESTIONS.map((s) => `<button class="chip">${esc(s)}</button>`).join('')}</div>
      <form class="chat-input" id="chat-form">
        <button type="button" class="mic" id="mic" title="إملاء صوتي" aria-label="إملاء صوتي">🎤</button>
        <textarea id="msg" rows="1" placeholder="مثال: المطبخ صرف 1500 لحمة و800 فراخ…" enterkeyhint="send"></textarea>
        <button class="send" id="send" aria-label="إرسال">➤</button>
      </form>
    </div>`;
  const log = $('#chat-log');
  const ta = $('#msg');
  ta.addEventListener('input', () => { ta.style.height = 'auto'; ta.style.height = Math.min(ta.scrollHeight, 160) + 'px'; });
  ta.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey && !matchMedia('(pointer:coarse)').matches) { e.preventDefault(); send(); } });
  $('#chat-form').onsubmit = (e) => { e.preventDefault(); send(); };
  $('#chips').onclick = (e) => { const b = e.target.closest('.chip'); if (b) { ta.value = b.textContent; ta.focus(); } };
  $('#new-conv').onclick = () => { convId = null; localStorage.removeItem('waha_conv'); log.innerHTML = welcome(); };
  setupMic(ta);

  if (convId) {
    try {
      const h = await api(`/api/ai/conversations/${convId}`);
      log.innerHTML = '';
      const props = [...h.proposals];
      for (const m of h.messages) {
        appendMsg(m.role, m.display_text);
        // ضع الاقتراحات بعد رسالة المساعد التي أنشأتها
        while (props.length && m.role === 'assistant' && props[0].created_at <= m.created_at) log.appendChild(proposalCard(props.shift()));
      }
      props.forEach((p) => log.appendChild(proposalCard(p)));
      if (!h.messages.length) log.innerHTML = welcome();
    } catch (_) { log.innerHTML = welcome(); }
  } else log.innerHTML = welcome();
  log.scrollTop = log.scrollHeight;

  async function send() {
    const text = ta.value.trim();
    if (!text || busy) return;
    busy = true;
    ta.value = ''; ta.style.height = 'auto';
    if (log.querySelector('.welcome')) log.innerHTML = '';
    appendMsg('user', text);
    const typing = document.createElement('div');
    typing.className = 'msg assistant typing';
    typing.innerHTML = '<span></span><span></span><span></span>';
    log.appendChild(typing);
    log.scrollTop = log.scrollHeight;
    $('#send').disabled = true;
    try {
      const r = await api('/api/ai/chat', { method: 'POST', body: { conversation_id: convId, message: text }, cacheable: false });
      convId = r.conversation_id;
      localStorage.setItem('waha_conv', convId);
      typing.remove();
      if (r.reply) appendMsg('assistant', r.reply);
      r.proposals.forEach((p) => log.appendChild(proposalCard(p)));
    } catch (e) {
      typing.remove();
      appendMsg('error', e.code === 'offline'
        ? 'المساعد يحتاج اتصالاً بالإنترنت. يمكنك التسجيل الآن من «تسجيل عملية» وسيتم الحفظ على الجهاز والمزامنة لاحقاً.'
        : e.message);
      ta.value = text;
    } finally {
      busy = false; $('#send').disabled = false;
      log.scrollTop = log.scrollHeight;
    }
  }
}

function welcome() {
  return `<div class="welcome"><img src="/static/icons/icon.svg" alt="">
    <h3>أهلاً بك في دفتر واحة العرب</h3>
    <p>أنا محاسبك الذكي. قول لي العمليات والأرقام وأنا أسجلها وأراجعها، أو اسألني عن أي حساب.</p></div>`;
}

function appendMsg(role, text) {
  if (!text) return;
  const log = $('#chat-log');
  const el = document.createElement('div');
  el.className = `msg ${role}`;
  el.innerHTML = formatText(text);
  log.appendChild(el);
}

// تنسيق بسيط وآمن: أسطر، قوائم، وخط عريض **...**
function formatText(t) {
  return esc(t).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/^[-•] (.*)$/gm, '<span class="li">• $1</span>').replace(/\n/g, '<br>');
}

const STATUS = { pending: 'بانتظار موافقتك', confirmed: '✔ تم الحفظ', cancelled: '✖ ملغى', failed: '⚠ فشل التنفيذ' };

export function proposalCard(p) {
  const s = p.summary;
  const el = document.createElement('div');
  el.className = `proposal ${s.danger ? 'danger' : ''} st-${p.status}`;
  const items = (s.items || []).length ? `<table class="tbl items"><thead><tr><th>الصنف</th><th>الكمية</th><th>سعر الوحدة</th><th>الإجمالي</th></tr></thead><tbody>
      ${s.items.map((i) => `<tr><td>${esc(i.name)}</td><td>${i.quantity ? qty(i.quantity) + ' ' + esc(i.unit || '') : '—'}</td><td>${i.unit_price ? money(i.unit_price) : '—'}</td><td>${money(i.total)}</td></tr>`).join('')}
      </tbody></table>` : '';
  const countLines = s.count_lines ? `<table class="tbl"><thead><tr><th>الصنف</th><th>المسجل</th><th>الفعلي</th><th>الفرق</th></tr></thead><tbody>
      ${s.count_lines.map((l) => `<tr><td>${esc(l.item)}</td><td>${qty(l.system_quantity)}</td><td>${qty(l.actual_quantity)}</td><td>${l.difference ? qty(l.difference) + ' ' + esc(l.status) : 'مطابق'}</td></tr>`).join('')}</tbody></table>` : '';
  const before = s.before ? `<details class="before"><summary>البيانات قبل التعديل</summary>${linesHtml(s.before.lines)}</details>` : '';
  el.innerHTML = `
    <div class="p-head"><b>${esc(s.title)}</b><span class="p-status">${STATUS[p.status] || ''}</span></div>
    ${linesHtml(s.lines)}${items}${countLines}${before}
    ${p.requires_pin && p.status === 'pending' ? '<p class="small muted">🔒 تحتاج رمز PIN</p>' : ''}
    <div class="p-actions" ${p.status !== 'pending' ? 'hidden' : ''}>
      <button class="btn gold" data-act="ok">موافق — سجّل</button>
      <button class="btn ghost" data-act="no">إلغاء</button>
    </div>
    <p class="err" hidden></p>`;
  el.querySelector('[data-act="ok"]').onclick = async (ev) => {
    const btn = ev.currentTarget;
    btn.disabled = true;
    try {
      let pin;
      if (p.requires_pin) { pin = await askPin('أدخل رمز PIN لتأكيد هذه العملية'); if (!pin) { btn.disabled = false; return; } }
      await api(`/api/ai/proposals/${p.id}/confirm`, { method: 'POST', pin, cacheable: false });
      p.status = 'confirmed';
      toast('تم الحفظ في قاعدة البيانات', 'success');
    } catch (e) {
      if (e.code !== 'pin_required' && e.code !== 'bad_pin') p.status = 'failed';
      const er = el.querySelector('.err'); er.hidden = false; er.textContent = e.message;
      btn.disabled = false;
    }
    refresh();
  };
  el.querySelector('[data-act="no"]').onclick = async () => {
    try { await api(`/api/ai/proposals/${p.id}/cancel`, { method: 'POST', cacheable: false }); p.status = 'cancelled'; refresh(); } catch (e) { toast(e.message, 'error'); }
  };
  function refresh() {
    el.className = `proposal ${s.danger ? 'danger' : ''} st-${p.status}`;
    el.querySelector('.p-status').textContent = STATUS[p.status] || '';
    el.querySelector('.p-actions').hidden = p.status !== 'pending';
  }
  return el;
}

function linesHtml(lines) {
  return `<dl class="kv">${(lines || []).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}</dl>`;
}

function setupMic(ta) {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  const mic = $('#mic');
  if (!SR) {
    mic.onclick = () => toast('الإملاء الصوتي غير مدعوم في هذا المتصفح. استخدم زر الميكروفون في لوحة مفاتيح الهاتف.', 'info', 6000);
    return;
  }
  let rec = null;
  mic.onclick = () => {
    if (rec) { rec.stop(); return; }
    rec = new SR();
    rec.lang = 'ar-EG';
    rec.interimResults = true;
    rec.continuous = false;
    const base = ta.value ? ta.value + ' ' : '';
    rec.onresult = (e) => {
      let t = '';
      for (const r of e.results) t += r[0].transcript;
      ta.value = base + t;
      ta.dispatchEvent(new Event('input'));
    };
    rec.onerror = (e) => { if (e.error !== 'aborted') toast(e.error === 'not-allowed' ? 'اسمح للتطبيق باستخدام الميكروفون' : 'تعذر التعرف على الصوت', 'error'); };
    rec.onend = () => { rec = null; mic.classList.remove('rec'); };
    mic.classList.add('rec');
    rec.start();
  };
}
