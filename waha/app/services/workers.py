"""إدارة العمال: الحضور، الغياب، الإجازات، السلف، الخصومات، المكافآت، المدفوعات، والرصيد.

حساب المستحق:
  * عامل يومي: الأجر اليومي × أيام الحضور.
  * عامل شهري: (الراتب ÷ 30) عن كل يوم من تاريخ بدء العمل حتى اليوم، ناقص أيام الغياب والإجازات بدون أجر.
الرصيد = المستحق + المكافآت − الخصومات − السلف − المبالغ المدفوعة.
السلف والمدفوعات تُسجل كعمليات مالية في قسم العمال مرة واحدة (لا تُحتسب مرتين).
"""
from __future__ import annotations

import datetime as dt

from .. import db
from ..security import decrypt, encrypt
from ..util import AppError, WORKER_ENTRY_NAMES, balance_label, money, normalize_ar, parse_date, to_cents, to_qty, today
from . import audit
from .ledger import Replay

CASH_TYPES = {"advance": "advance", "payment": "salary"}
DAY_TYPES = ("attendance", "absence", "leave", "unpaid_leave")


def _public(w: dict) -> dict:
    w = dict(w)
    w["phone"] = decrypt(w.pop("phone_enc", None))
    w["salary_type_name"] = "يومي" if w["salary_type"] == "daily" else "شهري"
    return w


def find_worker(conn, value) -> dict | None:
    if value is None or value == "":
        return None
    if isinstance(value, int) or str(value).isdigit():
        r = conn.execute("SELECT * FROM workers WHERE id=?", (int(value),)).fetchone()
        if r:
            return dict(r)
    v = str(value).strip()
    r = conn.execute("SELECT * FROM workers WHERE name=? COLLATE NOCASE", (v,)).fetchone()
    if r:
        return dict(r)
    nv = normalize_ar(v)
    matches = [dict(r) for r in conn.execute("SELECT * FROM workers WHERE active=1").fetchall()
               if normalize_ar(r["name"]) == nv or normalize_ar(r["name"]).split(" ")[0] == nv]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise AppError(f"يوجد أكثر من عامل باسم «{v}»: " + "، ".join(m["name"] for m in matches) + ". حدد الاسم كاملاً.",
                       409, "ambiguous_worker")
    return None


def require_worker(conn, value) -> dict:
    w = find_worker(conn, value)
    if not w:
        raise AppError(f"لا يوجد عامل باسم «{value}». أضفه أولاً من صفحة العمال.", 404, "worker_not_found")
    return w


def create_worker(data: dict, source: str = "ui") -> dict:
    name = str(data.get("name") or "").strip()
    if not name:
        raise AppError("اسم العامل مطلوب")
    st = data.get("salary_type")
    if st in ("يومي",):
        st = "daily"
    if st in ("شهري",):
        st = "monthly"
    if st not in ("daily", "monthly"):
        raise AppError("حدد نوع الراتب: يومي أو شهري")
    amount = to_cents(data.get("salary_amount"))
    with db.tx() as c:
        if c.execute("SELECT 1 FROM workers WHERE name=? COLLATE NOCASE", (name,)).fetchone():
            raise AppError(f"العامل «{name}» موجود بالفعل", 409, "exists")
        cur = c.execute(
            "INSERT INTO workers(name,phone_enc,salary_type,salary_amount,start_date,notes) VALUES(?,?,?,?,?,?)",
            (name, encrypt(data.get("phone")), st, amount, parse_date(data.get("start_date")), data.get("notes")),
        )
        w = dict(c.execute("SELECT * FROM workers WHERE id=?", (cur.lastrowid,)).fetchone())
        audit.log(c, "worker", w["id"], "create", after=_public(w), source=source, summary=f"عامل جديد: {name}")
    return get_worker(w["id"])


def update_worker(worker_id: int, data: dict, expected_version: int | None = None, source: str = "ui") -> dict:
    with db.tx() as c:
        before = c.execute("SELECT * FROM workers WHERE id=?", (worker_id,)).fetchone()
        if not before:
            raise AppError("العامل غير موجود", 404)
        before = dict(before)
        if expected_version is not None and int(expected_version) != before["version"]:
            raise AppError("تم تعديل بيانات العامل من جهاز آخر", 409, "conflict")
        f = {}
        if data.get("name"):
            f["name"] = data["name"].strip()
        if "phone" in data:
            f["phone_enc"] = encrypt(data.get("phone"))
        if data.get("salary_type") in ("daily", "monthly"):
            f["salary_type"] = data["salary_type"]
        if data.get("salary_amount") not in (None, ""):
            f["salary_amount"] = to_cents(data["salary_amount"])
        if data.get("start_date"):
            f["start_date"] = parse_date(data["start_date"])
        if "notes" in data:
            f["notes"] = data["notes"]
        if "active" in data:
            f["active"] = 1 if data["active"] else 0
        if f:
            sets = ", ".join(f"{k}=?" for k in f)
            c.execute(f"UPDATE workers SET {sets}, version=version+1 WHERE id=?", (*f.values(), worker_id))
            after = dict(c.execute("SELECT * FROM workers WHERE id=?", (worker_id,)).fetchone())
            audit.log(c, "worker", worker_id, "update", before=_public(before), after=_public(after), source=source,
                      summary=f"تعديل بيانات العامل {after['name']}")
    return get_worker(worker_id)


def add_entry(data: dict, source: str = "ui", client_uuid: str | None = None) -> dict:
    """قيد للعامل. السلفة وصرف المستحقات تُسجل تلقائياً كعملية نقدية في قسم العمال."""
    from . import ledger

    client_uuid = client_uuid or data.get("client_uuid")
    try:
        return _add_entry(data, source, client_uuid)
    except Replay as r:
        return {"entry": get_entry(r.id), "idempotent_replay": True}


def _add_entry(data: dict, source: str, client_uuid: str | None) -> dict:
    from . import ledger

    etype = data.get("type")
    if etype not in WORKER_ENTRY_NAMES:
        raise AppError("نوع القيد غير معروف")
    with db.tx() as c:
        ledger.check_replay(c, "worker_entries", client_uuid)
        w = require_worker(c, data.get("worker"))
        if not w["active"]:
            raise AppError(f"العامل {w['name']} غير نشط")
        d = parse_date(data.get("date"))
        days = 0.0
        amount = 0
        if etype in DAY_TYPES:
            days = to_qty(data.get("days")) or 1.0
            if days > 31:
                raise AppError("عدد الأيام غير منطقي")
            if etype == "attendance" and w["salary_type"] == "monthly":
                pass  # يُسجل للمتابعة فقط، الشهري يُحتسب تلقائياً
            other = c.execute(
                "SELECT type FROM worker_entries WHERE worker_id=? AND entry_date=? AND status='active' AND type IN "
                "('attendance','absence','leave','unpaid_leave') AND type != ?", (w["id"], d, etype)).fetchone()
            if other and days >= 1:
                raise AppError(f"مسجل للعامل {w['name']} يوم {d}: {WORKER_ENTRY_NAMES[other['type']]}. ألغِ القيد القديم أولاً.", 409, "day_conflict")
            if c.execute("SELECT 1 FROM worker_entries WHERE worker_id=? AND entry_date=? AND type=? AND status='active'",
                         (w["id"], d, etype)).fetchone():
                raise AppError(f"تم تسجيل {WORKER_ENTRY_NAMES[etype]} للعامل {w['name']} يوم {d} من قبل", 409, "duplicate")
        else:
            amount = to_cents(data.get("amount"))
            if amount <= 0:
                raise AppError("المبلغ يجب أن يكون أكبر من صفر")
        txn_id = None
        if etype in CASH_TYPES:
            if not data.get("allow_duplicate"):
                dup = c.execute("SELECT id FROM worker_entries WHERE worker_id=? AND type=? AND amount=? AND entry_date=? AND status='active'",
                                (w["id"], etype, amount, d)).fetchone()
                if dup:
                    raise AppError(f"تم تسجيل {WORKER_ENTRY_NAMES[etype]} بنفس المبلغ {money(amount)} للعامل {w['name']} اليوم (قيد #{dup['id']}). "
                                   "لن تُسجل مرة ثانية إلا بتأكيد أنها جديدة.", 409, "duplicate", {"existing_id": dup["id"]})
            t = ledger.create_transaction({
                "department": "workers", "kind": CASH_TYPES[etype], "total": amount / 100,
                "shift_date": d, "shift_type": data.get("shift_type"),
                "description": f"{WORKER_ENTRY_NAMES[etype]} — {w['name']}", "notes": data.get("note"),
                "worker_id": w["id"], "allow_duplicate": True,
            }, source=source, internal=True)
            txn_id = t["id"]
        cur = c.execute(
            "INSERT INTO worker_entries(client_uuid,worker_id,type,entry_date,days,amount,transaction_id,note,source) VALUES(?,?,?,?,?,?,?,?,?)",
            (client_uuid, w["id"], etype, d, days, amount, txn_id, data.get("note"), source),
        )
        e = dict(c.execute("SELECT * FROM worker_entries WHERE id=?", (cur.lastrowid,)).fetchone())
        desc = f"{WORKER_ENTRY_NAMES[etype]} {w['name']} " + (money(amount) if amount else f"{days:g} يوم")
        audit.log(c, "worker_entry", e["id"], "create", after=e, source=source, summary=desc)
    return {"entry": get_entry(e["id"]), "balance": balance(w["id"])}


def void_entry(entry_id: int, reason: str, source: str = "ui") -> dict:
    from . import ledger

    e = db.row("SELECT * FROM worker_entries WHERE id=?", (entry_id,))
    if not e or e["status"] != "active":
        raise AppError("القيد غير موجود أو ملغى", 404)
    if e["transaction_id"]:
        ledger.void_transaction(e["transaction_id"], reason or "إلغاء قيد عامل", source=source)
    else:
        with db.tx() as c:
            c.execute("UPDATE worker_entries SET status='void' WHERE id=?", (entry_id,))
            audit.log(c, "worker_entry", entry_id, "void", before=e, source=source, summary=f"إلغاء قيد عامل #{entry_id}: {reason}")
    return get_entry(entry_id)


def get_entry(eid: int) -> dict:
    e = db.row("SELECT e.*, w.name AS worker_name FROM worker_entries e JOIN workers w ON w.id=e.worker_id WHERE e.id=?", (eid,))
    if e:
        e["type_name"] = WORKER_ENTRY_NAMES[e["type"]]
    return e


def _sum(entries, t, field="amount"):
    return sum(e[field] for e in entries if e["type"] == t)


def balance(worker_id: int, date_from: str | None = None, date_to: str | None = None) -> dict:
    """حساب العامل. بدون فترة = الرصيد الكلي حتى اليوم."""
    w = db.row("SELECT * FROM workers WHERE id=?", (worker_id,))
    if not w:
        raise AppError("العامل غير موجود", 404)
    end = parse_date(date_to) if date_to else today()
    start = parse_date(date_from) if date_from else w["start_date"]
    entries = db.rows("SELECT * FROM worker_entries WHERE worker_id=? AND status='active' AND entry_date BETWEEN ? AND ?",
                      (worker_id, start, end))
    attendance = _sum(entries, "attendance", "days")
    absence = _sum(entries, "absence", "days")
    leave = _sum(entries, "leave", "days")
    unpaid = _sum(entries, "unpaid_leave", "days")
    if w["salary_type"] == "daily":
        earned = int(round(attendance * w["salary_amount"]))
        worked_days = attendance
    else:
        eff_start = max(start, w["start_date"])
        days = (dt.date.fromisoformat(end) - dt.date.fromisoformat(eff_start)).days + 1 if eff_start <= end else 0
        daily = w["salary_amount"] / 30
        worked_days = max(days - absence - unpaid, 0)
        earned = int(round(worked_days * daily))
    bonus = _sum(entries, "bonus")
    deduction = _sum(entries, "deduction")
    advance = _sum(entries, "advance")
    paid = _sum(entries, "payment")
    net = earned + bonus - deduction - advance - paid
    # السلف المفتوحة = السلف بعد آخر صرف مستحقات (تسوية)
    all_entries = db.rows("SELECT * FROM worker_entries WHERE worker_id=? AND status='active' ORDER BY entry_date, id", (worker_id,))
    last_pay = max((e["id"] for e in all_entries if e["type"] == "payment"), default=0)
    open_adv = sum(e["amount"] for e in all_entries if e["type"] == "advance" and e["id"] > last_pay)
    return {
        "worker_id": worker_id, "name": w["name"], "salary_type": w["salary_type"],
        "salary_amount": w["salary_amount"], "period": {"from": start, "to": end},
        "attendance_days": attendance, "absence_days": absence, "leave_days": leave, "unpaid_leave_days": unpaid,
        "worked_days": worked_days, "earned": earned, "bonuses": bonus, "deductions": deduction,
        "advances": advance, "paid": paid, "open_advances": open_adv,
        "net": net,
        "balance": balance_label(net, positive="مستحق له", negative="عليه للمطعم", zero="خالص"),
    }


def get_worker(worker_id: int) -> dict:
    w = db.row("SELECT * FROM workers WHERE id=?", (worker_id,))
    if not w:
        raise AppError("العامل غير موجود", 404)
    out = _public(w)
    out["balance"] = balance(worker_id)
    out["entries"] = [dict(e, type_name=WORKER_ENTRY_NAMES[e["type"]]) for e in db.rows(
        "SELECT * FROM worker_entries WHERE worker_id=? ORDER BY entry_date DESC, id DESC LIMIT 200", (worker_id,))]
    return out


def list_workers(include_inactive: bool = False) -> list[dict]:
    ws = db.rows("SELECT * FROM workers " + ("" if include_inactive else "WHERE active=1 ") + "ORDER BY name")
    return [dict(_public(w), balance=balance(w["id"])) for w in ws]


def payroll(date_from: str, date_to: str) -> dict:
    rows = []
    for w in db.rows("SELECT * FROM workers WHERE active=1 ORDER BY name"):
        b = balance(w["id"], date_from, date_to)
        rows.append(b)
    keys = ("earned", "bonuses", "deductions", "advances", "paid")
    totals = {k: sum(r[k] for r in rows) for k in keys}
    totals["net"] = sum(r["net"] for r in rows)
    return {"period": {"from": date_from, "to": date_to}, "workers": rows, "totals": totals}
