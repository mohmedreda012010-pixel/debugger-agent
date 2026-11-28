"""المخازن والجرد. حركات المخزن لا تُحتسب أبداً كنقدية."""
from __future__ import annotations

from .. import db
from ..util import AppError, money, normalize_ar, parse_date, to_cents, to_qty, today
from . import audit
from .ledger import Replay, check_replay

MOVE_NAMES = {"in": "إضافة", "issue": "صرف", "transfer": "تحويل", "adjust": "تسوية جرد", "sale": "بيع"}


def _next_code(conn) -> str:
    n = conn.execute("SELECT COUNT(*) FROM inventory_items").fetchone()[0] + 1
    while True:
        code = f"W{n:04d}"
        if not conn.execute("SELECT 1 FROM inventory_items WHERE code=?", (code,)).fetchone():
            return code
        n += 1


def find_item(conn, value) -> dict | None:
    if value is None:
        return None
    if isinstance(value, int) or str(value).isdigit():
        r = conn.execute("SELECT * FROM inventory_items WHERE id=?", (int(value),)).fetchone()
        if r:
            return dict(r)
    v = str(value).strip()
    r = conn.execute("SELECT * FROM inventory_items WHERE code=? OR name=? COLLATE NOCASE", (v, v)).fetchone()
    if r:
        return dict(r)
    nv = normalize_ar(v)
    for r in conn.execute("SELECT * FROM inventory_items").fetchall():
        if normalize_ar(r["name"]) == nv:
            return dict(r)
    return None


def require_item(conn, value) -> dict:
    it = find_item(conn, value)
    if not it:
        raise AppError(f"الصنف «{value}» غير موجود في المخزن. أضفه كصنف جديد أولاً.", 404, "item_not_found")
    return it


def create_item_conn(conn, data: dict, source: str = "ui") -> dict:
    from .ledger import get_or_create_supplier, resolve_location

    name = str(data.get("name") or "").strip()
    unit = str(data.get("unit") or "").strip()
    if not name:
        raise AppError("اسم الصنف مطلوب")
    if not unit:
        raise AppError(f"وحدة القياس مطلوبة للصنف «{name}»")
    if find_item(conn, name):
        raise AppError(f"الصنف «{name}» موجود بالفعل", 409, "exists")
    code = (data.get("code") or "").strip() or _next_code(conn)
    if conn.execute("SELECT 1 FROM inventory_items WHERE code=?", (code,)).fetchone():
        raise AppError(f"الكود {code} مستخدم لصنف آخر", 409)
    pp = to_cents(data.get("purchase_price") or 0)
    sp = to_cents(data.get("sale_price") or 0)
    cur = conn.execute(
        "INSERT INTO inventory_items(code,name,unit,purchase_price,sale_price,supplier_id,min_quantity) VALUES(?,?,?,?,?,?,?)",
        (code, name, unit, pp, sp, get_or_create_supplier(conn, data.get("supplier")), to_qty(data.get("min_quantity")) or 0),
    )
    item = dict(conn.execute("SELECT * FROM inventory_items WHERE id=?", (cur.lastrowid,)).fetchone())
    audit.log(conn, "inventory_item", item["id"], "create", after=item, source=source, summary=f"صنف جديد: {name} ({code})")
    q = to_qty(data.get("initial_quantity"))
    if q:
        loc = resolve_location(data.get("location") or "main_store")
        move_conn(conn, {"item_id": item["id"], "type": "in", "quantity": q, "to_location_id": loc["id"],
                         "unit_cost": pp, "move_date": today(), "note": "رصيد افتتاحي"}, source=source)
    return item


def create_item(data: dict, source: str = "ui") -> dict:
    with db.tx() as c:
        item = create_item_conn(c, data, source)
    return get_item(item["id"])


def update_item(item_id: int, data: dict, expected_version: int | None = None, source: str = "ui") -> dict:
    from .ledger import get_or_create_supplier

    with db.tx() as c:
        before = c.execute("SELECT * FROM inventory_items WHERE id=?", (item_id,)).fetchone()
        if not before:
            raise AppError("الصنف غير موجود", 404)
        before = dict(before)
        if expected_version is not None and int(expected_version) != before["version"]:
            raise AppError("تم تعديل الصنف من جهاز آخر", 409, "conflict")
        fields = {}
        for k in ("name", "unit", "code"):
            if data.get(k):
                fields[k] = str(data[k]).strip()
        for k in ("purchase_price", "sale_price"):
            if data.get(k) not in (None, ""):
                fields[k] = to_cents(data[k])
        if data.get("min_quantity") not in (None, ""):
            fields["min_quantity"] = to_qty(data["min_quantity"])
        if "supplier" in data:
            fields["supplier_id"] = get_or_create_supplier(c, data.get("supplier"))
        if "active" in data:
            fields["active"] = 1 if data["active"] else 0
        if not fields:
            return get_item(item_id)
        sets = ", ".join(f"{k}=?" for k in fields)
        c.execute(f"UPDATE inventory_items SET {sets}, version=version+1 WHERE id=?", (*fields.values(), item_id))
        after = dict(c.execute("SELECT * FROM inventory_items WHERE id=?", (item_id,)).fetchone())
        audit.log(c, "inventory_item", item_id, "update", before=before, after=after, source=source, summary=f"تعديل صنف {after['name']}")
    return get_item(item_id)


def _apply_stock(conn, item_id: int, location_id: int, delta: float, item_name: str = "", loc_name: str = "") -> None:
    conn.execute("INSERT OR IGNORE INTO stock(item_id,location_id,quantity) VALUES(?,?,0)", (item_id, location_id))
    cur = conn.execute("SELECT quantity FROM stock WHERE item_id=? AND location_id=?", (item_id, location_id)).fetchone()[0]
    new = round(cur + delta, 3)
    if new < -1e-9:
        raise AppError(
            f"الرصيد غير كافٍ: المتاح من «{item_name}» في {loc_name} هو {cur:g} فقط",
            409, "insufficient_stock", {"available": cur},
        )
    conn.execute("UPDATE stock SET quantity=? WHERE item_id=? AND location_id=?", (new, item_id, location_id))


def _names(conn, item_id, loc_id):
    n = conn.execute("SELECT name FROM inventory_items WHERE id=?", (item_id,)).fetchone()[0]
    l = conn.execute("SELECT name FROM locations WHERE id=?", (loc_id,)).fetchone()[0] if loc_id else ""
    return n, l


def move_conn(conn, m: dict, source: str = "ui", update_price: bool = False) -> int:
    qty = to_qty(m.get("quantity"))
    if not qty or qty <= 0:
        raise AppError("الكمية يجب أن تكون أكبر من صفر")
    t = m["type"]
    frm, to = m.get("from_location_id"), m.get("to_location_id")
    if t == "in" and not to:
        raise AppError("حدد المخزن المستلم")
    if t in ("issue", "sale") and not frm:
        raise AppError("حدد المخزن الذي سيتم الصرف منه")
    if t == "transfer":
        if not frm or not to:
            raise AppError("حدد المخزن المحوَّل منه والمحوَّل إليه")
        if frm == to:
            raise AppError("لا يمكن التحويل لنفس المخزن")
    if frm:
        _apply_stock(conn, m["item_id"], frm, -qty, *_names(conn, m["item_id"], frm))
    if to:
        _apply_stock(conn, m["item_id"], to, qty, *_names(conn, m["item_id"], to))
    unit_cost = m.get("unit_cost")
    if unit_cost in (None, 0):
        unit_cost = conn.execute("SELECT purchase_price FROM inventory_items WHERE id=?", (m["item_id"],)).fetchone()[0]
    cur = conn.execute(
        "INSERT INTO stock_movements(client_uuid,item_id,type,quantity,from_location_id,to_location_id,to_department_id,unit_cost,"
        "transaction_id,shift_id,count_id,move_date,note,source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (m.get("client_uuid"), m["item_id"], t, qty, frm, to, m.get("to_department_id"), unit_cost, m.get("transaction_id"),
         m.get("shift_id"), m.get("count_id"), m.get("move_date") or today(), m.get("note"), source),
    )
    if update_price and m.get("unit_cost"):
        conn.execute("UPDATE inventory_items SET purchase_price=? WHERE id=?", (m["unit_cost"], m["item_id"]))
    return cur.lastrowid


def void_movement_conn(conn, move_id: int, source: str = "ui", log: bool = True, reason: str = "") -> None:
    m = conn.execute("SELECT * FROM stock_movements WHERE id=?", (move_id,)).fetchone()
    if not m or m["status"] != "active":
        raise AppError("الحركة غير موجودة أو ملغاة", 404)
    m = dict(m)
    if m["to_location_id"]:
        _apply_stock(conn, m["item_id"], m["to_location_id"], -m["quantity"], *_names(conn, m["item_id"], m["to_location_id"]))
    if m["from_location_id"]:
        _apply_stock(conn, m["item_id"], m["from_location_id"], m["quantity"])
    conn.execute("UPDATE stock_movements SET status='void' WHERE id=?", (move_id,))
    if log:
        audit.log(conn, "stock_movement", move_id, "void", before=m, source=source, summary=f"إلغاء حركة مخزن #{move_id} {reason}")


def reactivate_movement_conn(conn, move_id: int) -> None:
    m = dict(conn.execute("SELECT * FROM stock_movements WHERE id=?", (move_id,)).fetchone())
    if m["from_location_id"]:
        _apply_stock(conn, m["item_id"], m["from_location_id"], -m["quantity"], *_names(conn, m["item_id"], m["from_location_id"]))
    if m["to_location_id"]:
        _apply_stock(conn, m["item_id"], m["to_location_id"], m["quantity"])
    conn.execute("UPDATE stock_movements SET status='active' WHERE id=?", (move_id,))


def stock_operation(data: dict, source: str = "ui", client_uuid: str | None = None) -> dict:
    """عملية مخزن واحدة: add (إضافة بدون نقدية) / issue (صرف لقسم) / transfer (تحويل) / sale (بيع)."""
    client_uuid = client_uuid or data.get("client_uuid")
    try:
        return _stock_operation(data, source, client_uuid)
    except Replay as r:
        return {"movement": get_movement(r.id), "idempotent_replay": True}


def _stock_operation(data: dict, source: str, client_uuid: str | None) -> dict:
    from .ledger import current_shift, get_or_create_shift, normalize_shift_type, resolve_department, resolve_location

    op = data.get("operation")
    type_map = {"add": "in", "in": "in", "issue": "issue", "transfer": "transfer", "sale": "sale"}
    if op not in type_map:
        raise AppError("نوع عملية المخزن غير معروف (إضافة / صرف / تحويل)")
    with db.tx() as c:
        check_replay(c, "stock_movements", client_uuid)
        item = find_item(c, data.get("item"))
        if not item:
            if op == "add" and data.get("create_if_missing"):
                item = create_item_conn(c, {"name": data.get("item"), "unit": data.get("unit"),
                                            "purchase_price": data.get("unit_cost") or 0,
                                            "supplier": data.get("supplier"), "min_quantity": data.get("min_quantity")}, source)
            else:
                raise AppError(f"الصنف «{data.get('item')}» غير موجود في المخزن", 404, "item_not_found")
        move = {"item_id": item["id"], "type": type_map[op], "quantity": data.get("quantity"),
                "move_date": parse_date(data.get("date")), "note": data.get("note"), "client_uuid": client_uuid}
        if data.get("unit_cost") not in (None, ""):
            move["unit_cost"] = to_cents(data["unit_cost"])
        if op == "add":
            move["to_location_id"] = resolve_location(data.get("to_location") or "main_store")["id"]
        elif op in ("issue", "sale"):
            move["from_location_id"] = resolve_location(data.get("from_location") or "main_store")["id"]
            if op == "issue":
                dept = resolve_department(data.get("to_department"))
                move["to_department_id"] = dept["id"]
        else:
            move["from_location_id"] = resolve_location(data.get("from_location") or "main_store")["id"]
            move["to_location_id"] = resolve_location(data.get("to_location"))["id"]
        if data.get("shift_type") or op == "issue":
            sd = move["move_date"]
            st = normalize_shift_type(data["shift_type"]) if data.get("shift_type") else (
                current_shift()[1] if current_shift()[0] == sd else "day")
            move["shift_id"] = get_or_create_shift(c, sd, st)["id"]
        mid = move_conn(c, move, source=source)
        mv = dict(c.execute("SELECT * FROM stock_movements WHERE id=?", (mid,)).fetchone())
        audit.log(c, "stock_movement", mid, "create", after=mv, source=source,
                  summary=f"{MOVE_NAMES[mv['type']]} {mv['quantity']:g} {item['unit']} {item['name']}")
    return {"movement": get_movement(mid)}


def void_movement(move_id: int, reason: str, source: str = "ui") -> dict:
    with db.tx() as c:
        m = c.execute("SELECT transaction_id, count_id FROM stock_movements WHERE id=?", (move_id,)).fetchone()
        if not m:
            raise AppError("الحركة غير موجودة", 404)
        if m["transaction_id"]:
            raise AppError("هذه الحركة مرتبطة بعملية شراء. عدّل أو ألغِ عملية الشراء نفسها.", 409)
        void_movement_conn(c, move_id, source=source, reason=reason)
    return get_movement(move_id)


def receive_purchase(txn_id: int, location=None, lines: list[dict] | None = None, source: str = "ui") -> dict:
    """تأكيد استلام مشتريات مسجلة مسبقاً وإضافتها للمخزن (بدون احتساب نقدية جديدة)."""
    from .ledger import DEPT_LOCATION, resolve_location

    with db.tx() as c:
        t = c.execute("SELECT * FROM transactions WHERE id=?", (txn_id,)).fetchone()
        if not t or t["status"] != "active":
            raise AppError("العملية غير موجودة", 404)
        if t["kind"] not in ("purchase", "supply"):
            raise AppError("الاستلام للمخزن متاح لعمليات الشراء والتوريد فقط")
        if c.execute("SELECT 1 FROM stock_movements WHERE transaction_id=? AND status='active'", (txn_id,)).fetchone():
            raise AppError("تم استلام هذه المشتريات في المخزن من قبل", 409, "already_received")
        dept = c.execute("SELECT code FROM departments WHERE id=?", (t["department_id"],)).fetchone()["code"]
        loc = resolve_location(location or DEPT_LOCATION.get(dept) or "main_store")
        qty_override = {int(l["item_line_id"]): l for l in (lines or []) if l.get("item_line_id")}
        n = 0
        for it in c.execute("SELECT * FROM transaction_items WHERE transaction_id=?", (txn_id,)).fetchall():
            ov = qty_override.get(it["id"], {})
            qty = to_qty(ov.get("quantity")) if ov.get("quantity") not in (None, "") else it["quantity"]
            unit = ov.get("unit") or it["unit"]
            if ov.get("skip"):
                continue
            if not qty:
                raise AppError(f"حدد الكمية المستلمة للصنف «{it['name']}»")
            inv = find_item(c, ov.get("inventory_item") or it["name"])
            if not inv:
                if not unit:
                    raise AppError(f"حدد وحدة القياس للصنف «{it['name']}»")
                inv = create_item_conn(c, {"name": it["name"], "unit": unit,
                                           "purchase_price": (it["unit_price"] or 0) / 100}, source)
            unit_cost = int(round(it["total"] / qty)) if qty else 0
            c.execute("UPDATE transaction_items SET inventory_item_id=? WHERE id=?", (inv["id"], it["id"]))
            move_conn(c, {"item_id": inv["id"], "type": "in", "quantity": qty, "to_location_id": loc["id"],
                          "unit_cost": unit_cost, "transaction_id": txn_id, "move_date": t["txn_date"],
                          "note": f"استلام مشتريات عملية #{txn_id}"}, source=source, update_price=True)
            n += 1
        if not n:
            raise AppError("لا توجد أصناف للاستلام")
        audit.log(c, "transaction", txn_id, "receive", source=source, summary=f"استلام {n} صنف من عملية #{txn_id} في {loc['name']}")
    return {"received_items": n, "location": loc["name"]}


def stock_count(location, lines: list[dict], notes: str | None = None, date=None, source: str = "ui") -> dict:
    """جرد فعلي: يقارن الرصيد الفعلي بالمسجل ويسجل تسويات بالفروق."""
    from .ledger import resolve_location

    if not lines:
        raise AppError("أدخل الأصناف التي تم جردها")
    with db.tx() as c:
        loc = resolve_location(location)
        cur = c.execute("INSERT INTO stock_counts(location_id,count_date,notes) VALUES(?,?,?)",
                        (loc["id"], parse_date(date), notes))
        cid = cur.lastrowid
        result = []
        for ln in lines:
            item = require_item(c, ln.get("item"))
            actual = to_qty(ln.get("actual_quantity"))
            if actual is None:
                raise AppError(f"أدخل الكمية الفعلية للصنف «{item['name']}»")
            c.execute("INSERT OR IGNORE INTO stock(item_id,location_id,quantity) VALUES(?,?,0)", (item["id"], loc["id"]))
            sys_q = c.execute("SELECT quantity FROM stock WHERE item_id=? AND location_id=?", (item["id"], loc["id"])).fetchone()[0]
            diff = round(actual - sys_q, 3)
            value = int(round(diff * item["purchase_price"]))
            c.execute("INSERT INTO stock_count_lines(count_id,item_id,system_quantity,actual_quantity,difference,value_difference) "
                      "VALUES(?,?,?,?,?,?)", (cid, item["id"], sys_q, actual, diff, value))
            if diff:
                mv = {"item_id": item["id"], "type": "adjust", "quantity": abs(diff), "count_id": cid,
                      "move_date": parse_date(date), "note": f"تسوية جرد #{cid}", "unit_cost": item["purchase_price"]}
                if diff > 0:
                    mv["to_location_id"] = loc["id"]
                else:
                    mv["from_location_id"] = loc["id"]
                move_conn(c, mv, source=source)
            result.append({"item": item["name"], "unit": item["unit"], "system_quantity": sys_q, "actual_quantity": actual,
                           "difference": abs(diff), "status": "زيادة" if diff > 0 else ("عجز" if diff < 0 else "مطابق"),
                           "value_difference": abs(value)})
        audit.log(c, "stock_count", cid, "create", after={"location": loc["name"], "lines": result}, source=source,
                  summary=f"جرد {loc['name']} ({len(result)} صنف)")
    return {"count_id": cid, "location": loc["name"], "lines": result}


def get_movement(mid: int) -> dict:
    m = db.row(
        "SELECT m.*, i.name AS item_name, i.unit, lf.name AS from_location, lt.name AS to_location, d.name AS to_department "
        "FROM stock_movements m JOIN inventory_items i ON i.id=m.item_id "
        "LEFT JOIN locations lf ON lf.id=m.from_location_id LEFT JOIN locations lt ON lt.id=m.to_location_id "
        "LEFT JOIN departments d ON d.id=m.to_department_id WHERE m.id=?", (mid,))
    if m:
        m["type_name"] = MOVE_NAMES[m["type"]]
    return m


def get_item(item_id: int) -> dict:
    it = db.row("SELECT i.*, s.name AS supplier_name FROM inventory_items i LEFT JOIN suppliers s ON s.id=i.supplier_id WHERE i.id=?", (item_id,))
    if not it:
        raise AppError("الصنف غير موجود", 404)
    it["stock"] = db.rows("SELECT l.code, l.name, st.quantity FROM stock st JOIN locations l ON l.id=st.location_id "
                          "WHERE st.item_id=? AND st.quantity != 0 ORDER BY l.id", (item_id,))
    it["total_quantity"] = round(sum(s["quantity"] for s in it["stock"]), 3)
    it["stock_value"] = int(round(it["total_quantity"] * it["purchase_price"]))
    it["low"] = it["total_quantity"] <= it["min_quantity"] and it["min_quantity"] > 0
    return it


def list_items(query: str | None = None, location=None, low_only: bool = False) -> list[dict]:
    items = db.rows("SELECT i.*, s.name AS supplier_name FROM inventory_items i LEFT JOIN suppliers s ON s.id=i.supplier_id "
                    "WHERE i.active=1 ORDER BY i.name")
    stock = db.rows("SELECT st.item_id, l.code, l.name, st.quantity FROM stock st JOIN locations l ON l.id=st.location_id")
    by: dict[int, list] = {}
    for s in stock:
        by.setdefault(s["item_id"], []).append(s)
    out = []
    nq = normalize_ar(query) if query else None
    for it in items:
        if nq and nq not in normalize_ar(it["name"]) and nq not in it["code"].lower():
            continue
        st = by.get(it["id"], [])
        if location:
            from .ledger import resolve_location
            lc = resolve_location(location)["code"]
            st = [s for s in st if s["code"] == lc]
        it["stock"] = [{"code": s["code"], "name": s["name"], "quantity": s["quantity"]} for s in st if s["quantity"]]
        it["total_quantity"] = round(sum(s["quantity"] for s in st), 3)
        it["stock_value"] = int(round(it["total_quantity"] * it["purchase_price"]))
        it["low"] = it["min_quantity"] > 0 and it["total_quantity"] <= it["min_quantity"]
        if low_only and not it["low"]:
            continue
        out.append(it)
    return out


def item_ledger(item, date_from=None, date_to=None) -> dict:
    """كشف حركة صنف."""
    conn = db.get_conn()
    it = require_item(conn, item)
    where, params = ["m.item_id=?", "m.status='active'"], [it["id"]]
    if date_from:
        where.append("m.move_date>=?"); params.append(parse_date(date_from))
    if date_to:
        where.append("m.move_date<=?"); params.append(parse_date(date_to))
    moves = db.rows(
        "SELECT m.*, lf.name AS from_location, lt.name AS to_location, d.name AS to_department FROM stock_movements m "
        "LEFT JOIN locations lf ON lf.id=m.from_location_id LEFT JOIN locations lt ON lt.id=m.to_location_id "
        "LEFT JOIN departments d ON d.id=m.to_department_id WHERE " + " AND ".join(where) + " ORDER BY m.move_date, m.id", params)
    running = 0.0
    for m in moves:
        m["type_name"] = MOVE_NAMES[m["type"]]
        if m["type"] == "transfer":
            delta = 0.0
        elif m["to_location_id"]:
            delta = m["quantity"]
        else:
            delta = -m["quantity"]
        running = round(running + delta, 3)
        m["direction"] = "وارد" if delta > 0 else ("منصرف" if delta < 0 else "تحويل داخلي")
        m["balance_after"] = running
        m["value"] = int(round(m["quantity"] * m["unit_cost"]))
    return {"item": get_item(it["id"]), "movements": moves}


def valuation() -> dict:
    items = list_items()
    by_loc: dict[str, int] = {}
    for it in items:
        for s in it["stock"]:
            by_loc[s["name"]] = by_loc.get(s["name"], 0) + int(round(s["quantity"] * it["purchase_price"]))
    total = sum(it["stock_value"] for it in items)
    return {"total_value": total, "by_location": by_loc, "items_count": len(items),
            "low_items": [{"name": i["name"], "quantity": i["total_quantity"], "unit": i["unit"], "min": i["min_quantity"]}
                          for i in items if i["low"]]}


def locations() -> list[dict]:
    return db.rows("SELECT * FROM locations ORDER BY id")
