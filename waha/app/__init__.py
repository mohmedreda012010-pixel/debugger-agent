"""دفتر واحة العرب الذكي."""
import os
from pathlib import Path


def _load_env_file() -> None:
    """تحميل ملف .env قبل أي شيء آخر (قبل قراءة مسار قاعدة البيانات). متغيرات البيئة الفعلية لها الأولوية."""
    env = Path(__file__).resolve().parent.parent / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env_file()
