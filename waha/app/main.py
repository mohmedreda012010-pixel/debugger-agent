"""خادم دفتر واحة العرب الذكي."""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import Body, Depends, FastAPI, File, Header, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import db, security
from .ai import agent, tools
from .services import audit, backup, export, inventory, ledger, reports, search, workers
from .util import AppError, KIND_NAMES, SHIFT_NAMES, WORKER_ENTRY_NAMES, period_range, today

STATIC = Path(__file__).resolve().parent.parent / "static"



def _load_env_file() -> None:
    env = Path(__file__).resolve().parent.parent / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


@asynccontextmanager
async def lifespan(_app):
    _load_env_file()
    db.init_db()
    if os.environ.get("WAHA_DISABLE_BACKUP_SCHEDULER") != "1":
        backup.start_scheduler()
    yield


app = FastAPI(title="دفتر واحة العرب الذكي", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


@app.exception_handler(AppError)
async def app_error_handler(_req: Request, e: AppError):
    return JSONResponse({"error": e.message, "code": e.code, "details": e.extra}, status_code=e.status)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Permissions-Policy"] = "microphone=(self), camera=()"
    if request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


# ------------------------------------------------------------------ المصادقة
def auth(authorization: str | None = Header(default=None)) -> str:
    token = (authorization or "").removeprefix("Bearer ").strip()
    security.check_session(token)
    return token


def pin_guard(token: str = Depends(auth), x_pin: str | None = Header(default=None)) -> str:
    security.require_pin(token, x_pin)
    return token


@app.get("/api/status")
def status():
    return {"owner_exists": security.owner_exists(),
            "ai_configured": bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")),
            "server_time": today()}


@app.post("/api/setup")
def setup(body: dict = Body(...)):
    security.setup_owner(body.get("username", ""), body.get("password", ""), str(body.get("pin", "")))
    return {"token": security.login(body["username"], body["password"])}


@app.post("/api/login")
def login(body: dict = Body(...)):
    return {"token": security.login(body.get("username", ""), body.get("password", ""))}


@app.post("/api/logout")
def logout(token: str = Depends(auth)):
    security.logout(token)
    return {"ok": True}


@app.post("/api/pin/verify")
def pin_verify(body: dict = Body(...), token: str = Depends(auth)):
    security.verify_pin(token, str(body.get("pin", "")))
    return {"ok": True, "valid_minutes": security.PIN_WINDOW_MIN}


@app.post("/api/credentials")
def credentials(body: dict = Body(...), _t: str = Depends(pin_guard)):
    security.change_credentials(body.get("old_password", ""), body.get("new_password"), body.get("new_pin"))
    return {"ok": True}


# ------------------------------------------------------------------ عام
@app.get("/api/meta")
def meta(_t: str = Depends(auth)):
    cd, ct = ledger.current_shift()
    return {
        "departments": ledger.departments(), "locations": inventory.locations(),
        "kinds": KIND_NAMES, "kind_rules": {k: sorted(v) for k, v in ledger.KIND_RULES.items()},
        "worker_entry_types": WORKER_ENTRY_NAMES, "shift_names": SHIFT_NAMES,
        "settings": {r["key"]: r["value"] for r in db.rows("SELECT * FROM settings")},
        "current_shift": {"date": cd, "type": ct}, "today": today(),
        "suppliers": db.rows("SELECT id, name FROM suppliers WHERE active=1 ORDER BY name"),
        "workers": db.rows("SELECT id, name, salary_type FROM workers WHERE active=1 ORDER BY name"),
        "items": db.rows("SELECT id, code, name, unit FROM inventory_items WHERE active=1 ORDER BY name"),
    }


ALLOWED_SETTINGS = {"theme_primary", "theme_accent", "day_shift_start", "day_shift_end", "night_shift_start", "night_shift_end",
                    "backup_keep_days", "restaurant_name"}


@app.put("/api/settings")
def update_settings(body: dict = Body(...), _t: str = Depends(pin_guard)):
    with db.tx() as c:
        before = {r["key"]: r["value"] for r in c.execute("SELECT * FROM settings")}
        for k, v in body.items():
            if k in ALLOWED_SETTINGS:
                c.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, str(v)))
        after = {r["key"]: r["value"] for r in c.execute("SELECT * FROM settings")}
        audit.log(c, "settings", 1, "update", before=before, after=after, summary="تعديل الإعدادات")
    return after


@app.get("/api/dashboard")
def dashboard(_t: str = Depends(auth)):
    return reports.dashboard()


# ------------------------------------------------------------------ الشفتات
@app.get("/api/shifts")
def shifts(date_from: str | None = None, date_to: str | None = None, _t: str = Depends(auth)):
    return ledger.list_shifts(date_from, date_to)


@app.post("/api/shifts/open")
def shift_open(body: dict = Body(...), _t: str = Depends(auth)):
    return ledger.open_shift(body.get("date"), body.get("shift_type"), body.get("start_time"), body.get("end_time"),
                             body.get("opening_cash"), body.get("notes"))


@app.post("/api/shifts/{sid}/close")
def shift_close(sid: int, body: dict = Body(default={}), _t: str = Depends(auth)):
    return ledger.close_shift(sid, body.get("counted_cash"), body.get("notes"))


@app.post("/api/shifts/{sid}/reopen")
def shift_reopen(sid: int, _t: str = Depends(pin_guard)):
    return ledger.reopen_shift(sid)


# ------------------------------------------------------------------ العمليات المالية
@app.get("/api/transactions")
def txns(date_from: str | None = None, date_to: str | None = None, shift_type: str | None = None, department: str | None = None,
         kind: str | None = None, include_void: bool = False, shift_id: int | None = None, limit: int = 100, offset: int = 0,
         _t: str = Depends(auth)):
    return ledger.list_transactions({"date_from": date_from, "date_to": date_to, "shift_type": shift_type, "department": department,
                                     "kind": kind, "include_void": include_void, "shift_id": shift_id}, min(limit, 500), offset)


@app.get("/api/transactions/{tid}")
def txn(tid: int, _t: str = Depends(auth)):
    t = ledger.get_transaction(tid)
    t["history"] = audit.list_log("transaction", tid)
    return t


@app.post("/api/transactions")
def txn_create(body: dict = Body(...), _t: str = Depends(auth)):
    return ledger.create_transaction(body, source="ui", client_uuid=body.get("client_uuid"))


@app.put("/api/transactions/{tid}")
def txn_update(tid: int, body: dict = Body(...), _t: str = Depends(pin_guard)):
    changes = {k: v for k, v in body.items() if k not in ("version", "client_uuid")}
    return ledger.update_transaction(tid, changes, body.get("version"))


@app.post("/api/transactions/{tid}/void")
def txn_void(tid: int, body: dict = Body(...), _t: str = Depends(pin_guard)):
    return ledger.void_transaction(tid, body.get("reason", ""), expected_version=body.get("version"))


# ------------------------------------------------------------------ المخازن
@app.get("/api/inventory/items")
def inv_items(q: str | None = None, location: str | None = None, low_only: bool = False, _t: str = Depends(auth)):
    return {"items": inventory.list_items(q, location, low_only), "valuation": inventory.valuation()}


@app.post("/api/inventory/items")
def inv_create(body: dict = Body(...), _t: str = Depends(auth)):
    return inventory.create_item(body)


@app.put("/api/inventory/items/{iid}")
def inv_update(iid: int, body: dict = Body(...), _t: str = Depends(pin_guard)):
    return inventory.update_item(iid, body, body.get("version"))


@app.get("/api/inventory/items/{iid}/ledger")
def inv_ledger(iid: int, date_from: str | None = None, date_to: str | None = None, _t: str = Depends(auth)):
    return inventory.item_ledger(iid, date_from, date_to)


@app.post("/api/inventory/move")
def inv_move(body: dict = Body(...), _t: str = Depends(auth)):
    return inventory.stock_operation(body, client_uuid=body.get("client_uuid"))


@app.post("/api/inventory/movements/{mid}/void")
def inv_move_void(mid: int, body: dict = Body(default={}), _t: str = Depends(pin_guard)):
    return inventory.void_movement(mid, body.get("reason", ""))


@app.post("/api/inventory/count")
def inv_count(body: dict = Body(...), _t: str = Depends(auth)):
    return inventory.stock_count(body.get("location"), body.get("lines") or [], body.get("notes"), body.get("date"))


@app.get("/api/inventory/counts")
def inv_counts(_t: str = Depends(auth)):
    counts = db.rows("SELECT c.*, l.name location FROM stock_counts c JOIN locations l ON l.id=c.location_id ORDER BY c.id DESC LIMIT 50")
    for c in counts:
        c["lines"] = db.rows("SELECT cl.*, i.name, i.unit FROM stock_count_lines cl JOIN inventory_items i ON i.id=cl.item_id WHERE count_id=?", (c["id"],))
    return counts


@app.post("/api/inventory/receive/{tid}")
def inv_receive(tid: int, body: dict = Body(default={}), _t: str = Depends(auth)):
    return inventory.receive_purchase(tid, body.get("location"), body.get("lines"))


@app.get("/api/inventory/pending-receipts")
def inv_pending(_t: str = Depends(auth)):
    ids = {r["id"] for r in db.rows(
        "SELECT t.id FROM transactions t WHERE t.status='active' AND t.kind IN ('purchase','supply') "
        "AND NOT EXISTS (SELECT 1 FROM stock_movements m WHERE m.transaction_id=t.id AND m.status='active') "
        "AND t.txn_date >= date('now','-60 day')")}
    return [t for t in ledger.list_transactions({"date_from": "2000-01-01"}, limit=500) if t["id"] in ids]


# ------------------------------------------------------------------ العمال
@app.get("/api/workers")
def workers_list(include_inactive: bool = False, _t: str = Depends(auth)):
    return workers.list_workers(include_inactive)


@app.post("/api/workers")
def workers_create(body: dict = Body(...), _t: str = Depends(auth)):
    return workers.create_worker(body)


@app.get("/api/workers/{wid}")
def worker_get(wid: int, date_from: str | None = None, date_to: str | None = None, _t: str = Depends(auth)):
    w = workers.get_worker(wid)
    if date_from or date_to:
        w["period_balance"] = workers.balance(wid, date_from, date_to)
    return w


@app.put("/api/workers/{wid}")
def worker_update(wid: int, body: dict = Body(...), _t: str = Depends(pin_guard)):
    return workers.update_worker(wid, body, body.get("version"))


@app.post("/api/workers/entries")
def worker_entry(body: dict = Body(...), _t: str = Depends(auth)):
    return workers.add_entry(body, client_uuid=body.get("client_uuid"))


@app.post("/api/workers/entries/{eid}/void")
def worker_entry_void(eid: int, body: dict = Body(default={}), _t: str = Depends(pin_guard)):
    return workers.void_entry(eid, body.get("reason", ""))


@app.get("/api/suppliers")
def suppliers(_t: str = Depends(auth)):
    return db.rows("SELECT id, name, notes FROM suppliers ORDER BY name")


# ------------------------------------------------------------------ التقارير
def _report(kind: str, p: dict):
    ref = p.get("date") or today()
    f, t = p.get("date_from"), p.get("date_to")
    st, dept = p.get("shift_type") or None, p.get("department") or None
    if kind == "daily":
        return reports.daily_report(ref)
    if kind in ("week", "month", "year"):
        return reports.period_report(kind, ref, shift_type=st, department=dept)
    if kind == "custom":
        return reports.period_report("custom", date_from=f, date_to=t, shift_type=st, department=dept)
    if kind == "shift":
        return reports.shift_report(shift_id=int(p["shift_id"])) if p.get("shift_id") else reports.shift_report(shift_date=ref, shift_type=st or "day")
    f = f or period_range("month", ref)[0]
    t = t or period_range("month", ref)[1]
    if kind == "items":
        return {"period": {"from": f, "to": t}, "items": reports.items_breakdown(f, t, st, dept, p.get("item"))}
    if kind == "workers":
        return reports.workers_report(f, t)
    if kind == "inventory":
        return reports.inventory_report()
    if kind == "suppliers":
        return {"period": {"from": f, "to": t}, "suppliers": reports.suppliers_report(f, t)}
    if kind == "expenses":
        return dict(reports.expenses_report(f, t, st, dept), period={"from": f, "to": t})
    if kind == "revenue":
        return dict(reports.revenue_report(f, t, st, dept), period={"from": f, "to": t})
    if kind == "department":
        return reports.period_report("custom", date_from=f, date_to=t, shift_type=st, department=dept)
    if kind == "compare":
        return reports.compare(p["a_from"], p["a_to"], p["b_from"], p["b_to"], dept, st)
    raise AppError("نوع تقرير غير معروف")


@app.get("/api/reports/{kind}")
def report(kind: str, request: Request, _t: str = Depends(auth)):
    return _report(kind, dict(request.query_params))


def _xlsx(data: bytes, name: str) -> Response:
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@app.get("/api/reports/{kind}/excel")
def report_excel(kind: str, request: Request, _t: str = Depends(auth)):
    p = dict(request.query_params)
    r = _report(kind, p)
    p2 = lambda c: round((c or 0) / 100, 2)  # noqa: E731
    if kind == "daily":
        s = r["total"]
        txs = ledger.list_transactions({"date_from": r["date"], "date_to": r["date"]}, limit=2000)
        return _xlsx(export.summary_workbook(f"تقرير يوم {r['date']}", s, r["items"], transactions=txs), f"waha-daily-{r['date']}.xlsx")
    if kind in ("week", "month", "year", "custom", "department"):
        s = r["summary"]
        txs = ledger.list_transactions({"date_from": s["period"]["from"], "date_to": s["period"]["to"],
                                        "department": p.get("department") or None, "shift_type": p.get("shift_type") or None}, limit=5000)
        return _xlsx(export.summary_workbook(f"تقرير {r['type_name']}", s, r["items"], r["daily"], txs),
                     f"waha-{kind}-{s['period']['from']}.xlsx")
    if kind == "shift":
        if not r.get("exists"):
            raise AppError("لا توجد بيانات لهذا الشفت", 404)
        return _xlsx(export.summary_workbook(f"{r['shift']['name']} {r['shift']['shift_date']}", r["summary"], r["items"],
                                             transactions=r["transactions"]), f"waha-shift-{r['shift']['shift_date']}.xlsx")
    if kind == "items":
        return _xlsx(export.table_workbook("الأصناف", ["الصنف", "القسم", "الكمية", "الوحدة", "عدد المرات", "الإجمالي"],
                                           [[i["name"], i["department"], i["quantity"] or "", i["unit"] or "", i["times"], p2(i["total"])] for i in r["items"]]),
                     "waha-items.xlsx")
    if kind == "workers":
        return _xlsx(export.table_workbook("العمال", ["العامل", "أيام الحضور", "الغياب", "الإجازات", "المستحق", "المكافآت", "الخصومات", "السلف", "المدفوع", "الرصيد"],
                                           [[w["name"], w["attendance_days"], w["absence_days"], w["leave_days"] + w["unpaid_leave_days"], p2(w["earned"]),
                                             p2(w["bonuses"]), p2(w["deductions"]), p2(w["advances"]), p2(w["paid"]), w["balance"]["text"]] for w in r["workers"]]),
                     "waha-workers.xlsx")
    if kind == "inventory":
        return _xlsx(export.table_workbook("المخزن", ["الكود", "الصنف", "الوحدة", "الكمية", "الحد الأدنى", "سعر الشراء", "سعر البيع", "القيمة", "الحالة"],
                                           [[i["code"], i["name"], i["unit"], i["total_quantity"], i["min_quantity"], p2(i["purchase_price"]),
                                             p2(i["sale_price"]), p2(i["stock_value"]), "ناقص" if i["low"] else "متوفر"] for i in r["items"]]),
                     "waha-inventory.xlsx")
    if kind == "suppliers":
        return _xlsx(export.table_workbook("الموردين", ["المورد", "عدد العمليات", "الإجمالي", "المدفوع", "الآجل"],
                                           [[s["name"], s["n"], p2(s["total"]), p2(s["paid"]), p2(s["credit"])] for s in r["suppliers"]]),
                     "waha-suppliers.xlsx")
    if kind in ("expenses", "revenue"):
        rows = [[t["id"], t["txn_date"], t["shift_name"], t["department"], t.get("kind_name", "إيراد"), p2(t.get("paid_amount", t["total"])),
                 t.get("description") or ""] for t in r["transactions"]]
        return _xlsx(export.table_workbook("المصروفات" if kind == "expenses" else "الإيرادات",
                                           ["رقم", "التاريخ", "الشفت", "القسم", "النوع", "المبلغ", "البيان"], rows), f"waha-{kind}.xlsx")
    if kind == "compare":
        return _xlsx(export.table_workbook("مقارنة", ["البند", "الفترة الأولى", "الفترة الثانية", "الفرق", "الاتجاه", "النسبة %"],
                                           [[m["name"], p2(m["first"]), p2(m["second"]), p2(m["difference"]), m["direction"], m["percent"] or ""]
                                            for m in r["metrics"]]), "waha-compare.xlsx")
    raise AppError("لا يدعم هذا التقرير التصدير")


@app.get("/api/reports/{kind}/text")
def report_text(kind: str, request: Request, _t: str = Depends(auth)):
    p = dict(request.query_params)
    if kind not in ("daily", "week", "month", "year", "custom"):
        raise AppError("المشاركة النصية متاحة للتقارير اليومية والفترات")
    r = _report(kind, p)
    return {"text": reports.to_text("daily" if kind == "daily" else "period", r)}


@app.get("/api/search")
def search_api(q: str = "", _t: str = Depends(auth)):
    return search.search(q)


@app.get("/api/audit")
def audit_api(entity: str | None = None, entity_id: int | None = None, limit: int = 100, offset: int = 0, _t: str = Depends(auth)):
    return audit.list_log(entity, entity_id, min(limit, 500), offset)


@app.post("/api/audit/{aid}/restore")
def audit_restore(aid: int, _t: str = Depends(pin_guard)):
    return ledger.restore_from_audit(aid)


# ------------------------------------------------------------------ المساعد الذكي
@app.post("/api/ai/chat")
def ai_chat(body: dict = Body(...), _t: str = Depends(auth)):
    return agent.chat(body.get("conversation_id"), body.get("message", ""))


@app.get("/api/ai/conversations")
def ai_convs(_t: str = Depends(auth)):
    return db.rows("SELECT * FROM ai_conversations ORDER BY updated_at DESC LIMIT 50")


@app.post("/api/ai/conversations")
def ai_new_conv(_t: str = Depends(auth)):
    return {"id": agent.new_conversation()}


@app.get("/api/ai/conversations/{cid}")
def ai_conv(cid: int, _t: str = Depends(auth)):
    return agent.history(cid)


@app.post("/api/ai/proposals/{pid}/confirm")
def ai_confirm(pid: int, token: str = Depends(auth), x_pin: str | None = Header(default=None)):
    p = db.row("SELECT * FROM ai_proposals WHERE id=?", (pid,))
    if not p:
        raise AppError("الاقتراح غير موجود", 404)
    if p["requires_pin"] and p["status"] == "pending":
        security.require_pin(token, x_pin)
    try:
        return tools.confirm_proposal(pid)
    except AppError as e:
        if e.code not in ("pin_required", "bad_pin"):
            tools.mark_failed(pid, e.message)
        raise


@app.post("/api/ai/proposals/{pid}/cancel")
def ai_cancel(pid: int, _t: str = Depends(auth)):
    return tools.cancel_proposal(pid)


# ------------------------------------------------------------------ المزامنة (العمل دون إنترنت)
SYNC_HANDLERS = {
    "transaction.create": lambda p, u: ledger.create_transaction(p, source="sync", client_uuid=u),
    "stock.move": lambda p, u: inventory.stock_operation(p, source="sync", client_uuid=u),
    "worker.entry": lambda p, u: workers.add_entry(p, source="sync", client_uuid=u),
}


@app.post("/api/sync")
def sync(body: dict = Body(...), _t: str = Depends(auth)):
    """يستقبل العمليات المسجلة على الجهاز أثناء انقطاع الإنترنت. كل عملية لها client_uuid فلا تتكرر أبداً."""
    results = []
    for op in (body.get("ops") or [])[:500]:
        u = op.get("client_uuid")
        if not u or op.get("type") not in SYNC_HANDLERS:
            results.append({"client_uuid": u, "status": "rejected", "error": "عملية غير صالحة"})
            continue
        try:
            res = SYNC_HANDLERS[op["type"]](op.get("payload") or {}, u)
            replay = bool(res.get("idempotent_replay"))
            results.append({"client_uuid": u, "status": "duplicate_ignored" if replay else "applied"})
        except AppError as e:
            results.append({"client_uuid": u, "status": "rejected", "error": e.message, "code": e.code})
    return {"results": results}


# ------------------------------------------------------------------ النسخ الاحتياطي
@app.get("/api/backups")
def backups(_t: str = Depends(auth)):
    return backup.list_backups()


@app.post("/api/backups")
def backup_create(_t: str = Depends(pin_guard)):
    return backup.create_backup("manual")


@app.get("/api/backups/{name}/download")
def backup_download(name: str, _t: str = Depends(pin_guard)):
    return FileResponse(backup.backup_path(name), filename=name, media_type="application/octet-stream")


@app.post("/api/backups/{name}/restore")
def backup_restore(name: str, _t: str = Depends(pin_guard)):
    return backup.restore_file(name)


@app.post("/api/backups/upload-restore")
async def backup_upload_restore(file: UploadFile = File(...), _t: str = Depends(pin_guard)):
    data = await file.read()
    if len(data) > 500 * 1024 * 1024:
        raise AppError("الملف كبير جداً")
    return backup.restore_bytes(data)


# ------------------------------------------------------------------ الواجهة
@app.get("/sw.js")
def sw():
    return FileResponse(STATIC / "sw.js", media_type="application/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/{path:path}")
def spa(path: str):
    if path.startswith("api/"):
        raise AppError("غير موجود", 404)
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})
