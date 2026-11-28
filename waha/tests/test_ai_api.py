import io
import json

import pytest
from anthropic.types.beta import BetaMessage
from fastapi.testclient import TestClient

from app import db
from app.ai import agent
from app.main import app

D = "2026-11-26"


def msg(content, stop="end_turn"):
    return BetaMessage.model_validate({
        "id": "msg_x", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
        "content": content, "stop_reason": stop, "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    })


class FakeClient:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        outer = self

        class _M:
            def create(self, **kw):
                outer.calls.append(json.loads(json.dumps(kw["messages"], default=str)))
                assert kw["model"] == "claude-opus-5-5"
                assert "tool_choice" not in kw
                return outer.script.pop(0)

        class _B:
            messages = _M()

        self.beta = _B()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("WAHA_DISABLE_BACKUP_SCHEDULER", "1")
    with TestClient(app) as c:
        r = c.post("/api/setup", json={"username": "owner", "password": "secret-pass", "pin": "1234"})
        assert r.status_code == 200, r.text
        c.headers["Authorization"] = "Bearer " + r.json()["token"]
        yield c


KITCHEN_TOOL = {"type": "tool_use", "id": "tu_1", "name": "propose_transaction", "input": {
    "department": "kitchen", "kind": "expense", "shift_date": D, "shift_type": "night", "total": 3500,
    "items": [{"name": "لحمة", "total": 1500}, {"name": "فراخ", "total": 800}, {"name": "أرز", "total": 450},
              {"name": "زيت", "total": 350}, {"name": "خضار", "total": 400}]}}


def test_single_owner_and_auth(client):
    assert client.post("/api/setup", json={"username": "x", "password": "another-pass", "pin": "9999"}).status_code == 409
    bare = TestClient(app)
    assert bare.get("/api/dashboard").status_code == 401
    assert bare.post("/api/login", json={"username": "owner", "password": "wrong"}).status_code == 401
    assert bare.post("/api/login", json={"username": "owner", "password": "secret-pass"}).status_code == 200


def test_ai_proposal_then_confirm_once(client, monkeypatch):
    fake = FakeClient([
        msg([{"type": "thinking", "thinking": "", "signature": "sig"}, KITCHEN_TOOL], "tool_use"),
        msg([{"type": "text", "text": "راجع البيانات واضغط موافق."}]),
    ])
    monkeypatch.setattr(agent, "client_factory", lambda: fake)
    r = client.post("/api/ai/chat", json={"message": "المطبخ صرف 1500 لحمة و800 فراخ و450 أرز و350 زيت و400 خضار الإجمالي 3500 شفت الليل"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert len(data["proposals"]) == 1
    p = data["proposals"][0]
    assert p["summary"]["total"] == 350000 and len(p["summary"]["items"]) == 5
    # لم يُحفظ شيء قبل الموافقة
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 0
    # الكتل (ومنها thinking) أعيدت كما هي في الطلب الثاني
    second = fake.calls[1]
    assert second[1]["content"][0]["type"] == "thinking" and second[1]["content"][0]["signature"] == "sig"
    assert second[2]["content"][0]["type"] == "tool_result"
    c1 = client.post(f"/api/ai/proposals/{p['id']}/confirm")
    assert c1.status_code == 200, c1.text
    c2 = client.post(f"/api/ai/proposals/{p['id']}/confirm")
    assert c2.json().get("already")
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 1
    assert db.scalar("SELECT source FROM transactions") == "ai"
    # المحادثة التالية تُبلغ Claude بالموافقة
    fake2 = FakeClient([msg([{"type": "text", "text": "تمام"}])])
    monkeypatch.setattr(agent, "client_factory", lambda: fake2)
    client.post("/api/ai/chat", json={"conversation_id": data["conversation_id"], "message": "شكراً"})
    last_user = fake2.calls[0][-1]["content"][0]["text"]
    assert "وافق" in last_user and "عملية رقم" in last_user


def test_ai_duplicate_and_mismatch_reported_to_claude(client, monkeypatch):
    client.post("/api/transactions", json=KITCHEN_TOOL["input"])
    bad = json.loads(json.dumps(KITCHEN_TOOL))
    bad["id"] = "tu_2"
    bad["input"]["total"] = 3600
    fake = FakeClient([msg([KITCHEN_TOOL, bad], "tool_use"), msg([{"type": "text", "text": "في مشكلة"}])])
    monkeypatch.setattr(agent, "client_factory", lambda: fake)
    r = client.post("/api/ai/chat", json={"message": "سجل تاني"}).json()
    assert r["proposals"] == []
    results = fake.calls[1][-1]["content"]
    assert results[0]["is_error"] and "duplicate" in results[0]["content"]
    assert results[1]["is_error"] and "mismatch" in results[1]["content"]
    assert '"difference_amount": 100.0' in results[1]["content"]  # الفرق بالجنيه لـ Claude
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 1


def test_ai_read_tool_and_void_requires_pin(client, monkeypatch):
    t = client.post("/api/transactions", json=KITCHEN_TOOL["input"]).json()
    fake = FakeClient([
        msg([{"type": "tool_use", "id": "r1", "name": "get_summary", "input": {"date_from": D, "date_to": D}}], "tool_use"),
        msg([{"type": "tool_use", "id": "w1", "name": "propose_void_transaction", "input": {"id": t["id"], "reason": "مكررة"}}], "tool_use"),
        msg([{"type": "text", "text": "محتاج PIN"}]),
    ])
    monkeypatch.setattr(agent, "client_factory", lambda: fake)
    r = client.post("/api/ai/chat", json={"message": "الغي عملية المطبخ"}).json()
    summ = json.loads(fake.calls[1][-1]["content"][0]["content"])
    assert summ["expenses"] == 3500.0
    p = r["proposals"][0]
    assert p["requires_pin"]
    assert client.post(f"/api/ai/proposals/{p['id']}/confirm").status_code == 403
    assert client.post(f"/api/ai/proposals/{p['id']}/confirm", headers={"X-PIN": "0000"}).status_code == 403
    ok = client.post(f"/api/ai/proposals/{p['id']}/confirm", headers={"X-PIN": "1234"})
    assert ok.status_code == 200, ok.text
    assert db.scalar("SELECT status FROM transactions WHERE id=?", (t["id"],)) == "void"


def test_ai_without_key(client, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.setattr(agent, "client_factory", agent._client)
    r = client.post("/api/ai/chat", json={"message": "كام المصروفات؟"})
    assert r.status_code == 503 and r.json()["code"] == "no_api_key"


def test_pin_protection_on_edit(client):
    t = client.post("/api/transactions", json=KITCHEN_TOOL["input"]).json()
    assert client.put(f"/api/transactions/{t['id']}", json={"notes": "x", "version": 1}).status_code == 403
    r = client.put(f"/api/transactions/{t['id']}", json={"notes": "x", "version": 1}, headers={"X-PIN": "1234"})
    assert r.status_code == 200 and r.json()["notes"] == "x"
    # نافذة PIN: العملية التالية خلال 5 دقائق لا تحتاج إدخاله
    assert client.post(f"/api/transactions/{t['id']}/void", json={"reason": "تجربة"}).status_code == 200


def test_offline_sync_idempotent(client):
    ops = [{"client_uuid": "dev1-0001", "type": "transaction.create", "payload": dict(KITCHEN_TOOL["input"])},
           {"client_uuid": "dev1-0002", "type": "transaction.create",
            "payload": {"department": "bathroom", "kind": "revenue", "total": 300, "shift_date": D, "shift_type": "day"}}]
    r1 = client.post("/api/sync", json={"ops": ops}).json()
    assert [x["status"] for x in r1["results"]] == ["applied", "applied"]
    r2 = client.post("/api/sync", json={"ops": ops}).json()  # إعادة إرسال بعد انقطاع
    assert [x["status"] for x in r2["results"]] == ["duplicate_ignored", "duplicate_ignored"]
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 2


def test_backup_and_restore(client):
    client.post("/api/transactions", json=KITCHEN_TOOL["input"])
    assert client.post("/api/backups").status_code == 403
    b = client.post("/api/backups", headers={"X-PIN": "1234"}).json()
    raw = open(db.DATA_DIR / "backups" / b["filename"], "rb").read()
    assert b"SQLite" not in raw  # مشفرة
    client.post("/api/transactions", json={"department": "bathroom", "kind": "revenue", "total": 300, "shift_date": D, "shift_type": "day"})
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 2
    r = client.post(f"/api/backups/{b['filename']}/restore")
    assert r.status_code == 200, r.text
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 1
    # استرجاع من ملف مرفوع
    dl = client.get(f"/api/backups/{r.json()['safety_backup']}/download")
    up = client.post("/api/backups/upload-restore", files={"file": ("b.wbak", io.BytesIO(dl.content))})
    assert up.status_code == 200
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 2
    bad = client.post("/api/backups/upload-restore", files={"file": ("b.wbak", io.BytesIO(b"garbage"))})
    assert bad.status_code == 400


def test_reports_endpoints_and_exports(client):
    client.post("/api/transactions", json=KITCHEN_TOOL["input"])
    client.post("/api/workers", json={"name": "أحمد", "salary_type": "daily", "salary_amount": 250})
    client.post("/api/inventory/items", json={"name": "مياه", "unit": "كرتونة", "purchase_price": 60, "min_quantity": 5})
    for kind in ("daily", "week", "month", "year", "shift", "items", "workers", "inventory", "suppliers", "expenses", "revenue", "department"):
        r = client.get(f"/api/reports/{kind}", params={"date": D, "shift_type": "night", "department": "kitchen"})
        assert r.status_code == 200, (kind, r.text)
        x = client.get(f"/api/reports/{kind}/excel", params={"date": D, "shift_type": "night", "department": "kitchen"})
        assert x.status_code == 200 and x.content[:2] == b"PK", (kind, x.text[:200])
    c = client.get("/api/reports/compare", params={"a_from": "2026-10-01", "a_to": "2026-10-31", "b_from": "2026-11-01", "b_to": "2026-11-30"})
    assert c.status_code == 200
    t = client.get("/api/reports/daily/text", params={"date": D}).json()["text"]
    assert "3,500" in t
    assert "-" not in t.replace("2026-11-26", "")  # لا إشارات سالبة
    d = client.get("/api/dashboard").json()
    assert any(a["type"] == "low_stock" for a in d["alerts"])
    assert client.get("/api/search", params={"q": "لحمة"}).json()["results"]
    assert client.get("/").status_code == 200


def test_concurrent_sync_same_uuid_never_duplicates(client):
    import threading
    from app.services import ledger
    payload = {"department": "bathroom", "kind": "revenue", "total": 300, "shift_date": D, "shift_type": "day"}
    out = []
    def go():
        out.append(ledger.create_transaction(dict(payload), source="sync", client_uuid="same-uuid"))
    ts = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert len(out) == 8 and len({t["id"] for t in out}) == 1
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 1
