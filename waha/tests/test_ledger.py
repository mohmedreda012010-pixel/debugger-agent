import pytest
from app import db
from app.util import AppError
from app.services import ledger, inventory, workers, reports, audit

D = "2026-11-26"


def kitchen_expense(**kw):
    data = {"shift_date": D, "shift_type": "night", "department": "المطبخ", "kind": "expense", "total": 3500,
            "items": [{"name": "لحمة", "total": 1500}, {"name": "فراخ", "total": 800}, {"name": "أرز", "total": 450},
                      {"name": "زيت", "total": 350}, {"name": "خضار", "total": 400}]}
    data.update(kw)
    return data


def test_itemized_expense_sums_and_reports():
    t = ledger.create_transaction(kitchen_expense())
    assert t["total"] == 350000 and t["items_total"] == 350000
    assert len(t["items"]) == 5
    s = reports.summary(D, D)
    assert s["expenses"] == 350000 and s["cash_out"] == 350000 and s["revenue"] == 0
    assert s["result"]["label"] == "صافي عجز نقدي"
    k = [d for d in s["departments"] if d["code"] == "kitchen"][0]
    assert k["expense"] == 350000


def test_mismatch_requires_note():
    data = kitchen_expense(total=3600)
    with pytest.raises(AppError) as e:
        ledger.create_transaction(data)
    assert e.value.code == "mismatch" and e.value.extra["difference_amount"] == 10000
    t = ledger.create_transaction(kitchen_expense(total=3600, difference_note="مواصلات 100"))
    assert t["total"] == 360000 and t["items_total"] == 350000


def test_items_required_for_kitchen_expense_but_not_bathroom():
    with pytest.raises(AppError) as e:
        ledger.create_transaction({"shift_date": D, "shift_type": "day", "department": "kitchen", "kind": "expense", "total": 100})
    assert e.value.code == "items_required"
    t = ledger.create_transaction({"shift_date": D, "shift_type": "day", "department": "الحمام", "kind": "revenue", "total": 250})
    assert t["department_code"] == "bathroom"
    t2 = ledger.create_transaction({"shift_date": D, "shift_type": "day", "department": "حمام", "kind": "expense", "total": 50, "description": "منظفات"})
    assert t2["total"] == 5000


def test_item_math_error():
    with pytest.raises(AppError) as e:
        ledger.create_transaction(kitchen_expense(total=None, items=[{"name": "لحمة", "quantity": 3, "unit_price": 400, "total": 1500}]))
    assert e.value.code == "item_math"
    t = ledger.create_transaction(kitchen_expense(total=None, items=[{"name": "لحمة", "quantity": 3, "unit": "كيلو", "unit_price": 400}]))
    assert t["total"] == 120000


def test_duplicate_prevention_and_idempotency():
    t = ledger.create_transaction(kitchen_expense(), client_uuid="abc")
    again = ledger.create_transaction(kitchen_expense(), client_uuid="abc")
    assert again["id"] == t["id"] and again["idempotent_replay"]
    with pytest.raises(AppError) as e:
        ledger.create_transaction(kitchen_expense())
    assert e.value.code == "duplicate"
    ok = ledger.create_transaction(kitchen_expense(allow_duplicate=True))
    assert ok["id"] != t["id"]
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 2


def test_purchase_to_stock_then_issue_not_double_counted():
    t = ledger.create_transaction({"shift_date": D, "shift_type": "day", "department": "المخزن الكبير", "kind": "purchase",
                                   "items": [{"name": "مياه", "quantity": 20, "unit": "كرتونة", "unit_price": 60}],
                                   "receive_to_stock": True, "supplier": "شركة المياه"})
    assert t["total"] == 120000
    it = inventory.list_items("مياه")[0]
    assert it["total_quantity"] == 20 and it["purchase_price"] == 6000
    inventory.stock_operation({"operation": "issue", "item": "مياه", "quantity": 5, "from_location": "main_store",
                               "to_department": "البوفيه", "date": D, "shift_type": "day"})
    s = reports.summary(D, D)
    assert s["cash_out"] == 120000  # الصرف للبوفيه لم يُحتسب نقدية
    assert s["internal_consumption_value"] == 30000
    assert inventory.list_items("مياه")[0]["total_quantity"] == 15
    with pytest.raises(AppError) as e:
        inventory.stock_operation({"operation": "issue", "item": "مياه", "quantity": 50, "from_location": "main_store", "to_department": "buffet", "date": D})
    assert e.value.code == "insufficient_stock"


def test_update_void_restore_cycle():
    t = ledger.create_transaction(kitchen_expense())
    u = ledger.update_transaction(t["id"], {"items": [{"name": "لحمة", "total": 1600}, {"name": "فراخ", "total": 800}]},
                                  expected_version=t["version"])
    assert u["total"] == 240000 and u["version"] == 2
    with pytest.raises(AppError) as e:
        ledger.update_transaction(t["id"], {"notes": "x"}, expected_version=1)
    assert e.value.code == "conflict"
    upd_log = [a for a in audit.list_log("transaction", t["id"]) if a["action"] == "update"][0]
    r = ledger.restore_from_audit(upd_log["id"])
    assert r["total"] == 350000 and len(r["items"]) == 5
    v = ledger.void_transaction(t["id"], "خطأ")
    assert v["status"] == "void"
    assert reports.summary(D, D)["cash_out"] == 0
    void_log = [a for a in audit.list_log("transaction", t["id"]) if a["action"] == "void"][0]
    r2 = ledger.restore_from_audit(void_log["id"])
    assert r2["status"] == "active" and reports.summary(D, D)["cash_out"] == 350000
    with pytest.raises(AppError):
        ledger.restore_from_audit(void_log["id"])


def test_void_purchase_reverses_stock():
    t = ledger.create_transaction({"shift_date": D, "shift_type": "day", "department": "kitchen", "kind": "purchase",
                                   "items": [{"name": "سكر", "quantity": 10, "unit": "كيلو", "total": 400}], "receive_to_stock": True})
    assert inventory.list_items("سكر")[0]["total_quantity"] == 10
    ledger.void_transaction(t["id"], "غلط")
    assert inventory.list_items("سكر")[0]["total_quantity"] == 0
    log = [a for a in audit.list_log("transaction", t["id"]) if a["action"] == "void"][0]
    ledger.restore_from_audit(log["id"])
    assert inventory.list_items("سكر")[0]["total_quantity"] == 10


def test_closed_shift_blocks_entries():
    t = ledger.create_transaction({"shift_date": D, "shift_type": "day", "department": "market", "kind": "revenue", "total": 2000})
    ledger.close_shift(t["shift_id"], counted_cash=1900)
    with pytest.raises(AppError) as e:
        ledger.create_transaction({"shift_date": D, "shift_type": "day", "department": "market", "kind": "revenue", "total": 10})
    assert e.value.code == "shift_closed"
    r = reports.shift_report(shift_id=t["shift_id"])
    assert r["expected_cash"] == 200000
    assert r["cash_difference"]["label"] == "عجز في الدرج" and r["cash_difference"]["amount"] == 10000
    ledger.reopen_shift(t["shift_id"])
    ledger.create_transaction({"shift_date": D, "shift_type": "day", "department": "market", "kind": "revenue", "total": 10})


def test_supply_on_credit():
    t = ledger.create_transaction({"shift_date": D, "shift_type": "day", "department": "التوريدات", "kind": "supply",
                                   "items": [{"name": "فحم", "total": 1000}], "paid_amount": 600, "supplier": "الحاج سعيد"})
    s = reports.summary(D, D)
    assert s["purchases"] == 100000 and s["cash_out"] == 60000 and s["supplier_credit"] == 40000
    sup = reports.suppliers_report(D, D)[0]
    assert sup["name"] == "الحاج سعيد" and sup["credit"] == 40000


def test_workers_balance_and_advances():
    w = workers.create_worker({"name": "أحمد محمد", "salary_type": "daily", "salary_amount": 300, "start_date": "2026-11-01", "phone": "01000000000"})
    assert w["phone"] == "01000000000"
    assert db.scalar("SELECT phone_enc FROM workers") != "01000000000"  # مشفر
    for d in ("2026-11-24", "2026-11-25", "2026-11-26"):
        workers.add_entry({"worker": "أحمد", "type": "attendance", "date": d})
    workers.add_entry({"worker": "أحمد", "type": "absence", "date": "2026-11-27"})
    with pytest.raises(AppError):
        workers.add_entry({"worker": "أحمد", "type": "attendance", "date": "2026-11-27"})
    r = workers.add_entry({"worker": "احمد", "type": "advance", "amount": 500, "date": D, "shift_type": "night"})
    b = r["balance"]
    assert b["earned"] == 90000 and b["advances"] == 50000 and b["net"] == 40000
    assert b["balance"]["label"] == "مستحق له" and b["open_advances"] == 50000
    s = reports.summary(D, D)
    assert s["advances"] == 50000 and s["cash_out"] == 50000
    with pytest.raises(AppError) as e:
        workers.add_entry({"worker": "احمد", "type": "advance", "amount": 500, "date": D, "shift_type": "night"})
    assert e.value.code == "duplicate"
    workers.add_entry({"worker": "احمد", "type": "payment", "amount": 400, "date": D, "shift_type": "night"})
    b = workers.balance(w["id"])
    assert b["net"] == 0 and b["open_advances"] == 0 and b["balance"]["label"] == "خالص"
    # إلغاء السلفة يرجع الرصيد ويلغي العملية النقدية
    adv = [e for e in workers.get_worker(w["id"])["entries"] if e["type"] == "advance"][0]
    workers.void_entry(adv["id"], "خطأ")
    assert workers.balance(w["id"])["net"] == 50000
    assert reports.summary(D, D)["advances"] == 0


def test_monthly_worker():
    w = workers.create_worker({"name": "محمود", "salary_type": "monthly", "salary_amount": 6000, "start_date": "2026-11-01"})
    workers.add_entry({"worker": "محمود", "type": "absence", "date": "2026-11-05", "days": 2})
    b = workers.balance(w["id"], "2026-11-01", "2026-11-30")
    assert b["worked_days"] == 28 and b["earned"] == 560000


def test_stock_count_and_transfer():
    inventory.create_item({"name": "كوكاكولا", "unit": "علبة", "purchase_price": 10, "sale_price": 15, "min_quantity": 10,
                           "initial_quantity": 50, "location": "main_store"})
    inventory.stock_operation({"operation": "transfer", "item": "كوكاكولا", "quantity": 20, "from_location": "المخزن الكبير", "to_location": "الماركت"})
    it = inventory.list_items("كوكاكولا")[0]
    assert it["total_quantity"] == 50
    res = inventory.stock_count("market", [{"item": "كوكاكولا", "actual_quantity": 18}])
    assert res["lines"][0]["status"] == "عجز" and res["lines"][0]["difference"] == 2
    assert inventory.list_items("كوكاكولا")[0]["total_quantity"] == 48
    led = inventory.item_ledger("كوكاكولا")
    assert led["movements"][-1]["balance_after"] == 48
    assert reports.summary("2026-01-01", "2026-12-31")["cash_out"] == 0


def test_receive_later():
    t = ledger.create_transaction({"shift_date": D, "shift_type": "day", "department": "الماركت", "kind": "purchase",
                                   "items": [{"name": "شيبسي", "quantity": 100, "unit": "كيس", "total": 500}]})
    assert not inventory.list_items("شيبسي")
    inventory.receive_purchase(t["id"], lines=[{"item_line_id": t["items"][0]["id"], "quantity": 95}])
    it = inventory.list_items("شيبسي")[0]
    assert it["total_quantity"] == 95 and it["stock"][0]["code"] == "market"
    with pytest.raises(AppError):
        inventory.receive_purchase(t["id"])
    assert reports.summary(D, D)["cash_out"] == 50000


def test_reports_daily_compare_and_dashboard():
    ledger.create_transaction({"shift_date": D, "shift_type": "day", "department": "kitchen", "kind": "revenue", "total": 5000})
    ledger.create_transaction({"shift_date": D, "shift_type": "night", "department": "kitchen", "kind": "revenue", "total": 7000})
    ledger.create_transaction(kitchen_expense())
    r = reports.daily_report(D)
    assert r["day"]["summary"]["revenue"] == 500000
    assert r["night"]["summary"]["net"] == 350000
    assert r["comparison"]["higher_revenue"] == "شفت الليل"
    assert r["weekday"] == "الخميس"
    p = reports.period_report("month", D)
    assert p["summary"]["revenue"] == 1200000
    c = reports.compare("2026-10-01", "2026-10-31", "2026-11-01", "2026-11-30")
    assert c["metrics"][0]["direction"] == "زيادة"
    reports.dashboard()
    cons = reports.item_consumption("لحمه", "2026-11-01", "2026-11-30")
    assert cons["cash_total"] == 150000
    assert "واحة" in reports.to_text("daily", r)


def test_search():
    ledger.create_transaction(kitchen_expense(description="مشتريات السوق"))
    workers.create_worker({"name": "أحمد", "salary_type": "daily", "salary_amount": 200})
    from app.services import search
    assert any(r["type"] == "worker" for r in search.search("احمد")["results"])
    assert any(r["type"] == "transaction" for r in search.search("فراخ")["results"])
    assert any(r["type"] == "transaction" for r in search.search("3500")["results"])
    assert any(r["type"] == "transaction" for r in search.search(D)["results"])


def test_dry_run_does_not_persist():
    with db.tx(dry_run=True):
        ledger.create_transaction(kitchen_expense())
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 0
    ledger.create_transaction(kitchen_expense())
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 1
