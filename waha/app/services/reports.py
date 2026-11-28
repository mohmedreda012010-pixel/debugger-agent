"""التقارير المالية. كل الأرقام محسوبة مباشرة من قاعدة البيانات (لا أرقام مخزنة مسبقاً)."""
from __future__ import annotations

import datetime as dt

from .. import db
from ..util import (AppError, CASH_OUT_KINDS, KIND_NAMES, SHIFT_NAMES, balance_label, money, normalize_ar,
                    parse_date, period_range, today, weekday_ar)
from . import inventory, ledger, workers

PERIOD_NAMES = {"day": "يومي", "week": "أسبوعي", "month": "شهري", "year": "سنوي", "custom": "فترة مخصصة"}


def _filters(date_from, date_to, shift_type=None, department=None, alias="t"):
    where = [f"{alias}.status='active'", f"{alias}.txn_date BETWEEN ? AND ?"]
    params = [date_from, date_to]
    if shift_type:
        where.append("s.shift_type=?")
        params.append(ledger.normalize_shift_type(shift_type))
    if department:
        where.append(f"{alias}.department_id=?")
        params.append(ledger.resolve_department(department)["id"])
    return " AND ".join(where), params


def summary(date_from: str, date_to: str, shift_type=None, department=None) -> dict:
    date_from, date_to = parse_date(date_from), parse_date(date_to)
    if date_from > date_to:
        raise AppError("تاريخ البداية بعد تاريخ النهاية")
    w, p = _filters(date_from, date_to, shift_type, department)
    base = "FROM transactions t JOIN shifts s ON s.id=t.shift_id JOIN departments d ON d.id=t.department_id WHERE " + w
    by_kind = {r["kind"]: r for r in db.rows(
        f"SELECT t.kind, COUNT(*) n, SUM(t.total) total, SUM(t.paid_amount) paid {base} GROUP BY t.kind", p)}

    def k(kind, field="total"):
        return (by_kind.get(kind) or {}).get(field) or 0

    revenue = k("revenue")
    cash_out = sum(k(x, "paid") for x in CASH_OUT_KINDS)
    credit = sum(k(x) - k(x, "paid") for x in ("purchase", "supply"))
    net = revenue - cash_out
    departments = []
    for r in db.rows(
        f"SELECT d.id, d.code, d.name, d.sort_order, "
        f"SUM(CASE WHEN t.kind='revenue' THEN t.total ELSE 0 END) revenue, "
        f"SUM(CASE WHEN t.kind='expense' THEN t.paid_amount ELSE 0 END) expense, "
        f"SUM(CASE WHEN t.kind IN ('purchase','supply') THEN t.total ELSE 0 END) purchases, "
        f"SUM(CASE WHEN t.kind IN ('purchase','supply') THEN t.paid_amount ELSE 0 END) purchases_paid, "
        f"SUM(CASE WHEN t.kind IN ('advance','salary') THEN t.paid_amount ELSE 0 END) workers_paid, "
        f"SUM(CASE WHEN t.kind IN {CASH_OUT_KINDS} THEN t.paid_amount ELSE 0 END) cash_out, "
        f"COUNT(*) n {base} GROUP BY d.id ORDER BY d.sort_order", p):
        r["net"] = r["revenue"] - r["cash_out"]
        r["result"] = balance_label(r["net"], "ربح", "صافي مصروف")
        departments.append(r)
    shifts = []
    for r in db.rows(
        f"SELECT s.shift_type, SUM(CASE WHEN t.kind='revenue' THEN t.total ELSE 0 END) revenue, "
        f"SUM(CASE WHEN t.kind IN {CASH_OUT_KINDS} THEN t.paid_amount ELSE 0 END) cash_out, COUNT(*) n {base} GROUP BY s.shift_type", p):
        r["net"] = r["revenue"] - r["cash_out"]
        r["name"] = SHIFT_NAMES[r["shift_type"]]
        r["result"] = balance_label(r["net"], "فائض", "عجز")
        shifts.append(r)
    # الاستهلاك الداخلي من المخزن (قيمة فقط — لا يدخل في النقدية)
    mw = ["m.status='active'", "m.type='issue'", "m.move_date BETWEEN ? AND ?"]
    mp: list = [date_from, date_to]
    if department:
        mw.append("m.to_department_id=?")
        mp.append(ledger.resolve_department(department)["id"])
    if shift_type:
        mw.append("m.shift_id IN (SELECT id FROM shifts WHERE shift_type=?)")
        mp.append(ledger.normalize_shift_type(shift_type))
    consumption = db.row(f"SELECT COUNT(*) n, COALESCE(SUM(m.quantity*m.unit_cost),0) value FROM stock_movements m WHERE {' AND '.join(mw)}", mp)
    return {
        "period": {"from": date_from, "to": date_to},
        "filters": {"shift_type": shift_type, "department": department},
        "revenue": revenue,
        "expenses": k("expense", "paid"),
        "purchases": k("purchase") + k("supply"),
        "purchases_paid": k("purchase", "paid") + k("supply", "paid"),
        "supplier_credit": credit,
        "advances": k("advance", "paid"),
        "salaries": k("salary", "paid"),
        "cash_drops": k("cash_drop"),
        "cash_out": cash_out,
        "net": net,
        "result": balance_label(net, "صافي ربح نقدي", "صافي عجز نقدي"),
        "internal_consumption_value": int(round(consumption["value"])),
        "transactions_count": sum(r["n"] for r in by_kind.values()),
        "by_kind": [{"kind": kk, "name": KIND_NAMES[kk], "total": v["total"], "paid": v["paid"], "count": v["n"]}
                    for kk, v in by_kind.items()],
        "departments": departments,
        "shifts": shifts,
    }


def items_breakdown(date_from, date_to, shift_type=None, department=None, item_name=None, kinds=("expense", "purchase", "supply")) -> list[dict]:
    """تفاصيل الأصناف التي صُرفت عليها الأموال."""
    w, p = _filters(parse_date(date_from), parse_date(date_to), shift_type, department)
    q = ",".join("?" * len(kinds))
    rows = db.rows(
        f"SELECT i.name, i.unit, SUM(i.quantity) quantity, SUM(i.total) total, COUNT(*) times, d.name department "
        f"FROM transaction_items i JOIN transactions t ON t.id=i.transaction_id JOIN shifts s ON s.id=t.shift_id "
        f"JOIN departments d ON d.id=t.department_id WHERE {w} AND t.kind IN ({q}) GROUP BY i.name, i.unit, d.name ORDER BY total DESC",
        (*p, *kinds))
    if item_name:
        n = normalize_ar(item_name)
        rows = [r for r in rows if n in normalize_ar(r["name"])]
    return rows


def item_consumption(item_name: str, date_from, date_to, department=None) -> dict:
    """استهلاك صنف: ما صُرف عليه نقداً + ما صُرف من المخزن (منفصلان بدون تكرار)."""
    date_from, date_to = parse_date(date_from), parse_date(date_to)
    bought = items_breakdown(date_from, date_to, department=department, item_name=item_name)
    issued = []
    conn = db.get_conn()
    n = normalize_ar(item_name)
    for it in db.rows("SELECT id, name, unit FROM inventory_items"):
        if n in normalize_ar(it["name"]):
            params = [it["id"], date_from, date_to]
            extra = ""
            if department:
                extra = " AND m.to_department_id=?"
                params.append(ledger.resolve_department(department)["id"])
            r = db.row(f"SELECT COALESCE(SUM(m.quantity),0) q, COALESCE(SUM(m.quantity*m.unit_cost),0) v FROM stock_movements m "
                       f"WHERE m.item_id=? AND m.type='issue' AND m.status='active' AND m.move_date BETWEEN ? AND ?{extra}", params)
            if r["q"]:
                issued.append({"name": it["name"], "unit": it["unit"], "quantity": r["q"], "value": int(round(r["v"]))})
    return {
        "item": item_name, "period": {"from": date_from, "to": date_to},
        "cash_purchases": bought,
        "cash_total": sum(b["total"] for b in bought),
        "issued_from_stock": issued,
        "issued_value": sum(i["value"] for i in issued),
        "note": "المشتريات النقدية والصرف من المخزن معروضان منفصلين. لا تجمعهما إذا كان الصرف من نفس المشتريات.",
    }


def shift_report(shift_id: int | None = None, shift_date=None, shift_type=None) -> dict:
    if shift_id:
        s = db.row("SELECT * FROM shifts WHERE id=?", (shift_id,))
    else:
        s = db.row("SELECT * FROM shifts WHERE shift_date=? AND shift_type=?",
                   (parse_date(shift_date), ledger.normalize_shift_type(shift_type)))
    if not s:
        return {"exists": False, "message": "لا توجد عمليات مسجلة في هذا الشفت"}
    base = summary(s["shift_date"], s["shift_date"], s["shift_type"])
    txns = ledger.list_transactions({"shift_id": s["id"]}, limit=1000)
    expected = s["opening_cash"] + base["revenue"] - base["cash_out"] - base["cash_drops"]
    out = {
        "exists": True,
        "shift": dict(s, name=SHIFT_NAMES[s["shift_type"]], weekday=weekday_ar(s["shift_date"]),
                      status_name="مفتوح" if s["status"] == "open" else "مغلق"),
        "summary": base,
        "transactions": txns,
        "items": items_breakdown(s["shift_date"], s["shift_date"], s["shift_type"]),
        "opening_cash": s["opening_cash"],
        "expected_cash": expected,
        "counted_cash": s["counted_cash"],
    }
    if s["counted_cash"] is not None:
        out["cash_difference"] = balance_label(s["counted_cash"] - expected, "زيادة في الدرج", "عجز في الدرج", "مطابق")
    return out


def daily_report(date=None) -> dict:
    d = parse_date(date)
    day = shift_report(shift_date=d, shift_type="day")
    night = shift_report(shift_date=d, shift_type="night")
    total = summary(d, d)
    comp = None
    if day.get("exists") and night.get("exists"):
        dr, nr = day["summary"]["revenue"], night["summary"]["revenue"]
        better = "شفت النهار" if dr > nr else ("شفت الليل" if nr > dr else "متساويان")
        comp = {"revenue_difference": abs(dr - nr), "higher_revenue": better,
                "net_day": day["summary"]["net"], "net_night": night["summary"]["net"]}
    return {"date": d, "weekday": weekday_ar(d), "total": total, "day": day, "night": night, "comparison": comp,
            "items": items_breakdown(d, d)}


def period_report(period: str, ref=None, date_from=None, date_to=None, shift_type=None, department=None) -> dict:
    if period == "custom":
        f, t = parse_date(date_from), parse_date(date_to)
    else:
        f, t = period_range(period, ref)
    s = summary(f, t, shift_type, department)
    # تفصيل يومي
    w, p = _filters(f, t, shift_type, department)
    daily = db.rows(
        f"SELECT t.txn_date date, SUM(CASE WHEN t.kind='revenue' THEN t.total ELSE 0 END) revenue, "
        f"SUM(CASE WHEN t.kind IN {CASH_OUT_KINDS} THEN t.paid_amount ELSE 0 END) cash_out "
        f"FROM transactions t JOIN shifts s ON s.id=t.shift_id WHERE {w} GROUP BY t.txn_date ORDER BY t.txn_date", p)
    for r in daily:
        r["net"] = r["revenue"] - r["cash_out"]
        r["weekday"] = weekday_ar(r["date"])
    return {"type": period, "type_name": PERIOD_NAMES.get(period, period), "summary": s, "daily": daily,
            "items": items_breakdown(f, t, shift_type, department)[:200]}


def compare(a_from, a_to, b_from, b_to, department=None, shift_type=None) -> dict:
    a = summary(a_from, a_to, shift_type, department)
    b = summary(b_from, b_to, shift_type, department)

    def ch(x, y):
        diff = y - x
        pct = round(diff * 100 / x, 1) if x else None
        return {"first": x, "second": y, "difference": abs(diff),
                "direction": "زيادة" if diff > 0 else ("نقص" if diff < 0 else "ثابت"), "percent": abs(pct) if pct is not None else None}

    keys = {"revenue": "الإيرادات", "expenses": "المصروفات", "purchases": "المشتريات", "salaries": "الرواتب",
            "advances": "السلف", "cash_out": "إجمالي المنصرف", "net": "الصافي"}
    return {"first": a["period"], "second": b["period"],
            "metrics": [dict(ch(a[k], b[k]), key=k, name=n) for k, n in keys.items()]}


def suppliers_report(date_from, date_to) -> list[dict]:
    w, p = _filters(parse_date(date_from), parse_date(date_to))
    rows = db.rows(
        f"SELECT sp.id, sp.name, COUNT(*) n, SUM(t.total) total, SUM(t.paid_amount) paid "
        f"FROM transactions t JOIN suppliers sp ON sp.id=t.supplier_id JOIN shifts s ON s.id=t.shift_id "
        f"WHERE {w} GROUP BY sp.id ORDER BY total DESC", p)
    # الموردين المذكورين على مستوى الأصناف
    item_rows = db.rows(
        f"SELECT i.supplier_name name, COUNT(*) n, SUM(i.total) total FROM transaction_items i "
        f"JOIN transactions t ON t.id=i.transaction_id JOIN shifts s ON s.id=t.shift_id "
        f"WHERE {w} AND i.supplier_name IS NOT NULL AND t.supplier_id IS NULL GROUP BY i.supplier_name", p)
    for r in rows:
        r["credit"] = r["total"] - r["paid"]
    for r in item_rows:
        rows.append({"id": None, "name": r["name"], "n": r["n"], "total": r["total"], "paid": r["total"], "credit": 0})
    return rows


def expenses_report(date_from, date_to, shift_type=None, department=None) -> dict:
    w, p = _filters(parse_date(date_from), parse_date(date_to), shift_type, department)
    txns = db.rows(
        f"SELECT t.id, t.txn_date, s.shift_type, d.name department, t.kind, t.total, t.paid_amount, t.description "
        f"FROM transactions t JOIN shifts s ON s.id=t.shift_id JOIN departments d ON d.id=t.department_id "
        f"WHERE {w} AND t.kind IN {CASH_OUT_KINDS} ORDER BY t.txn_date, t.id", p)
    for t in txns:
        t["kind_name"] = KIND_NAMES[t["kind"]]
        t["shift_name"] = SHIFT_NAMES[t["shift_type"]]
    return {"transactions": txns, "total_paid": sum(t["paid_amount"] for t in txns),
            "items": items_breakdown(date_from, date_to, shift_type, department)}


def revenue_report(date_from, date_to, shift_type=None, department=None) -> dict:
    w, p = _filters(parse_date(date_from), parse_date(date_to), shift_type, department)
    txns = db.rows(
        f"SELECT t.id, t.txn_date, s.shift_type, d.name department, t.total, t.description "
        f"FROM transactions t JOIN shifts s ON s.id=t.shift_id JOIN departments d ON d.id=t.department_id "
        f"WHERE {w} AND t.kind='revenue' ORDER BY t.txn_date, t.id", p)
    for t in txns:
        t["shift_name"] = SHIFT_NAMES[t["shift_type"]]
    return {"transactions": txns, "total": sum(t["total"] for t in txns)}


def alerts() -> list[dict]:
    """تنبيهات الأخطاء المالية والتشغيلية."""
    out = []
    for t in db.rows("SELECT t.id, t.total, t.items_total, t.difference_note, d.name FROM transactions t JOIN departments d ON d.id=t.department_id "
                     "WHERE t.status='active' AND t.items_total>0 AND t.items_total != t.total AND t.txn_date >= date('now','-30 day')"):
        out.append({"level": "warning", "type": "mismatch",
                    "message": f"عملية #{t['id']} ({t['name']}): الإجمالي {money(t['total'])} ومجموع الأصناف {money(t['items_total'])}. التوضيح: {t['difference_note']}",
                    "ref": {"transaction_id": t["id"]}})
    for s in db.rows("SELECT * FROM shifts WHERE status='open' AND shift_date < date(?, '-1 day')", (today(),)):
        out.append({"level": "warning", "type": "open_shift",
                    "message": f"{SHIFT_NAMES[s['shift_type']]} بتاريخ {s['shift_date']} ما زال مفتوحاً",
                    "ref": {"shift_id": s["id"]}})
    for s in db.rows("SELECT * FROM shifts WHERE status='closed' AND counted_cash IS NOT NULL AND shift_date >= date(?, '-14 day')", (today(),)):
        r = shift_report(shift_id=s["id"])
        diff = s["counted_cash"] - r["expected_cash"]
        if diff:
            out.append({"level": "danger" if diff < 0 else "info", "type": "cash_difference",
                        "message": f"{SHIFT_NAMES[s['shift_type']]} {s['shift_date']}: {r['cash_difference']['text']}",
                        "ref": {"shift_id": s["id"]}})
    for it in inventory.list_items(low_only=True):
        out.append({"level": "warning", "type": "low_stock",
                    "message": f"الصنف «{it['name']}» ناقص: المتاح {it['total_quantity']:g} {it['unit']} (الحد الأدنى {it['min_quantity']:g})",
                    "ref": {"item_id": it["id"]}})
    for w in workers.list_workers():
        b = w["balance"]
        if b["net"] < 0:
            out.append({"level": "info", "type": "worker_debt",
                        "message": f"العامل {w['name']}: {b['balance']['text']} (سلف أكثر من المستحق)", "ref": {"worker_id": w["id"]}})
    return out


def dashboard() -> dict:
    d = today()
    cd, ct = ledger.current_shift()
    day = summary(d, d)
    mf, mt = period_range("month", d)
    month = summary(mf, mt)
    day_shift = shift_report(shift_date=cd, shift_type="day")
    night_shift = shift_report(shift_date=cd, shift_type="night")
    ws = workers.list_workers()
    val = inventory.valuation()
    recent = ledger.list_transactions(limit=10)
    return {
        "today": d, "weekday": weekday_ar(d),
        "current_shift": {"date": cd, "type": ct, "name": SHIFT_NAMES[ct]},
        "today_summary": {k: day[k] for k in ("revenue", "cash_out", "expenses", "purchases", "net", "result")},
        "day_shift": day_shift.get("summary") and {k: day_shift["summary"][k] for k in ("revenue", "cash_out", "net", "result")},
        "day_shift_status": day_shift.get("shift", {}).get("status"),
        "night_shift": night_shift.get("summary") and {k: night_shift["summary"][k] for k in ("revenue", "cash_out", "net", "result")},
        "night_shift_status": night_shift.get("shift", {}).get("status"),
        "month": {k: month[k] for k in ("revenue", "cash_out", "expenses", "purchases", "salaries", "advances", "net", "result")},
        "inventory": val,
        "workers_due": {
            "total_due": sum(w["balance"]["net"] for w in ws if w["balance"]["net"] > 0),
            "count": len(ws),
            "with_advances": [{"name": w["name"], "open_advances": w["balance"]["open_advances"]} for w in ws if w["balance"]["open_advances"]],
        },
        "recent": recent,
        "alerts": alerts(),
    }


def workers_report(date_from, date_to) -> dict:
    return workers.payroll(parse_date(date_from), parse_date(date_to))


def inventory_report() -> dict:
    return {"items": inventory.list_items(), "valuation": inventory.valuation()}


def to_text(kind: str, data: dict) -> str:
    """نص مختصر للتقرير (للمشاركة على واتساب)."""
    name = ledger.setting("restaurant_name", "واحة العرب")
    lines = [f"📒 {name}"]
    if kind == "daily":
        lines.append(f"تقرير يوم {data['weekday']} {data['date']}")
        s = data["total"]
        lines += [f"الإيرادات: {money(s['revenue'])}", f"المنصرف النقدي: {money(s['cash_out'])}", f"النتيجة: {s['result']['text']}"]
        for key in ("day", "night"):
            sh = data[key]
            if sh.get("exists"):
                ss = sh["summary"]
                lines.append(f"— {sh['shift']['name']}: إيراد {money(ss['revenue'])}، منصرف {money(ss['cash_out'])}، {ss['result']['text']}")
        for dpt in s["departments"]:
            lines.append(f"• {dpt['name']}: إيراد {money(dpt['revenue'])} / منصرف {money(dpt['cash_out'])}")
    else:
        s = data["summary"]
        lines.append(f"تقرير {data.get('type_name', '')} من {s['period']['from']} إلى {s['period']['to']}")
        lines += [f"الإيرادات: {money(s['revenue'])}", f"المصروفات: {money(s['expenses'])}", f"المشتريات: {money(s['purchases'])}",
                  f"الرواتب: {money(s['salaries'])}", f"السلف: {money(s['advances'])}", f"إجمالي المنصرف: {money(s['cash_out'])}",
                  f"النتيجة: {s['result']['text']}"]
        for dpt in s["departments"]:
            lines.append(f"• {dpt['name']}: إيراد {money(dpt['revenue'])} / منصرف {money(dpt['cash_out'])}")
    return "\n".join(lines)
