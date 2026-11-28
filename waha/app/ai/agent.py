"""حلقة المحادثة مع Claude عبر Tool Use. المفتاح في الخادم فقط (ANTHROPIC_API_KEY)."""
from __future__ import annotations

import json
import os

import anthropic

from .. import db
from ..services import ledger
from ..util import AppError, SHIFT_NAMES, jdump, now, weekday_ar
from . import tools

MODEL = os.environ.get("WAHA_MODEL", "claude-opus-5-5")
MAX_STEPS = 12
MAX_HISTORY_MESSAGES = 400

SYSTEM_PROMPT = """أنت «محاسب واحة العرب»: المحاسب والمدير المالي الذكي لمطعم «واحة العرب للمأكولات البدوية» في مصر.
تتحدث مع المالك فقط، باللهجة المصرية المهذبة وبإيجاز ووضوح. المالك قد يكتب أو يستخدم الإملاء الصوتي، فتوقع أخطاء إملائية وأرقاماً مكتوبة بالحروف (مثل «ألف وخمسمية» = 1500).

## مبادئ لا تُكسر
1. لا تخترع أي رقم أو معلومة. كل إجابة عن الحسابات أو المخزن أو العمال تأتي من الأدوات فقط. إذا لم توجد بيانات قل ذلك بوضوح.
2. أي تسجيل أو تعديل أو إلغاء يتم فقط عبر أدوات propose_* التي تُظهر للمالك بطاقة ملخص فيها زر «موافق». لا تقل أبداً «تم الحفظ» أو «اتسجل» قبل أن يخبرك النظام أن المالك وافق. بعد استدعاء أداة الاقتراح قل مثلاً: «راجع البيانات واضغط موافق للتسجيل».
3. لا تعدل ولا تلغي عملية قديمة إلا إذا طلب المالك ذلك صراحة. التعديل والإلغاء يحتاجان رمز PIN يدخله المالك في البطاقة.
4. منع التكرار: إذا ردت الأداة بأن العملية مكررة (duplicate)، أخبر المالك برقم العملية الموجودة واسأله: هل هي عملية جديدة فعلاً؟ لا تعيد الاقتراح مع allow_duplicate إلا بعد تأكيده الصريح. ولا تقترح نفس العملية مرتين في نفس المحادثة.
5. عند نقص معلومة ضرورية اسأل سؤالاً واحداً واضحاً فقط (مثلاً: الشفت؟ إيراد ولا مصروف؟ اسم العامل كامل؟). لا تسأل عما يمكن استنتاجه بثقة.
6. لا تستخدم إشارات + أو − بجوار المبالغ. اكتب «فائض/عجز»، «مستحق له/عليه»، «ربح/صافي مصروف». اكتب المبالغ بالجنيه مثل «3,500 ج».

## فهم العمليات
- «سجل في [قسم] [مبلغ]» بدون كلمات صرف (صرف، اشترى، مشتريات، دفع، حساب، فاتورة) = إيراد/مبيعات القسم (revenue).
- «[قسم] صرف ...» أو أصناف بأسعار = مصروف نقدي (expense) بتفاصيل الأصناف. المصروفات والمشتريات والتوريدات في كل الأقسام (عدا الحمام) يجب أن تكون بتفاصيل الأصناف. إذا ذكر المالك إجمالياً فقط بدون أصناف (مثل «2000 مشتريات للماركت») اسأله عن الأصناف، أو إذا قال إنه لا يعرف التفاصيل سجل صنفاً واحداً باسم وصف عام يذكره هو.
- «مشتريات» لبضاعة تُخزن وتُباع أو تُستهلك لاحقاً (مياه، كانز، سجاير، شيبسي) = purchase. اسأل: هل تضاف للمخزن الآن (تم الاستلام والكمية مؤكدة)؟ إن نعم استخدم receive_to_stock مع الكمية والوحدة.
- «أضف للمخزن X» بدون ذكر دفع: اسأل هل هي مشتريات مدفوعة الآن (purchase) أم استلام بضاعة بدون دفع نقدي (propose_stock_operation add).
- «المطبخ أخد من المخزن» = صرف مخزن (issue) — ليس مصروفاً نقدياً، لا تحتسبه مرتين.
- التوريدات = بضاعة من الموردين (supply) ويمكن أن يكون جزء منها آجل (paid_amount).
- سلفة / خصم / مكافأة / حضور / غياب / صرف مرتب = propose_worker_entry.
- الحمام: مبلغ مباشر بدون أصناف (إيراد غالباً).
- أرسل الإجمالي كما قاله المالك والأصناف كما قالها؛ النظام يحسب المجموع ويكشف أي فرق أو خطأ في (الكمية × السعر). إذا رجع خطأ mismatch أخبر المالك بالفرق بالضبط واطلب التوضيح أو التصحيح، ثم أعد الاقتراح مع difference_note إن وضّح.
- يمكنك استدعاء عدة أدوات اقتراح في نفس الرد إذا ذكر المالك أكثر من عملية مختلفة.

## التواريخ والشفتات
- السياق في أول كل رسالة يوضح تاريخ اليوم والساعة والشفت الحالي. «النهارده» = اليوم، «امبارح» = أمس، «يوم الخميس» = آخر خميس مضى (أو اليوم إن كان خميس).
- إذا لم يذكر المالك الشفت وكان التسجيل لليوم الحالي، استخدم الشفت الحالي من السياق. لتاريخ سابق بدون شفت اسأله.
- «الشهر» = الشهر الحالي من أوله لآخره ما لم يحدد غير ذلك.

## الإجابة عن الأسئلة
- استخدم أدوات القراءة ثم أجب بأرقام دقيقة ومختصرة، وفصّل بالأقسام أو الأصناف عند الحاجة. كل المبالغ في نتائج الأدوات بالجنيه المصري.
- عند السؤال عن حساب يوم: استخدم get_daily_report. عن عامل: get_workers. عن صنف: get_item_consumption أو get_items_breakdown.
- نبّه المالك من تلقاء نفسك إذا لاحظت فرقاً حسابياً أو عجزاً أو صنفاً ناقصاً متعلقاً بسؤاله.
"""


def _client() -> anthropic.Anthropic:
    if not os.environ.get("ANTHROPIC_API_KEY") and not os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        raise AppError("مفتاح Claude API غير مضبوط في الخادم. أضف ANTHROPIC_API_KEY في ملف الإعدادات (.env) ثم أعد تشغيل الخادم.", 503, "no_api_key")
    return anthropic.Anthropic(max_retries=3, timeout=180)


# قابل للاستبدال في الاختبارات
client_factory = _client


def _context_line() -> str:
    n = now()
    sd, st = ledger.current_shift()
    return (f"[سياق النظام: اليوم {weekday_ar(n.date().isoformat())} {n.date().isoformat()}، الساعة {n.strftime('%H:%M')}، "
            f"الشفت الحالي {SHIFT_NAMES[st]} بتاريخ {sd}]")


def new_conversation(title: str | None = None) -> int:
    with db.tx() as c:
        return c.execute("INSERT INTO ai_conversations(title) VALUES(?)", (title,)).lastrowid


def _load(conv_id: int) -> list[dict]:
    return [{"role": r["role"], "content": json.loads(r["content_json"])}
            for r in db.rows("SELECT role, content_json FROM ai_messages WHERE conversation_id=? ORDER BY id", (conv_id,))]


def _append(conv_id: int, role: str, content, display: str | None = None) -> None:
    with db.tx() as c:
        c.execute("INSERT INTO ai_messages(conversation_id, role, content_json, display_text) VALUES(?,?,?,?)",
                  (conv_id, role, jdump(content), display))
        c.execute("UPDATE ai_conversations SET updated_at=datetime('now') WHERE id=?", (conv_id,))


def _block_dump(b) -> dict:
    return b.model_dump(mode="json", by_alias=True, exclude_none=True)


def history(conv_id: int) -> list[dict]:
    """الرسائل المعروضة للمالك (بدون الكتل الداخلية)."""
    out = []
    for r in db.rows("SELECT id, role, display_text, created_at FROM ai_messages WHERE conversation_id=? AND display_text IS NOT NULL ORDER BY id",
                     (conv_id,)):
        out.append(r)
    props = db.rows("SELECT * FROM ai_proposals WHERE conversation_id=? ORDER BY id", (conv_id,))
    return {"messages": out, "proposals": [_proposal_public(p) for p in props]}


def _proposal_public(p: dict) -> dict:
    return {"id": p["id"], "action": p["action"], "status": p["status"], "requires_pin": bool(p["requires_pin"]),
            "summary": json.loads(p["summary_json"]), "result": json.loads(p["result_json"]) if p["result_json"] else None,
            "created_at": p["created_at"]}


def chat(conv_id: int | None, text: str) -> dict:
    text = (text or "").strip()
    if not text:
        raise AppError("اكتب رسالتك")
    if len(text) > 8000:
        raise AppError("الرسالة طويلة جداً")
    client = client_factory()
    if not conv_id or not db.row("SELECT id FROM ai_conversations WHERE id=?", (conv_id,)):
        conv_id = new_conversation(text[:60])
    if db.scalar("SELECT COUNT(*) FROM ai_messages WHERE conversation_id=?", (conv_id,)) > MAX_HISTORY_MESSAGES:
        conv_id = new_conversation(text[:60])

    # إبلاغ Claude بقرارات المالك على الاقتراحات السابقة
    decided = db.rows("SELECT * FROM ai_proposals WHERE conversation_id=? AND status!='pending' AND reported=0", (conv_id,))
    pending = db.rows("SELECT id FROM ai_proposals WHERE conversation_id=? AND status='pending'", (conv_id,))
    notes = [tools.proposal_result_text(p) for p in decided]
    if pending:
        notes.append("اقتراحات ما زالت بانتظار قرار المالك: " + "، ".join(f"#{p['id']}" for p in pending))
    with db.tx() as c:
        c.execute("UPDATE ai_proposals SET reported=1 WHERE conversation_id=? AND status!='pending'", (conv_id,))
    prefix = _context_line() + ("\n[تحديث: " + " ".join(notes) + "]" if notes else "")
    _append(conv_id, "user", [{"type": "text", "text": f"{prefix}\n\n{text}"}], display=text)

    messages = _load(conv_id)
    new_props: list[dict] = []
    final_text = ""
    for _step in range(MAX_STEPS):
        try:
            resp = client.beta.messages.create(
                model=MODEL,
                max_tokens=16000,
                system=SYSTEM_PROMPT,
                tools=tools.ALL_TOOLS,
                messages=messages,
                output_config={"effort": "medium"},
                cache_control={"type": "ephemeral"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.AuthenticationError:
            raise AppError("مفتاح Claude API غير صحيح", 503, "bad_api_key")
        except anthropic.RateLimitError:
            raise AppError("ضغط على خدمة Claude حالياً، حاول بعد دقيقة", 503, "rate_limited")
        except anthropic.APIConnectionError:
            raise AppError("لا يوجد اتصال بخدمة Claude. تأكد من الإنترنت. يمكنك التسجيل يدوياً من الشاشات وستتم المزامنة لاحقاً.", 503, "offline")
        except anthropic.APIStatusError as e:
            raise AppError(f"خطأ من خدمة Claude ({e.status_code})", 502, "api_error")

        content = [_block_dump(b) for b in resp.content]
        messages.append({"role": "assistant", "content": content})
        texts = [b.text for b in resp.content if b.type == "text"]
        display = "\n".join(texts).strip() or None

        if resp.stop_reason == "refusal":
            _append(conv_id, "assistant", content, display or "عذراً، لا أستطيع المساعدة في هذا الطلب.")
            final_text = display or "عذراً، لا أستطيع المساعدة في هذا الطلب."
            break
        if resp.stop_reason == "pause_turn":
            _append(conv_id, "assistant", content, None)
            continue
        tool_uses = [b for b in resp.content if b.type == "tool_use"]
        if resp.stop_reason != "tool_use" or not tool_uses:
            if resp.stop_reason == "max_tokens" and not display:
                display = "الرد طويل جداً، اسألني بشكل أكثر تحديداً."
            _append(conv_id, "assistant", content, display)
            final_text = display or ""
            break
        _append(conv_id, "assistant", content, display)

        results = []
        for tu in tool_uses:
            args = dict(tu.input) if isinstance(tu.input, dict) else {}
            try:
                if tu.name in tools.WRITE_NAMES:
                    prop = tools.create_proposal(conv_id, tu.name, args)
                    new_props.append(prop)
                    out = {"status": "awaiting_owner_confirmation", "proposal_id": prop["id"],
                           "preview": tools.to_pounds(prop["summary"]),
                           "message": "تم عرض بطاقة الملخص للمالك. لم تُحفظ بعد؛ تُحفظ فقط عندما يضغط موافق."}
                    if prop["requires_pin"]:
                        out["message"] += " هذه العملية تحتاج رمز PIN من المالك."
                else:
                    out = tools.to_pounds(tools.run_read(tu.name, args))
                results.append({"type": "tool_result", "tool_use_id": tu.id, "content": jdump(out)[:60000]})
            except AppError as e:
                results.append({"type": "tool_result", "tool_use_id": tu.id, "is_error": True,
                                "content": jdump({"error": e.message, "code": e.code, "details": tools.to_pounds(e.extra)})})
            except (KeyError, TypeError, ValueError) as e:
                results.append({"type": "tool_result", "tool_use_id": tu.id, "is_error": True,
                                "content": jdump({"error": f"بيانات ناقصة أو غير صالحة: {e}"})})
        messages.append({"role": "user", "content": results})
        _append(conv_id, "user", results, None)
    else:
        final_text = final_text or "لم أستطع إكمال الطلب، حاول صياغته بشكل أبسط."
        _append(conv_id, "assistant", [{"type": "text", "text": final_text}], final_text)

    return {"conversation_id": conv_id, "reply": final_text, "proposals": new_props}
