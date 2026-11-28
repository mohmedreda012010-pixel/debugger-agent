"""خادم اختبار: التطبيق الحقيقي بقاعدة بيانات مؤقتة، مع عميل Claude وهمي مُبرمج مسبقاً (للاختبار الآلي فقط)."""
import os
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ["WAHA_DATA_DIR"] = tmp
os.environ["WAHA_DB_PATH"] = os.path.join(tmp, "e2e.db")
os.environ["WAHA_DISABLE_BACKUP_SCHEDULER"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

import uvicorn  # noqa: E402
from anthropic.types.beta import BetaMessage  # noqa: E402

from app.ai import agent  # noqa: E402
from app.main import app  # noqa: E402
from app.util import today  # noqa: E402


def msg(content, stop="end_turn"):
    return BetaMessage.model_validate({"id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5-5", "content": content,
                                       "stop_reason": stop, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}})


class Fake:
    def __init__(self):
        self.beta = self
        self.messages = self
        self.n = 0

    def create(self, **kw):
        last = kw["messages"][-1]["content"]
        if isinstance(last, list) and last and last[0].get("type") == "tool_result":
            return msg([{"type": "text", "text": "راجع البيانات واضغط **موافق** للتسجيل."}])
        self.n += 1
        return msg([{"type": "tool_use", "id": f"t{self.n}", "name": "propose_transaction", "input": {
            "department": "kitchen", "kind": "expense", "shift_date": today(), "shift_type": "night", "total": 2750,
            "items": [{"name": "لحمة", "total": 1500}, {"name": "فراخ", "total": 800}, {"name": "أرز", "total": 450}]}}], "tool_use")


agent.client_factory = lambda: Fake()
uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8765, log_level="warning")
