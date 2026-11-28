"""أدوات Claude: أدوات قراءة تُنفذ فوراً، وأدوات كتابة تُنشئ «اقتراحاً» لا يُنفذ إلا بعد موافقة المالك."""
from __future__ import annotations

import json

from .. import db
from ..services import audit, inventory, ledger, reports, search, workers
from ..util import AppError, KIND_NAMES, SHIFT_NAMES, jdump, money, parse_date

MONEY_KEYS = {
    "total", "items_total", "paid_amount", "revenue", "expenses", "purchases", "purchases_paid", "supplier_credit",
    "advances", "salaries", "cash_drops", "cash_out", "net", "amount", "unit_price", "earned", "bonuses", "deductions",
    "paid", "open_advances", "salary_amount", "purchase_price", "sale_price", "stock_value", "total_value", "value",
    "credit", "credit_amount", "expense", "workers_paid", "opening_cash", "counted_cash", "expected_cash",
    "internal_consumption_value", "cash_total", "issued_value", "unit_cost", "value_difference", "revenue_difference",
    "net_day", "net_night", "total_due", "total_paid", "first", "second", "difference_amount", "calculated", "given",
}
DROP_KEYS = {"fingerprint", "client_uuid", "phone_enc", "before", "after", "before_json", "after_json"}


def to_pounds(obj, parent_key: str | None = None):
    """تحويل القروش إلى جنيهات في مخرجات الأدوات حتى يفهمها Claude مباشرة."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in DROP_KEYS:
                continue
            if k == "by_location" and isinstance(v, dict):
                out[k] = {kk: vv / 100 for kk, vv in v.items()}
            elif k == "difference" and parent_key == "metrics":
                out[k] = v / 100 if isinstance(v, (int, float)) else v
            elif k in MONEY_KEYS and isinstance(v, (int, float)) and not isinstance(v, bool):
                out[k] = round(v / 100, 2)
            else:
                out[k] = to_pounds(v, k if isinstance(v, list) else parent_key)
        return out
    if isinstance(obj, list):
        return [to_pounds(x, parent_key) for x in obj]
    return obj


ITEM_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "اسم الصنف مثل لحمة، فراخ، أرز"},
        "quantity": {"type": "number", "description": "الكمية إن ذُكرت"},
        "unit": {"type": "string", "description": "وحدة القياس: كيلو، كرتونة، قطعة، لتر، شيكارة..."},
        "unit_price": {"type": "number", "description": "سعر الوحدة بالجنيه إن ذُكر"},
        "total": {"type": "number", "description": "إجمالي الصنف بالجنيه"},
        "description": {"type": "string"},
        "supplier": {"type": "string"},
        "notes": {"type": "string"},
    },
    "required": ["name"],
}
DATE = {"type": "string", "description": "التاريخ بصيغة YYYY-MM-DD"}
SHIFT = {"type": "string", "enum": ["day", "night"], "description": "day = شفت النهار، night = شفت الليل"}
DEPT = {"type": "string", "enum": ["kitchen", "market", "cigarettes", "buffet", "main_store", "bathroom", "supplies", "expenses", "workers"],
        "description": "kitchen=المطبخ، market=الماركت، cigarettes=السجاير، buffet=البوفيه، main_store=المخزن الكبير، bathroom=الحمام، supplies=التوريدات، expenses=المصروفات، workers=العمال"}
LOC = {"type": "string", "enum": ["main_store", "kitchen", "buffet", "market", "cigarettes"], "description": "المخزن"}


def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or []}


READ_TOOLS = [
    {"name": "get_summary", "description": "ملخص مالي لفترة: الإيرادات، المصروفات، المشتريات، السلف، الرواتب، النقدية، وتفصيل الأقسام والشفتات. استخدمه لأي سؤال عن إجماليات.",
     "input_schema": _obj({"date_from": DATE, "date_to": DATE, "shift_type": SHIFT, "department": DEPT}, ["date_from", "date_to"])},
    {"name": "get_daily_report", "description": "تقرير يوم كامل مع شفت النهار وشفت الليل والمقارنة بينهما وتفاصيل الأصناف.",
     "input_schema": _obj({"date": DATE}, ["date"])},
    {"name": "get_shift_report", "description": "تقرير شفت محدد بكل عملياته والنقدية المتوقعة والفعلية.",
     "input_schema": _obj({"date": DATE, "shift_type": SHIFT}, ["date", "shift_type"])},
    {"name": "list_transactions", "description": "قائمة العمليات المالية بفلاتر. استخدمه لإيجاد رقم عملية قبل تعديلها أو إلغائها.",
     "input_schema": _obj({"date_from": DATE, "date_to": DATE, "shift_type": SHIFT, "department": DEPT,
                           "kind": {"type": "string", "enum": list(KIND_NAMES)}, "include_void": {"type": "boolean"},
                           "limit": {"type": "integer"}})},
    {"name": "get_transaction", "description": "تفاصيل عملية مالية برقمها.", "input_schema": _obj({"id": {"type": "integer"}}, ["id"])},
    {"name": "get_items_breakdown", "description": "تفصيل الأصناف التي صُرفت عليها الأموال (كمية وإجمالي) لفترة، مع فلتر قسم أو اسم صنف.",
     "input_schema": _obj({"date_from": DATE, "date_to": DATE, "department": DEPT, "item_name": {"type": "string"}, "shift_type": SHIFT},
                          ["date_from", "date_to"])},
    {"name": "get_item_consumption", "description": "استهلاك صنف (مثل اللحمة) في فترة: المشتريات النقدية والصرف من المخزن.",
     "input_schema": _obj({"item_name": {"type": "string"}, "date_from": DATE, "date_to": DATE, "department": DEPT}, ["item_name", "date_from", "date_to"])},
    {"name": "get_inventory", "description": "أرصدة المخزن وقيمته والأصناف الناقصة.",
     "input_schema": _obj({"query": {"type": "string"}, "location": LOC, "low_only": {"type": "boolean"}})},
    {"name": "get_item_ledger", "description": "كشف حركة صنف في المخزن.",
     "input_schema": _obj({"item": {"type": "string"}, "date_from": DATE, "date_to": DATE}, ["item"])},
    {"name": "get_workers", "description": "العمال وأرصدتهم: المستحق، السلف، الخصومات، المكافآت، المدفوع، الحضور والغياب. بدون اسم = كل العمال.",
     "input_schema": _obj({"name": {"type": "string"}, "date_from": DATE, "date_to": DATE})},
    {"name": "get_payroll", "description": "كشف مرتبات كل العمال لفترة (إجمالي المرتبات، السلف، أيام الغياب لكل عامل).",
     "input_schema": _obj({"date_from": DATE, "date_to": DATE}, ["date_from", "date_to"])},
    {"name": "search", "description": "بحث شامل عن صنف أو عامل أو مورد أو مبلغ أو تاريخ أو قسم أو عملية.",
     "input_schema": _obj({"query": {"type": "string"}}, ["query"])},
    {"name": "get_audit_log", "description": "سجل المراجعة (الإنشاء والتعديل والإلغاء) مع إمكانية الاسترجاع.",
     "input_schema": _obj({"transaction_id": {"type": "integer"}, "limit": {"type": "integer"}})},
    {"name": "get_alerts", "description": "تنبيهات: فروق حسابية، شفتات مفتوحة، عجز نقدية، أصناف ناقصة.", "input_schema": _obj({})},
    {"name": "compare_periods", "description": "مقارنة فترتين زمنيتين.",
     "input_schema": _obj({"first_from": DATE, "first_to": DATE, "second_from": DATE, "second_to": DATE, "department": DEPT},
                          ["first_from", "first_to", "second_from", "second_to"])},
    {"name": "get_suppliers_report", "description": "تقرير الموردين: الإجمالي والمدفوع والآجل.",
     "input_schema": _obj({"date_from": DATE, "date_to": DATE}, ["date_from", "date_to"])},
]

WRITE_TOOLS = [
    {"name": "propose_transaction",
     "description": ("اقتراح تسجيل عملية مالية (لا تُحفظ إلا بعد ضغط المالك على موافق). "
                     "kind: revenue=إيراد/مبيعات، expense=مصروف نقدي، purchase=شراء بضاعة للمخزن، supply=توريد من مورد (يسمح بآجل)، cash_drop=توريد نقدية للخزنة. "
                     "المصروفات والمشتريات والتوريدات تحتاج قائمة أصناف (عدا الحمام). أرسل total كما قاله المالك والأصناف كما قالها حتى يكشف النظام أي فرق."),
     "input_schema": _obj({
         "department": DEPT, "kind": {"type": "string", "enum": ["revenue", "expense", "purchase", "supply", "cash_drop"]},
         "shift_date": DATE, "shift_type": SHIFT,
         "total": {"type": "number", "description": "الإجمالي المعلن بالجنيه (اختياري إذا كانت الأصناف كاملة)"},
         "items": {"type": "array", "items": ITEM_SCHEMA},
         "difference_note": {"type": "string", "description": "توضيح المالك لسبب الفرق بين الإجمالي ومجموع الأصناف"},
         "paid_amount": {"type": "number", "description": "المدفوع فعلاً إذا كان جزء آجل (للمشتريات والتوريدات فقط)"},
         "supplier": {"type": "string"}, "description": {"type": "string"}, "notes": {"type": "string"},
         "receive_to_stock": {"type": "boolean", "description": "true لإضافة الأصناف للمخزن بعد تأكيد الاستلام (للمشتريات فقط، يحتاج كمية ووحدة)"},
         "stock_location": LOC,
         "allow_duplicate": {"type": "boolean", "description": "true فقط إذا أكد المالك أن العملية جديدة وليست تكراراً"},
     }, ["department", "kind", "shift_date", "shift_type"])},
    {"name": "propose_stock_operation",
     "description": ("اقتراح حركة مخزن (لا تؤثر على النقدية): add=إضافة/استلام بدون دفع نقدي، issue=صرف من المخزن لقسم (استهلاك داخلي)، "
                     "transfer=تحويل بين المخازن. إذا كانت الإضافة شراءً مدفوعاً استخدم propose_transaction بنوع purchase مع receive_to_stock."),
     "input_schema": _obj({
         "operation": {"type": "string", "enum": ["add", "issue", "transfer"]}, "item": {"type": "string"},
         "quantity": {"type": "number"}, "unit": {"type": "string", "description": "مطلوبة إذا كان الصنف جديداً"},
         "from_location": LOC, "to_location": LOC, "to_department": DEPT, "date": DATE, "shift_type": SHIFT,
         "unit_cost": {"type": "number"}, "note": {"type": "string"},
         "create_if_missing": {"type": "boolean", "description": "إنشاء الصنف إذا لم يكن موجوداً (للإضافة فقط)"},
     }, ["operation", "item", "quantity"])},
    {"name": "propose_inventory_item", "description": "اقتراح تعريف صنف جديد في المخزن.",
     "input_schema": _obj({"name": {"type": "string"}, "unit": {"type": "string"}, "code": {"type": "string"},
                           "purchase_price": {"type": "number"}, "sale_price": {"type": "number"}, "supplier": {"type": "string"},
                           "min_quantity": {"type": "number"}, "initial_quantity": {"type": "number"}, "location": LOC},
                          ["name", "unit"])},
    {"name": "propose_stock_count", "description": "اقتراح تسجيل جرد فعلي لمخزن ومقارنته بالرصيد المسجل.",
     "input_schema": _obj({"location": LOC, "date": DATE, "notes": {"type": "string"},
                           "lines": {"type": "array", "items": _obj({"item": {"type": "string"}, "actual_quantity": {"type": "number"}},
                                                                     ["item", "actual_quantity"])}},
                          ["location", "lines"])},
    {"name": "propose_receive_purchase", "description": "اقتراح تأكيد استلام مشتريات مسجلة مسبقاً وإضافتها للمخزن.",
     "input_schema": _obj({"transaction_id": {"type": "integer"}, "location": LOC}, ["transaction_id"])},
    {"name": "propose_worker_entry",
     "description": ("اقتراح قيد لعامل: attendance=حضور، absence=غياب، leave=إجازة مدفوعة، unpaid_leave=إجازة بدون أجر، "
                     "advance=سلفة (نقدية خارجة)، deduction=خصم، bonus=مكافأة، payment=صرف مستحقات/راتب (نقدية خارجة)."),
     "input_schema": _obj({"worker": {"type": "string"}, "type": {"type": "string", "enum": ["attendance", "absence", "leave", "unpaid_leave", "advance", "deduction", "bonus", "payment"]},
                           "date": DATE, "days": {"type": "number"}, "amount": {"type": "number"}, "shift_type": SHIFT,
                           "note": {"type": "string"}, "allow_duplicate": {"type": "boolean"}},
                          ["worker", "type", "date"])},
    {"name": "propose_create_worker", "description": "اقتراح إضافة عامل جديد.",
     "input_schema": _obj({"name": {"type": "string"}, "phone": {"type": "string"}, "salary_type": {"type": "string", "enum": ["daily", "monthly"]},
                           "salary_amount": {"type": "number"}, "start_date": DATE, "notes": {"type": "string"}},
                          ["name", "salary_type", "salary_amount"])},
    {"name": "propose_update_transaction",
     "description": "اقتراح تعديل عملية مالية قديمة (يتطلب موافقة المالك ورمز PIN). أرسل فقط الحقول المطلوب تغييرها؛ items تستبدل القائمة كاملة.",
     "input_schema": _obj({"id": {"type": "integer"}, "reason": {"type": "string"},
                           "changes": _obj({"department": DEPT, "kind": {"type": "string"}, "total": {"type": "number"},
                                            "items": {"type": "array", "items": ITEM_SCHEMA}, "difference_note": {"type": "string"},
                                            "paid_amount": {"type": "number"}, "supplier": {"type": "string"},
                                            "description": {"type": "string"}, "notes": {"type": "string"},
                                            "shift_date": DATE, "shift_type": SHIFT})},
                          ["id", "changes", "reason"])},
    {"name": "propose_void_transaction", "description": "اقتراح إلغاء عملية مالية (يتطلب موافقة المالك ورمز PIN). الإلغاء قابل للاسترجاع.",
     "input_schema": _obj({"id": {"type": "integer"}, "reason": {"type": "string"}}, ["id", "reason"])},
    {"name": "propose_restore", "description": "اقتراح استرجاع تعديل أو إلغاء من سجل المراجعة (يتطلب PIN).",
     "input_schema": _obj({"audit_id": {"type": "integer"}}, ["audit_id"])},
    {"name": "propose_shift_action", "description": "اقتراح فتح شفت أو إغلاقه (مع النقدية الفعلية في الدرج) أو إعادة فتحه.",
     "input_schema": _obj({"action": {"type": "string", "enum": ["open", "close", "reopen"]}, "date": DATE, "shift_type": SHIFT,
                           "opening_cash": {"type": "number"}, "counted_cash": {"type": "number"}, "start_time": {"type": "string"},
                           "end_time": {"type": "string"}, "notes": {"type": "string"}},
                          ["action", "date", "shift_type"])},
]

ALL_TOOLS = READ_TOOLS + WRITE_TOOLS
WRITE_NAMES = {t["name"] for t in WRITE_TOOLS}
PIN_ACTIONS = {"propose_update_transaction", "propose_void_transaction", "propose_restore"}


# ------------------------------------------------------------------ قراءة
def run_read(name: str, a: dict):
    if name == "get_summary":
        return reports.summary(a["date_from"], a["date_to"], a.get("shift_type"), a.get("department"))
    if name == "get_daily_report":
        r = reports.daily_report(a["date"])
        for k in ("day", "night"):
            if r[k].get("exists"):
                r[k]["transactions"] = [ledger.describe(t) for t in r[k]["transactions"]]
        return r
    if name == "get_shift_report":
        r = reports.shift_report(shift_date=a["date"], shift_type=a["shift_type"])
        if r.get("exists"):
            r["transactions"] = [ledger.describe(t) for t in r["transactions"]]
        return r
    if name == "list_transactions":
        lim = min(int(a.pop("limit", 50) or 50), 200)
        return ledger.list_transactions(a, limit=lim)
    if name == "get_transaction":
        return ledger.get_transaction(int(a["id"]))
    if name == "get_items_breakdown":
        return reports.items_breakdown(a["date_from"], a["date_to"], a.get("shift_type"), a.get("department"), a.get("item_name"))
    if name == "get_item_consumption":
        return reports.item_consumption(a["item_name"], a["date_from"], a["date_to"], a.get("department"))
    if name == "get_inventory":
        items = inventory.list_items(a.get("query"), a.get("location"), bool(a.get("low_only")))
        return {"items": items[:150], "count": len(items), "valuation": inventory.valuation()}
    if name == "get_item_ledger":
        return inventory.item_ledger(a["item"], a.get("date_from"), a.get("date_to"))
    if name == "get_workers":
        if a.get("name"):
            w = workers.require_worker(db.get_conn(), a["name"])
            full = workers.get_worker(w["id"])
            if a.get("date_from") or a.get("date_to"):
                full["period_balance"] = workers.balance(w["id"], a.get("date_from"), a.get("date_to"))
            full["entries"] = full["entries"][:40]
            return full
        return workers.list_workers()
    if name == "get_payroll":
        return workers.payroll(parse_date(a["date_from"]), parse_date(a["date_to"]))
    if name == "search":
        return search.search(a["query"], limit=30)
    if name == "get_audit_log":
        return [{k: v for k, v in r.items() if k not in ("before", "after")}
                for r in audit.list_log("transaction" if a.get("transaction_id") else None, a.get("transaction_id"), int(a.get("limit") or 30))]
    if name == "get_alerts":
        return reports.alerts()
    if name == "compare_periods":
        return reports.compare(a["first_from"], a["first_to"], a["second_from"], a["second_to"], a.get("department"))
    if name == "get_suppliers_report":
        return reports.suppliers_report(a["date_from"], a["date_to"])
    raise AppError(f"أداة غير معروفة: {name}")


# ------------------------------------------------------------------ كتابة (تنفيذ فعلي بعد الموافقة)
def execute(action: str, p: dict, client_uuid: str | None, source: str = "ai"):
    p = dict(p)
    if action == "propose_transaction":
        return {"transaction": ledger.create_transaction(p, source=source, client_uuid=client_uuid)}
    if action == "propose_stock_operation":
        return inventory.stock_operation(p, source=source, client_uuid=client_uuid)
    if action == "propose_inventory_item":
        return {"item": inventory.create_item(p, source=source)}
    if action == "propose_stock_count":
        return inventory.stock_count(p["location"], p["lines"], p.get("notes"), p.get("date"), source=source)
    if action == "propose_receive_purchase":
        return inventory.receive_purchase(int(p["transaction_id"]), p.get("location"), source=source)
    if action == "propose_worker_entry":
        return workers.add_entry(p, source=source, client_uuid=client_uuid)
    if action == "propose_create_worker":
        return {"worker": workers.create_worker(p, source=source)}
    if action == "propose_update_transaction":
        return {"transaction": ledger.update_transaction(int(p["id"]), p["changes"], p.get("expected_version"), source=source)}
    if action == "propose_void_transaction":
        return {"transaction": ledger.void_transaction(int(p["id"]), p["reason"], source=source, expected_version=p.get("expected_version"))}
    if action == "propose_restore":
        return {"transaction": ledger.restore_from_audit(int(p["audit_id"]), source=source)}
    if action == "propose_shift_action":
        st = ledger.normalize_shift_type(p["shift_type"])
        if p["action"] == "open":
            return {"shift": ledger.open_shift(p["date"], st, p.get("start_time"), p.get("end_time"), p.get("opening_cash"), p.get("notes"), source=source)}
        s = db.row("SELECT * FROM shifts WHERE shift_date=? AND shift_type=?", (parse_date(p["date"]), st))
        if not s:
            raise AppError("هذا الشفت غير موجود (لا توجد عمليات مسجلة فيه)")
        if p["action"] == "close":
            return {"shift": ledger.close_shift(s["id"], p.get("counted_cash"), p.get("notes"), source=source)}
        return {"shift": ledger.reopen_shift(s["id"], source=source)}
    raise AppError(f"عملية غير معروفة: {action}")


# ------------------------------------------------------------------ ملخص العرض
def _tx_card(t: dict, title: str) -> dict:
    lines = [["القسم", t["department_name"]], ["النوع", t["kind_name"]],
             ["الشفت", f"{t['shift_name']} — {t['shift_date']}"], ["الإجمالي", money(t["total"])]]
    if t["items"]:
        lines.append(["مجموع الأصناف", money(t["items_total"])])
    if t["total"] != t["paid_amount"]:
        lines += [["المدفوع", money(t["paid_amount"])], ["آجل", money(t["total"] - t["paid_amount"])]]
    if t.get("difference_note"):
        lines.append(["توضيح الفرق", t["difference_note"]])
    if t.get("supplier_name"):
        lines.append(["المورد", t["supplier_name"]])
    if t.get("description"):
        lines.append(["البيان", t["description"]])
    if t.get("received_location"):
        lines.append(["إضافة للمخزن", "نعم — بعد الموافقة تعتبر الكمية مستلمة"])
    items = [{"name": i["name"], "quantity": i["quantity"], "unit": i["unit"], "unit_price": i["unit_price"], "total": i["total"]}
             for i in t["items"]]
    return {"title": title, "lines": lines, "items": items, "total": t["total"]}


def summarize(action: str, p: dict, preview) -> dict:
    """بطاقة العرض قبل الحفظ، مبنية من نتيجة تنفيذ تجريبي حقيقي (تم التراجع عنه)."""
    if action == "propose_transaction":
        return _tx_card(preview["transaction"], f"تسجيل {preview['transaction']['kind_name']}")
    if action == "propose_update_transaction":
        before = ledger.get_transaction(int(p["id"]))
        card = _tx_card(preview["transaction"], f"تعديل العملية رقم {p['id']}")
        card["before"] = _tx_card(before, "قبل التعديل")
        card["lines"].append(["سبب التعديل", p.get("reason") or ""])
        return card
    if action == "propose_void_transaction":
        card = _tx_card(ledger.get_transaction(int(p["id"])), f"إلغاء العملية رقم {p['id']}")
        card["lines"].append(["سبب الإلغاء", p["reason"]])
        card["danger"] = True
        return card
    if action == "propose_restore":
        return _tx_card(preview["transaction"], f"استرجاع من سجل المراجعة #{p['audit_id']}")
    if action == "propose_stock_operation":
        m = preview["movement"]
        lines = [["العملية", m["type_name"]], ["الصنف", m["item_name"]], ["الكمية", f"{m['quantity']:g} {m['unit']}"]]
        if m.get("from_location"):
            lines.append(["من", m["from_location"]])
        if m.get("to_location"):
            lines.append(["إلى", m["to_location"]])
        if m.get("to_department"):
            lines.append(["للقسم", m["to_department"]])
        lines.append(["التاريخ", m["move_date"]])
        lines.append(["ملاحظة", "حركة مخزن فقط — لا تُحتسب كمصروف نقدي"])
        return {"title": f"{m['type_name']} مخزن", "lines": lines, "items": []}
    if action == "propose_inventory_item":
        it = preview["item"]
        return {"title": "صنف جديد في المخزن", "items": [], "lines": [
            ["الاسم", it["name"]], ["الكود", it["code"]], ["الوحدة", it["unit"]], ["سعر الشراء", money(it["purchase_price"])],
            ["سعر البيع", money(it["sale_price"])], ["الحد الأدنى", f"{it['min_quantity']:g}"], ["الرصيد الافتتاحي", f"{it['total_quantity']:g}"]]}
    if action == "propose_stock_count":
        return {"title": f"جرد {preview['location']}", "lines": [], "count_lines": preview["lines"], "items": []}
    if action == "propose_receive_purchase":
        return {"title": f"استلام مشتريات العملية #{p['transaction_id']}", "items": [],
                "lines": [["عدد الأصناف", str(preview["received_items"])], ["المخزن", preview["location"]]]}
    if action == "propose_worker_entry":
        e, b = preview["entry"], preview["balance"]
        lines = [["العامل", e["worker_name"]], ["النوع", e["type_name"]], ["التاريخ", e["entry_date"]]]
        if e["amount"]:
            lines.append(["المبلغ", money(e["amount"])])
        if e["days"]:
            lines.append(["الأيام", f"{e['days']:g}"])
        lines.append(["رصيد العامل بعد القيد", b["balance"]["text"]])
        return {"title": f"{e['type_name']} — {e['worker_name']}", "lines": lines, "items": []}
    if action == "propose_create_worker":
        w = preview["worker"]
        return {"title": "عامل جديد", "items": [], "lines": [["الاسم", w["name"]], ["نوع الراتب", w["salary_type_name"]],
                                                             ["الراتب", money(w["salary_amount"])], ["تاريخ البدء", w["start_date"]]]}
    if action == "propose_shift_action":
        s = preview["shift"]
        names = {"open": "فتح", "close": "إغلاق", "reopen": "إعادة فتح"}
        lines = [["الشفت", f"{SHIFT_NAMES[s['shift_type']]} — {s['shift_date']}"]]
        if p["action"] == "close":
            r = reports.shift_report(shift_id=s["id"])
            lines += [["النقدية المتوقعة", money(r["expected_cash"])]]
            if s["counted_cash"] is not None:
                lines += [["النقدية الفعلية", money(s["counted_cash"])], ["الفرق", r["cash_difference"]["text"]]]
        return {"title": f"{names[p['action']]} شفت", "lines": lines, "items": []}
    return {"title": action, "lines": [], "items": []}


def create_proposal(conversation_id: int, action: str, payload: dict) -> dict:
    """ينفذ العملية تجريبياً (للتحقق الكامل من الأرقام والتكرار والمخزون) ثم يتراجع، ويحفظ الاقتراح بانتظار الموافقة."""
    payload = {k: v for k, v in payload.items() if v is not None}
    if action in ("propose_update_transaction", "propose_void_transaction"):
        t = ledger.get_transaction(int(payload["id"]))
        payload["expected_version"] = t["version"]
    captured = {}
    with db.tx(dry_run=True):
        res = execute(action, payload, client_uuid=None)
        captured["summary"] = summarize(action, payload, res)
    summary = captured["summary"]
    with db.tx() as c:
        cur = c.execute("INSERT INTO ai_proposals(conversation_id,action,payload_json,summary_json,requires_pin) VALUES(?,?,?,?,?)",
                        (conversation_id, action, jdump(payload), jdump(summary), 1 if action in PIN_ACTIONS else 0))
        pid = cur.lastrowid
    return {"id": pid, "action": action, "summary": summary, "requires_pin": action in PIN_ACTIONS, "status": "pending"}


def confirm_proposal(pid: int) -> dict:
    """تنفيذ الاقتراح بعد موافقة المالك. التنفيذ مرة واحدة فقط مهما تكرر الضغط."""
    p = db.row("SELECT * FROM ai_proposals WHERE id=?", (pid,))
    if not p:
        raise AppError("الاقتراح غير موجود", 404)
    if p["status"] == "confirmed":
        return {"id": pid, "status": "confirmed", "result": json.loads(p["result_json"]), "already": True}
    if p["status"] != "pending":
        raise AppError("تم إلغاء هذا الاقتراح أو فشل من قبل", 409)
    with db.tx() as c:
        # قفل الاقتراح ذرياً حتى لا يُنفذ مرتين
        n = c.execute("UPDATE ai_proposals SET status='confirmed', decided_at=datetime('now') WHERE id=? AND status='pending'", (pid,)).rowcount
        if not n:
            raise AppError("تمت معالجة هذا الاقتراح بالفعل", 409)
        try:
            res = execute(p["action"], json.loads(p["payload_json"]), client_uuid=f"proposal-{pid}")
        except AppError:
            raise
        c.execute("UPDATE ai_proposals SET result_json=? WHERE id=?", (jdump(res), pid))
    return {"id": pid, "status": "confirmed", "result": res}


def cancel_proposal(pid: int) -> dict:
    with db.tx() as c:
        n = c.execute("UPDATE ai_proposals SET status='cancelled', decided_at=datetime('now') WHERE id=? AND status='pending'", (pid,)).rowcount
    if not n:
        raise AppError("لا يمكن إلغاء هذا الاقتراح", 409)
    return {"id": pid, "status": "cancelled"}


def mark_failed(pid: int, message: str) -> None:
    with db.tx() as c:
        c.execute("UPDATE ai_proposals SET status='failed', result_json=?, decided_at=datetime('now') WHERE id=? AND status='pending'",
                  (jdump({"error": message}), pid))


def proposal_result_text(p: dict) -> str:
    if p["status"] == "confirmed":
        res = json.loads(p["result_json"] or "{}")
        ref = ""
        if "transaction" in res:
            ref = f" (عملية رقم {res['transaction']['id']})"
        return f"المالك وافق على الاقتراح #{p['id']} وتم حفظه{ref}."
    if p["status"] == "cancelled":
        return f"المالك رفض الاقتراح #{p['id']} ولم يُحفظ."
    if p["status"] == "failed":
        return f"فشل تنفيذ الاقتراح #{p['id']}: {json.loads(p['result_json'] or '{}').get('error')}"
    return ""
