"""البحث الشامل: أصناف، عمال، موردين، مبالغ، أقسام، تواريخ، شفتات، عمليات."""
from __future__ import annotations

import re

from .. import db
from ..util import KIND_NAMES, SHIFT_NAMES, normalize_ar, parse_date, to_cents
from . import ledger


def search(query: str, limit: int = 50) -> dict:
    q = (query or "").strip()
    if not q:
        return {"query": q, "results": []}
    nq = normalize_ar(q)
    results: list[dict] = []

    # تاريخ
    date = None
    try:
        if re.search(r"\d{1,4}[-/]\d{1,2}[-/]\d{1,4}", q):
            date = parse_date(re.search(r"\d{1,4}[-/]\d{1,2}[-/]\d{1,4}", q).group(0))
    except Exception:
        date = None
    # مبلغ
    amount = None
    m = re.fullmatch(r"[\d٠-٩.,]+", q.replace(" ", ""))
    if m and not date:
        try:
            amount = to_cents(q)
        except Exception:
            amount = None
    shift_type = None
    if "نهار" in nq:
        shift_type = "day"
    elif "ليل" in nq:
        shift_type = "night"
    dept = None
    try:
        dept = ledger.resolve_department(q)
    except Exception:
        pass

    def add_txn(t, why):
        results.append({"type": "transaction", "id": t["id"], "why": why,
                        "title": f"{KIND_NAMES[t['kind']]} — {t['department_name']} — {t['total'] / 100:g} ج",
                        "subtitle": f"{SHIFT_NAMES[t['shift_type']]} {t['txn_date']} {t.get('description') or ''}".strip(),
                        "date": t["txn_date"]})

    base = ("SELECT t.*, d.name department_name, s.shift_type FROM transactions t JOIN departments d ON d.id=t.department_id "
            "JOIN shifts s ON s.id=t.shift_id WHERE t.status='active' ")
    seen = set()
    if amount is not None:
        for t in db.rows(base + "AND (t.total=? OR t.id IN (SELECT transaction_id FROM transaction_items WHERE total=?)) ORDER BY t.id DESC LIMIT ?",
                         (amount, amount, limit)):
            seen.add(t["id"]); add_txn(t, "مبلغ مطابق")
        if q.isdigit():
            t = db.row(base + "AND t.id=?", (int(q),))
            if t and t["id"] not in seen:
                seen.add(t["id"]); add_txn(t, "رقم العملية")
    if date:
        for t in db.rows(base + "AND t.txn_date=? ORDER BY t.id DESC LIMIT ?", (date, limit)):
            if t["id"] not in seen:
                seen.add(t["id"]); add_txn(t, "تاريخ")
        for s in db.rows("SELECT * FROM shifts WHERE shift_date=?", (date,)):
            results.append({"type": "shift", "id": s["id"], "title": f"{SHIFT_NAMES[s['shift_type']]} {s['shift_date']}",
                            "subtitle": "مفتوح" if s["status"] == "open" else "مغلق", "why": "شفت"})
    if dept:
        results.append({"type": "department", "id": dept["id"], "code": dept["code"], "title": dept["name"], "subtitle": "قسم", "why": "قسم"})
    if shift_type and not date:
        for s in db.rows("SELECT * FROM shifts WHERE shift_type=? ORDER BY shift_date DESC LIMIT 10", (shift_type,)):
            results.append({"type": "shift", "id": s["id"], "title": f"{SHIFT_NAMES[s['shift_type']]} {s['shift_date']}",
                            "subtitle": "مفتوح" if s["status"] == "open" else "مغلق", "why": "شفت"})

    if amount is None and not date:
        # نصوص: أصناف العمليات، البيان، الملاحظات
        for t in db.rows(base + "ORDER BY t.id DESC LIMIT 3000"):
            if t["id"] in seen:
                continue
            hay = normalize_ar(" ".join(filter(None, [t.get("description"), t.get("notes"), t.get("difference_note")])))
            if nq in hay:
                seen.add(t["id"]); add_txn(t, "البيان / الملاحظات")
        for it in db.rows("SELECT i.*, t.txn_date FROM transaction_items i JOIN transactions t ON t.id=i.transaction_id "
                          "WHERE t.status='active' ORDER BY i.id DESC LIMIT 5000"):
            if it["transaction_id"] in seen:
                continue
            if nq in normalize_ar(" ".join(filter(None, [it["name"], it.get("supplier_name"), it.get("description")]))):
                t = db.row(base + "AND t.id=?", (it["transaction_id"],))
                if t:
                    seen.add(t["id"]); add_txn(t, f"صنف: {it['name']}")
        for it in db.rows("SELECT * FROM inventory_items WHERE active=1"):
            if nq in normalize_ar(it["name"]) or nq == it["code"].lower():
                results.append({"type": "inventory_item", "id": it["id"], "title": it["name"], "subtitle": f"صنف مخزن — {it['code']}", "why": "مخزن"})
        for w in db.rows("SELECT * FROM workers"):
            if nq in normalize_ar(w["name"]):
                results.append({"type": "worker", "id": w["id"], "title": w["name"],
                                "subtitle": "عامل " + ("يومي" if w["salary_type"] == "daily" else "شهري"), "why": "عامل"})
        for s in db.rows("SELECT * FROM suppliers"):
            if nq in normalize_ar(s["name"]):
                results.append({"type": "supplier", "id": s["id"], "title": s["name"], "subtitle": "مورد", "why": "مورد"})

    order = {"worker": 0, "inventory_item": 1, "supplier": 2, "department": 3, "shift": 4, "transaction": 5}
    results.sort(key=lambda r: (order.get(r["type"], 9), -(r.get("id") or 0)))
    return {"query": q, "results": results[:limit], "total": len(results)}
