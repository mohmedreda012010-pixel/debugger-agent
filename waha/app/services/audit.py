"""سجل المراجعة: يحفظ صورة كاملة قبل وبعد كل عملية، لإمكانية الاسترجاع."""
from __future__ import annotations

import json

from .. import db
from ..util import jdump

ENTITY_NAMES = {
    "transaction": "عملية مالية",
    "stock_movement": "حركة مخزن",
    "inventory_item": "صنف مخزن",
    "worker": "عامل",
    "worker_entry": "قيد عامل",
    "shift": "شفت",
    "stock_count": "جرد",
    "supplier": "مورد",
    "settings": "الإعدادات",
    "backup": "نسخة احتياطية",
}
ACTION_NAMES = {
    "create": "إنشاء",
    "update": "تعديل",
    "void": "إلغاء",
    "restore": "استرجاع",
    "close": "إغلاق",
    "reopen": "إعادة فتح",
    "receive": "استلام",
}


def log(conn, entity: str, entity_id: int, action: str, before=None, after=None, source: str = "ui", summary: str = "") -> int:
    cur = conn.execute(
        "INSERT INTO audit_log(entity,entity_id,action,before_json,after_json,source,summary) VALUES(?,?,?,?,?,?,?)",
        (
            entity,
            entity_id,
            action,
            jdump(before) if before is not None else None,
            jdump(after) if after is not None else None,
            source,
            summary,
        ),
    )
    return cur.lastrowid


def list_log(entity: str | None = None, entity_id: int | None = None, limit: int = 100, offset: int = 0) -> list[dict]:
    where, params = [], []
    if entity:
        where.append("entity=?")
        params.append(entity)
    if entity_id:
        where.append("entity_id=?")
        params.append(entity_id)
    sql = "SELECT * FROM audit_log"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
    out = []
    for r in db.rows(sql, (*params, limit, offset)):
        r["entity_name"] = ENTITY_NAMES.get(r["entity"], r["entity"])
        r["action_name"] = ACTION_NAMES.get(r["action"], r["action"])
        r["before"] = json.loads(r.pop("before_json")) if r.get("before_json") else None
        r["after"] = json.loads(r.pop("after_json")) if r.get("after_json") else None
        r["restorable"] = r["entity"] == "transaction" and r["action"] in ("update", "void", "create") and not r["reverted_by"]
        out.append(r)
    return out
