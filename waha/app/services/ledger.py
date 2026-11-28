"""العمليات المالية والشفتات.

القاعدة الذهبية لمنع الاحتساب المزدوج:
  * النقدية تُحسب فقط من جدول transactions (paid_amount).
  * حركات المخزن (صرف للمطبخ، تحويل، جرد) لا تؤثر على النقدية أبداً.
  * شراء المخزون يُسجل مرة واحدة كعملية مالية، والإضافة للمخزن حركة مرتبطة بها بدون مبلغ نقدي جديد.
"""
from __future__ import annotations

import hashlib
import json

from .. import db
from ..util import (
    AppError,
    KIND_NAMES,
    SHIFT_NAMES,
    jdump,
    money,
    normalize_ar,
    now,
    now_iso,
    parse_date,
    parse_time,
    to_cents,
    to_qty,
)
from . import audit

# الأنواع المسموح بها لكل قسم
KIND_RULES = {
    "kitchen": {"revenue", "expense", "purchase", "cash_drop"},
    "market": {"revenue", "expense", "purchase", "cash_drop"},
    "cigarettes": {"revenue", "expense", "purchase", "cash_drop"},
    "buffet": {"revenue", "expense", "purchase", "cash_drop"},
    "main_store": {"expense", "purchase", "supply"},
    "bathroom": {"revenue", "expense", "cash_drop"},
    "supplies": {"supply", "purchase", "expense"},
    "expenses": {"expense"},
    "workers": {"advance", "salary"},
}
# أنواع تحتاج تفاصيل أصناف في الأقسام التي تشترط الأصناف
ITEMIZED_KINDS = {"expense", "purchase", "supply"}
# المخزن الافتراضي لاستلام مشتريات كل قسم
DEPT_LOCATION = {
    "kitchen": "kitchen",
    "market": "market",
    "cigarettes": "cigarettes",
    "buffet": "buffet",
    "main_store": "main_store",
    "supplies": "main_store",
}

TOLERANCE = 100  # قرش: فرق التقريب المسموح في حساب الكمية × السعر داخل الصنف


# ---------------- الأقسام ----------------
def departments() -> list[dict]:
    return db.rows("SELECT * FROM departments ORDER BY sort_order")


def resolve_department(value) -> dict:
    if value is None or value == "":
        raise AppError("القسم مطلوب")
    if isinstance(value, int) or str(value).isdigit():
        d = db.row("SELECT * FROM departments WHERE id=?", (int(value),))
        if d:
            return d
    v = normalize_ar(str(value)).replace("ال", "", 1) if str(value).startswith("ال") else normalize_ar(str(value))
    for d in departments():
        names = {d["code"], normalize_ar(d["name"]), normalize_ar(d["name"]).removeprefix("ال")}
        if normalize_ar(str(value)) in names or v in names:
            return d
    aliases = {
        "سجائر": "cigarettes", "سجاير": "cigarettes", "دخان": "cigarettes",
        "مخزن": "main_store", "المخزن": "main_store", "مخزن كبير": "main_store",
        "حمام": "bathroom", "حمامات": "bathroom", "دوره مياه": "bathroom",
        "توريد": "supplies", "توريدات": "supplies",
        "مصروفات": "expenses", "مصاريف": "expenses", "مصروف": "expenses",
        "عمال": "workers", "عماله": "workers",
        "ماركت": "market", "سوبر ماركت": "market",
        "بوفيه": "buffet", "كافتيريا": "buffet",
        "مطبخ": "kitchen",
    }
    code = aliases.get(normalize_ar(str(value)).removeprefix("ال")) or aliases.get(normalize_ar(str(value)))
    if code:
        return db.row("SELECT * FROM departments WHERE code=?", (code,))
    raise AppError(f"قسم غير معروف: {value}")


def resolve_location(value) -> dict:
    if not value:
        raise AppError("المخزن مطلوب")
    for l in db.rows("SELECT * FROM locations"):
        if str(value) in (l["code"], str(l["id"])) or normalize_ar(str(value)) in (
            normalize_ar(l["name"]),
            normalize_ar(l["name"]).replace("مخزن ", ""),
        ):
            return l
    # السماح باسم القسم (مثلاً "المطبخ" => مخزن المطبخ)
    try:
        d = resolve_department(value)
        code = DEPT_LOCATION.get(d["code"])
        if code:
            return db.row("SELECT * FROM locations WHERE code=?", (code,))
    except AppError:
        pass
    raise AppError(f"مخزن غير معروف: {value}")


# ---------------- الموردين ----------------
def get_or_create_supplier(conn, name: str | None) -> int | None:
    if not name or not str(name).strip():
        return None
    name = str(name).strip()
    r = conn.execute("SELECT id FROM suppliers WHERE name=? COLLATE NOCASE", (name,)).fetchone()
    if r:
        return r[0]
    norm = normalize_ar(name)
    for s in conn.execute("SELECT id,name FROM suppliers").fetchall():
        if normalize_ar(s["name"]) == norm:
            return s["id"]
    cur = conn.execute("INSERT INTO suppliers(name) VALUES(?)", (name,))
    audit.log(conn, "supplier", cur.lastrowid, "create", after={"name": name}, summary=f"مورد جديد: {name}")
    return cur.lastrowid


# ---------------- الشفتات ----------------
def setting(key: str, default: str = "") -> str:
    v = db.scalar("SELECT value FROM settings WHERE key=?", (key,))
    return v if v is not None else default


def current_shift() -> tuple[str, str]:
    """يحدد الشفت الحالي حسب الساعة وإعدادات الشفتات. شفت الليل بعد منتصف الليل يتبع تاريخ اليوم السابق."""
    import datetime as dt

    n = now()
    t = n.strftime("%H:%M")
    ds, de = setting("day_shift_start", "08:00"), setting("day_shift_end", "20:00")
    if ds <= t < de:
        return n.date().isoformat(), "day"
    if t < ds:
        return (n.date() - dt.timedelta(days=1)).isoformat(), "night"
    return n.date().isoformat(), "night"


def normalize_shift_type(value) -> str:
    if value in ("day", "night"):
        return value
    v = normalize_ar(str(value or ""))
    if "نهار" in v or "صباح" in v or v == "day":
        return "day"
    if "ليل" in v or "مسا" in v or v == "night":
        return "night"
    raise AppError("حدد الشفت: نهار أو ليل")


def get_or_create_shift(conn, shift_date: str, shift_type: str) -> dict:
    r = conn.execute("SELECT * FROM shifts WHERE shift_date=? AND shift_type=?", (shift_date, shift_type)).fetchone()
    if r:
        return dict(r)
    start = setting(f"{shift_type}_shift_start")
    end = setting(f"{shift_type}_shift_end")
    cur = conn.execute(
        "INSERT INTO shifts(shift_date,shift_type,start_time,end_time) VALUES(?,?,?,?)",
        (shift_date, shift_type, start, end),
    )
    s = dict(conn.execute("SELECT * FROM shifts WHERE id=?", (cur.lastrowid,)).fetchone())
    audit.log(conn, "shift", s["id"], "create", after=s, summary=f"فتح {SHIFT_NAMES[shift_type]} {shift_date}")
    return s


def open_shift(shift_date, shift_type, start_time=None, end_time=None, opening_cash=None, notes=None, source="ui") -> dict:
    shift_date = parse_date(shift_date)
    shift_type = normalize_shift_type(shift_type)
    with db.tx() as c:
        s = get_or_create_shift(c, shift_date, shift_type)
        before = dict(s)
        updates = {}
        if start_time:
            updates["start_time"] = parse_time(start_time)
        if end_time:
            updates["end_time"] = parse_time(end_time)
        if opening_cash not in (None, ""):
            updates["opening_cash"] = to_cents(opening_cash)
        if notes is not None:
            updates["notes"] = notes
        if updates:
            if s["status"] == "closed":
                raise AppError("الشفت مغلق. أعد فتحه أولاً لتعديله.", 409, "shift_closed")
            sets = ", ".join(f"{k}=?" for k in updates)
            c.execute(f"UPDATE shifts SET {sets}, version=version+1 WHERE id=?", (*updates.values(), s["id"]))
            s = dict(c.execute("SELECT * FROM shifts WHERE id=?", (s["id"],)).fetchone())
            audit.log(c, "shift", s["id"], "update", before=before, after=s, source=source, summary="تعديل بيانات الشفت")
    return s


def close_shift(shift_id: int, counted_cash=None, notes=None, source="ui") -> dict:
    with db.tx() as c:
        s = c.execute("SELECT * FROM shifts WHERE id=?", (shift_id,)).fetchone()
        if not s:
            raise AppError("الشفت غير موجود", 404)
        s = dict(s)
        if s["status"] == "closed":
            raise AppError("الشفت مغلق بالفعل", 409, "already_closed")
        counted = to_cents(counted_cash) if counted_cash not in (None, "") else None
        c.execute(
            "UPDATE shifts SET status='closed', counted_cash=?, notes=COALESCE(?,notes), closed_at=?, "
            "end_time=COALESCE(end_time,?), version=version+1 WHERE id=?",
            (counted, notes, now_iso(), now().strftime("%H:%M"), shift_id),
        )
        after = dict(c.execute("SELECT * FROM shifts WHERE id=?", (shift_id,)).fetchone())
        audit.log(c, "shift", shift_id, "close", before=s, after=after, source=source,
                  summary=f"إغلاق {SHIFT_NAMES[s['shift_type']]} {s['shift_date']}")
    return after


def reopen_shift(shift_id: int, source="ui") -> dict:
    with db.tx() as c:
        s = c.execute("SELECT * FROM shifts WHERE id=?", (shift_id,)).fetchone()
        if not s:
            raise AppError("الشفت غير موجود", 404)
        s = dict(s)
        if s["status"] == "open":
            raise AppError("الشفت مفتوح بالفعل", 409)
        c.execute("UPDATE shifts SET status='open', closed_at=NULL, version=version+1 WHERE id=?", (shift_id,))
        after = dict(c.execute("SELECT * FROM shifts WHERE id=?", (shift_id,)).fetchone())
        audit.log(c, "shift", shift_id, "reopen", before=s, after=after, source=source,
                  summary=f"إعادة فتح {SHIFT_NAMES[s['shift_type']]} {s['shift_date']}")
    return after


def list_shifts(date_from: str | None = None, date_to: str | None = None, limit: int = 60) -> list[dict]:
    sql = "SELECT * FROM shifts"
    params: list = []
    if date_from and date_to:
        sql += " WHERE shift_date BETWEEN ? AND ?"
        params = [date_from, date_to]
    sql += " ORDER BY shift_date DESC, CASE shift_type WHEN 'night' THEN 0 ELSE 1 END LIMIT ?"
    return db.rows(sql, (*params, limit))


# ---------------- التحقق من العملية ----------------
def _norm_item(raw: dict, idx: int) -> dict:
    name = str(raw.get("name") or "").strip()
    if not name:
        raise AppError(f"اسم الصنف رقم {idx + 1} مطلوب")
    qty = to_qty(raw.get("quantity"))
    unit_price = to_cents(raw["unit_price"]) if raw.get("unit_price") not in (None, "") else None
    total = to_cents(raw["total"]) if raw.get("total") not in (None, "") else None
    if total is None:
        if qty is not None and unit_price is not None:
            total = int(round(qty * unit_price))
        else:
            raise AppError(f"حدد إجمالي الصنف «{name}» أو الكمية وسعر الوحدة")
    elif qty is not None and unit_price is not None:
        calc = int(round(qty * unit_price))
        if abs(calc - total) > TOLERANCE:
            raise AppError(
                f"خطأ حسابي في الصنف «{name}»: {qty:g} × {money(unit_price)} = {money(calc)} وليس {money(total)}",
                code="item_math",
                extra={"item": name, "calculated": calc, "given": total},
            )
    elif qty and unit_price is None:
        unit_price = int(round(total / qty))
    return {
        "name": name,
        "quantity": qty,
        "unit": (raw.get("unit") or None),
        "unit_price": unit_price,
        "total": total,
        "description": raw.get("description") or None,
        "supplier_name": raw.get("supplier") or raw.get("supplier_name") or None,
        "notes": raw.get("notes") or None,
        "inventory_item_id": raw.get("inventory_item_id"),
    }


def validate(conn, data: dict, internal: bool = False) -> dict:
    """يتحقق من بيانات العملية ويعيدها بصيغة موحدة (بالقروش)."""
    dept = resolve_department(data.get("department"))
    kind = data.get("kind")
    if kind not in KIND_NAMES:
        raise AppError("نوع العملية غير معروف (إيراد / مصروف / شراء مخزون / توريد / سلفة / راتب / توريد نقدية)")
    if kind not in KIND_RULES[dept["code"]]:
        allowed = "، ".join(KIND_NAMES[k] for k in sorted(KIND_RULES[dept["code"]]))
        raise AppError(f"لا يمكن تسجيل «{KIND_NAMES[kind]}» في {dept['name']}. المسموح: {allowed}")
    if kind in ("advance", "salary") and not internal:
        raise AppError("السلف والرواتب تُسجل من ملف العامل حتى تُخصم من رصيده")

    items = [_norm_item(it, i) for i, it in enumerate(data.get("items") or [])]
    items_total = sum(i["total"] for i in items)
    total = to_cents(data["total"]) if data.get("total") not in (None, "") else None
    if total is None:
        if not items:
            raise AppError("المبلغ الإجمالي مطلوب")
        total = items_total
    if total == 0 and kind != "revenue":
        raise AppError("المبلغ لا يمكن أن يكون صفراً")

    if dept["requires_items"] and kind in ITEMIZED_KINDS and not items:
        raise AppError(
            f"{dept['name']}: يجب تسجيل تفاصيل الأصناف (اسم الصنف والمبلغ) وليس الإجمالي فقط",
            code="items_required",
        )

    diff = total - items_total if items else 0
    difference_note = (data.get("difference_note") or "").strip() or None
    if items and diff != 0 and not difference_note:
        raise AppError(
            f"مجموع الأصناف {money(items_total)} لا يساوي الإجمالي {money(total)}. "
            f"الفرق {money(diff)} {'زيادة في الإجمالي' if diff > 0 else 'زيادة في الأصناف'}. "
            "وضّح سبب الفرق أو صحح الأرقام.",
            code="mismatch",
            extra={"total": total, "items_total": items_total, "difference_amount": abs(diff)},
        )

    paid = total
    if data.get("paid_amount") not in (None, ""):
        paid = to_cents(data["paid_amount"])
        if paid > total:
            raise AppError("المدفوع لا يمكن أن يكون أكبر من الإجمالي")
        if paid < total and kind not in ("supply", "purchase"):
            raise AppError("الدفع الآجل مسموح فقط في المشتريات والتوريدات")
    if kind == "revenue":
        paid = total

    shift_date = parse_date(data.get("shift_date") or data.get("date"))
    shift_type = normalize_shift_type(data.get("shift_type")) if data.get("shift_type") else None
    if not shift_type:
        cd, ct = current_shift()
        if shift_date == cd:
            shift_type = ct
        else:
            raise AppError("حدد الشفت: نهار أو ليل", code="shift_required")

    receive = bool(data.get("receive_to_stock")) and kind in ("purchase", "supply")
    location = None
    if receive:
        loc_val = data.get("stock_location") or DEPT_LOCATION.get(dept["code"]) or "main_store"
        location = resolve_location(loc_val)
        for it in items:
            if not it["quantity"]:
                raise AppError(f"لإضافة «{it['name']}» للمخزن يجب تحديد الكمية المستلمة")
            if not it["unit"]:
                raise AppError(f"حدد وحدة القياس للصنف «{it['name']}» (كيلو، كرتونة، قطعة...)")

    return {
        "dept": dept,
        "kind": kind,
        "total": total,
        "items": items,
        "items_total": items_total,
        "paid_amount": paid,
        "difference_note": difference_note,
        "description": (data.get("description") or "").strip() or None,
        "supplier": (data.get("supplier") or "").strip() or None,
        "notes": (data.get("notes") or "").strip() or None,
        "shift_date": shift_date,
        "shift_type": shift_type,
        "receive": receive,
        "location": location,
        "create_missing_items": data.get("create_missing_items", True),
        "worker_id": data.get("worker_id"),
    }


def fingerprint(v: dict) -> str:
    parts = [
        v["shift_date"], v["shift_type"], v["dept"]["code"], v["kind"], str(v["total"]),
        "|".join(sorted(f"{normalize_ar(i['name'])}:{i['total']}" for i in v["items"])),
        str(v.get("worker_id") or ""),
    ]
    return hashlib.sha256("#".join(parts).encode()).hexdigest()[:32]


# ---------------- اللقطات ----------------
def snapshot(conn, txn_id: int) -> dict:
    t = conn.execute("SELECT * FROM transactions WHERE id=?", (txn_id,)).fetchone()
    if not t:
        raise AppError("العملية غير موجودة", 404)
    t = dict(t)
    t["items"] = [dict(r) for r in conn.execute(
        "SELECT * FROM transaction_items WHERE transaction_id=? ORDER BY sort_order, id", (txn_id,))]
    movs = [dict(r) for r in conn.execute(
        "SELECT id, location_code, item_id, quantity FROM (SELECT m.id, l.code AS location_code, m.item_id, m.quantity "
        "FROM stock_movements m JOIN locations l ON l.id=m.to_location_id "
        "WHERE m.transaction_id=? AND m.status='active' AND m.type='in')", (txn_id,))]
    t["received_location"] = movs[0]["location_code"] if movs else None
    return t


def get_transaction(txn_id: int) -> dict:
    t = snapshot(db.get_conn(), txn_id)
    return decorate(t)


def decorate(t: dict) -> dict:
    d = db.row("SELECT code,name FROM departments WHERE id=?", (t["department_id"],))
    s = db.row("SELECT shift_date, shift_type, status FROM shifts WHERE id=?", (t["shift_id"],))
    t["department_code"], t["department_name"] = d["code"], d["name"]
    t["shift_date"], t["shift_type"] = s["shift_date"], s["shift_type"]
    t["shift_name"] = SHIFT_NAMES[s["shift_type"]]
    t["shift_status"] = s["status"]
    t["kind_name"] = KIND_NAMES[t["kind"]]
    if t.get("supplier_id"):
        t["supplier_name"] = db.scalar("SELECT name FROM suppliers WHERE id=?", (t["supplier_id"],))
    if t.get("worker_id"):
        t["worker_name"] = db.scalar("SELECT name FROM workers WHERE id=?", (t["worker_id"],))
    t["credit_amount"] = t["total"] - t["paid_amount"]
    return t


# ---------------- الإنشاء ----------------
def _insert_items_and_stock(conn, txn_id: int, v: dict, source: str) -> None:
    from . import inventory

    for idx, it in enumerate(v["items"]):
        inv_id = it.get("inventory_item_id")
        if v["receive"]:
            inv = inventory.find_item(conn, it["name"])
            if not inv:
                if not v["create_missing_items"]:
                    raise AppError(f"الصنف «{it['name']}» غير موجود في المخزن")
                inv = inventory.create_item_conn(conn, {
                    "name": it["name"], "unit": it["unit"], "purchase_price": it["unit_price"] / 100 if it["unit_price"] else 0,
                    "supplier": it["supplier_name"] or v["supplier"],
                }, source=source)
            inv_id = inv["id"]
        conn.execute(
            "INSERT INTO transaction_items(transaction_id,name,quantity,unit,unit_price,total,description,supplier_name,notes,inventory_item_id,sort_order) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (txn_id, it["name"], it["quantity"], it["unit"], it["unit_price"], it["total"], it["description"],
             it["supplier_name"], it["notes"], inv_id, idx),
        )
        if v["receive"]:
            inventory.move_conn(conn, {
                "item_id": inv_id, "type": "in", "quantity": it["quantity"],
                "to_location_id": v["location"]["id"], "unit_cost": it["unit_price"] or 0,
                "transaction_id": txn_id, "move_date": v["shift_date"],
                "note": f"استلام مشتريات عملية #{txn_id}",
            }, source=source, update_price=True)


def create_transaction(data: dict, source: str = "ui", client_uuid: str | None = None, internal: bool = False) -> dict:
    client_uuid = client_uuid or data.get("client_uuid")
    try:
        return _create_transaction(data, source, client_uuid, internal)
    except Replay as r:  # منع التكرار: نفس الطلب وصل مرتين (إعادة إرسال / مزامنة متزامنة)
        t = get_transaction(r.id)
        t["idempotent_replay"] = True
        return t


class Replay(Exception):
    def __init__(self, id_: int):
        self.id = id_


def check_replay(conn, table: str, client_uuid: str | None) -> None:
    """يُستدعى داخل قفل الكتابة حتى لا يمر طلبان متزامنان بنفس المعرّف."""
    if client_uuid:
        r = conn.execute(f"SELECT id FROM {table} WHERE client_uuid=?", (client_uuid,)).fetchone()
        if r:
            raise Replay(r[0])


def _create_transaction(data: dict, source: str, client_uuid: str | None, internal: bool) -> dict:
    with db.tx() as c:
        check_replay(c, "transactions", client_uuid)
        v = validate(c, data, internal=internal)
        shift = get_or_create_shift(c, v["shift_date"], v["shift_type"])
        if shift["status"] == "closed":
            raise AppError(
                f"{SHIFT_NAMES[v['shift_type']]} بتاريخ {v['shift_date']} مغلق. أعد فتحه أولاً.",
                409, "shift_closed", {"shift_id": shift["id"]},
            )
        fp = fingerprint(v)
        if not data.get("allow_duplicate"):
            dup = c.execute(
                "SELECT id, created_at FROM transactions WHERE fingerprint=? AND status='active' ORDER BY id DESC LIMIT 1",
                (fp,),
            ).fetchone()
            if dup:
                raise AppError(
                    f"يبدو أن هذه العملية مسجلة من قبل (عملية رقم {dup['id']} بتاريخ إدخال {dup['created_at']}). "
                    "لن يتم تسجيلها مرة ثانية إلا إذا أكدت أنها عملية جديدة فعلاً.",
                    409, "duplicate", {"existing_id": dup["id"]},
                )
        supplier_id = get_or_create_supplier(c, v["supplier"])
        cur = c.execute(
            "INSERT INTO transactions(client_uuid,shift_id,department_id,kind,total,items_total,paid_amount,difference_note,"
            "description,supplier_id,worker_id,txn_date,notes,source,fingerprint) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (client_uuid, shift["id"], v["dept"]["id"], v["kind"], v["total"], v["items_total"], v["paid_amount"],
             v["difference_note"], v["description"], supplier_id, v["worker_id"], v["shift_date"], v["notes"], source, fp),
        )
        tid = cur.lastrowid
        _insert_items_and_stock(c, tid, v, source)
        snap = snapshot(c, tid)
        audit.log(c, "transaction", tid, "create", after=snap, source=source,
                  summary=f"{KIND_NAMES[v['kind']]} {v['dept']['name']} {money(v['total'])}")
    return get_transaction(tid)


# ---------------- التعديل ----------------
def _data_from_snapshot(snap: dict) -> dict:
    s = db.row("SELECT shift_date, shift_type FROM shifts WHERE id=?", (snap["shift_id"],))
    return {
        "department": snap["department_id"],
        "kind": snap["kind"],
        "total": snap["total"] / 100,
        "paid_amount": snap["paid_amount"] / 100,
        "items": [
            {"name": i["name"], "quantity": i["quantity"], "unit": i["unit"],
             "unit_price": i["unit_price"] / 100 if i["unit_price"] is not None else None,
             "total": i["total"] / 100, "description": i["description"], "supplier": i["supplier_name"],
             "notes": i["notes"]}
            for i in snap["items"]
        ],
        "difference_note": snap["difference_note"],
        "description": snap["description"],
        "supplier": db.scalar("SELECT name FROM suppliers WHERE id=?", (snap["supplier_id"],)) if snap["supplier_id"] else None,
        "notes": snap["notes"],
        "shift_date": s["shift_date"],
        "shift_type": s["shift_type"],
        "receive_to_stock": bool(snap.get("received_location")),
        "stock_location": snap.get("received_location"),
        "worker_id": snap.get("worker_id"),
    }


def update_transaction(txn_id: int, changes: dict, expected_version: int | None = None, source: str = "ui",
                       action: str = "update", summary: str | None = None) -> dict:
    from . import inventory

    with db.tx() as c:
        before = snapshot(c, txn_id)
        if before["status"] != "active":
            raise AppError("لا يمكن تعديل عملية ملغاة. استرجعها أولاً من سجل المراجعة.", 409)
        if expected_version is not None and int(expected_version) != before["version"]:
            raise AppError(
                "تم تعديل هذه العملية من جهاز آخر بعد فتحك لها. راجع النسخة الحالية ثم أعد التعديل.",
                409, "conflict", {"current_version": before["version"]},
            )
        data = _data_from_snapshot(before)
        if "items" in changes and "total" not in changes and before["items_total"] == before["total"]:
            data["total"] = None  # الإجمالي يتبع الأصناف إذا كان مطابقاً لها أصلاً
        for k, val in changes.items():
            if k in ("department", "kind", "total", "paid_amount", "items", "difference_note", "description",
                     "supplier", "notes", "shift_date", "shift_type", "receive_to_stock", "stock_location"):
                data[k] = val
        if (before["kind"] in ("advance", "salary") or data["kind"] in ("advance", "salary")) and data["kind"] != before["kind"]:
            raise AppError("لا يمكن تغيير نوع عملية مرتبطة بعامل")
        if "paid_amount" not in changes and before["paid_amount"] == before["total"]:
            data["paid_amount"] = None
        v = validate(c, data, internal=True)
        shift = get_or_create_shift(c, v["shift_date"], v["shift_type"])
        old_shift = c.execute("SELECT status FROM shifts WHERE id=?", (before["shift_id"],)).fetchone()
        if shift["status"] == "closed" or old_shift["status"] == "closed":
            raise AppError("الشفت مغلق. أعد فتحه أولاً لتعديل عملياته.", 409, "shift_closed")
        # إلغاء حركات المخزن القديمة المرتبطة ثم إعادة إنشائها حسب البيانات الجديدة
        for m in c.execute("SELECT id FROM stock_movements WHERE transaction_id=? AND status='active'", (txn_id,)).fetchall():
            inventory.void_movement_conn(c, m["id"], source=source, log=False)
        c.execute("DELETE FROM transaction_items WHERE transaction_id=?", (txn_id,))
        supplier_id = get_or_create_supplier(c, v["supplier"])
        c.execute(
            "UPDATE transactions SET shift_id=?, department_id=?, kind=?, total=?, items_total=?, paid_amount=?, difference_note=?, "
            "description=?, supplier_id=?, txn_date=?, notes=?, fingerprint=?, version=version+1, updated_at=datetime('now') WHERE id=?",
            (shift["id"], v["dept"]["id"], v["kind"], v["total"], v["items_total"], v["paid_amount"], v["difference_note"],
             v["description"], supplier_id, v["shift_date"], v["notes"], fingerprint(v), txn_id),
        )
        _insert_items_and_stock(c, txn_id, v, source)
        # مزامنة قيد العامل المرتبط (سلفة / راتب)
        c.execute("UPDATE worker_entries SET amount=?, entry_date=? WHERE transaction_id=? AND status='active'",
                  (v["total"], v["shift_date"], txn_id))
        after = snapshot(c, txn_id)
        audit.log(c, "transaction", txn_id, action, before=before, after=after, source=source,
                  summary=summary or f"تعديل عملية #{txn_id}: {money(before['total'])} ← {money(after['total'])}")
    return get_transaction(txn_id)


def void_transaction(txn_id: int, reason: str, source: str = "ui", expected_version: int | None = None) -> dict:
    from . import inventory

    if not (reason or "").strip():
        raise AppError("اكتب سبب الإلغاء")
    with db.tx() as c:
        before = snapshot(c, txn_id)
        if before["status"] == "void":
            raise AppError("العملية ملغاة بالفعل", 409)
        if expected_version is not None and int(expected_version) != before["version"]:
            raise AppError("تم تعديل العملية من جهاز آخر. راجعها أولاً.", 409, "conflict")
        sh = c.execute("SELECT status FROM shifts WHERE id=?", (before["shift_id"],)).fetchone()
        if sh["status"] == "closed":
            raise AppError("الشفت مغلق. أعد فتحه أولاً لإلغاء عملياته.", 409, "shift_closed")
        for m in c.execute("SELECT id FROM stock_movements WHERE transaction_id=? AND status='active'", (txn_id,)).fetchall():
            inventory.void_movement_conn(c, m["id"], source=source, log=False)
        c.execute("UPDATE worker_entries SET status='void' WHERE transaction_id=?", (txn_id,))
        c.execute("UPDATE transactions SET status='void', void_reason=?, version=version+1, updated_at=datetime('now') WHERE id=?",
                  (reason.strip(), txn_id))
        after = snapshot(c, txn_id)
        audit.log(c, "transaction", txn_id, "void", before=before, after=after, source=source,
                  summary=f"إلغاء عملية #{txn_id} ({money(before['total'])}): {reason}")
    return get_transaction(txn_id)


def unvoid_transaction(c, txn_id: int, source: str) -> None:
    from . import inventory

    before = snapshot(c, txn_id)
    if before["status"] != "void":
        raise AppError("العملية ليست ملغاة", 409)
    c.execute("UPDATE transactions SET status='active', void_reason=NULL, version=version+1, updated_at=datetime('now') WHERE id=?", (txn_id,))
    c.execute("UPDATE worker_entries SET status='active' WHERE transaction_id=?", (txn_id,))
    # إعادة تفعيل آخر حركات مخزن تم إلغاؤها مع العملية
    for m in c.execute(
        "SELECT id FROM stock_movements WHERE transaction_id=? AND status='void' AND type='in' ORDER BY id DESC LIMIT ?",
        (txn_id, len([i for i in before["items"] if i["inventory_item_id"]])),
    ).fetchall():
        inventory.reactivate_movement_conn(c, m["id"])
    after = snapshot(c, txn_id)
    audit.log(c, "transaction", txn_id, "restore", before=before, after=after, source=source,
              summary=f"استرجاع عملية ملغاة #{txn_id}")


def restore_from_audit(audit_id: int, source: str = "ui") -> dict:
    """استرجاع عملية تم تعديلها أو إلغاؤها أو إنشاؤها بالخطأ."""
    a = db.row("SELECT * FROM audit_log WHERE id=?", (audit_id,))
    if not a:
        raise AppError("السجل غير موجود", 404)
    if a["entity"] != "transaction":
        raise AppError("الاسترجاع متاح للعمليات المالية فقط")
    if a["reverted_by"]:
        raise AppError("تم استرجاع هذا التعديل من قبل", 409)
    txn_id = a["entity_id"]
    if a["action"] == "update":
        before = json.loads(a["before_json"])
        current = snapshot(db.get_conn(), txn_id)
        if current["status"] == "void":
            raise AppError("العملية ملغاة حالياً. استرجع الإلغاء أولاً.", 409)
        data = _data_from_snapshot(before)
        data["allow_duplicate"] = True
        result = update_transaction(txn_id, data, source=source, action="restore",
                                    summary=f"استرجاع النسخة السابقة للعملية #{txn_id} من سجل المراجعة #{audit_id}")
    elif a["action"] == "void":
        with db.tx() as c:
            unvoid_transaction(c, txn_id, source)
        result = get_transaction(txn_id)
    elif a["action"] == "create":
        result = void_transaction(txn_id, f"تراجع عن إنشاء العملية (سجل #{audit_id})", source=source)
    else:
        raise AppError("هذا النوع من السجلات لا يمكن استرجاعه")
    with db.tx() as c:
        new_id = c.execute("SELECT MAX(id) FROM audit_log WHERE entity='transaction' AND entity_id=?", (txn_id,)).fetchone()[0]
        c.execute("UPDATE audit_log SET reverted_by=? WHERE id=?", (new_id, audit_id))
    return result


# ---------------- القوائم ----------------
def list_transactions(filters: dict | None = None, limit: int = 100, offset: int = 0) -> list[dict]:
    f = filters or {}
    where, params = ["1=1"], []
    if f.get("date_from"):
        where.append("t.txn_date >= ?"); params.append(parse_date(f["date_from"]))
    if f.get("date_to"):
        where.append("t.txn_date <= ?"); params.append(parse_date(f["date_to"]))
    if f.get("shift_type"):
        where.append("s.shift_type = ?"); params.append(normalize_shift_type(f["shift_type"]))
    if f.get("shift_id"):
        where.append("t.shift_id = ?"); params.append(int(f["shift_id"]))
    if f.get("department"):
        where.append("t.department_id = ?"); params.append(resolve_department(f["department"])["id"])
    if f.get("kind"):
        where.append("t.kind = ?"); params.append(f["kind"])
    if not f.get("include_void"):
        where.append("t.status='active'")
    if f.get("worker_id"):
        where.append("t.worker_id = ?"); params.append(int(f["worker_id"]))
    sql = ("SELECT t.*, d.name AS department_name, d.code AS department_code, s.shift_type, s.shift_date, sp.name AS supplier_name "
           "FROM transactions t JOIN departments d ON d.id=t.department_id JOIN shifts s ON s.id=t.shift_id "
           "LEFT JOIN suppliers sp ON sp.id=t.supplier_id WHERE " + " AND ".join(where) +
           " ORDER BY t.txn_date DESC, t.id DESC LIMIT ? OFFSET ?")
    out = db.rows(sql, (*params, limit, offset))
    ids = [t["id"] for t in out]
    items_by: dict[int, list] = {}
    if ids:
        q = ",".join("?" * len(ids))
        for it in db.rows(f"SELECT * FROM transaction_items WHERE transaction_id IN ({q}) ORDER BY sort_order, id", ids):
            items_by.setdefault(it["transaction_id"], []).append(it)
    for t in out:
        t["items"] = items_by.get(t["id"], [])
        t["kind_name"] = KIND_NAMES[t["kind"]]
        t["shift_name"] = SHIFT_NAMES[t["shift_type"]]
        t["credit_amount"] = t["total"] - t["paid_amount"]
    return out


def describe(t: dict) -> str:
    """وصف نصي مختصر للعملية (للمحادثة وواتساب)."""
    lines = [f"#{t['id']} {t['kind_name']} — {t['department_name']} — {t['shift_name']} {t['shift_date']}: {money(t['total'])}"]
    for it in t.get("items", []):
        q = f" ({it['quantity']:g} {it['unit'] or ''})" if it.get("quantity") else ""
        lines.append(f"  • {it['name']}{q}: {money(it['total'])}")
    return "\n".join(lines)
