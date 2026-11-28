from __future__ import annotations

import datetime as dt
import json
import re
from zoneinfo import ZoneInfo

try:
    TZ = ZoneInfo("Africa/Cairo")
except Exception:  # أجهزة بدون قاعدة المناطق الزمنية (مثل Termux بدون tzdata)
    TZ = dt.timezone(dt.timedelta(hours=2), "Africa/Cairo")

SHIFT_NAMES = {"day": "شفت النهار", "night": "شفت الليل"}
KIND_NAMES = {
    "revenue": "إيراد",
    "expense": "مصروف نقدي",
    "purchase": "شراء مخزون",
    "supply": "توريد من مورد",
    "advance": "سلفة",
    "salary": "صرف راتب",
    "cash_drop": "توريد نقدية للخزنة",
}
CASH_OUT_KINDS = ("expense", "purchase", "supply", "advance", "salary")
WORKER_ENTRY_NAMES = {
    "attendance": "حضور",
    "absence": "غياب",
    "leave": "إجازة مدفوعة",
    "unpaid_leave": "إجازة بدون أجر",
    "advance": "سلفة",
    "deduction": "خصم",
    "bonus": "مكافأة",
    "payment": "صرف مستحقات",
}
WEEKDAYS_AR = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]


class AppError(Exception):
    """خطأ موجه للمستخدم برسالة عربية واضحة."""

    def __init__(self, message: str, status: int = 400, code: str = "invalid", extra: dict | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.extra = extra or {}


def now() -> dt.datetime:
    return dt.datetime.now(TZ)


def today() -> str:
    return now().date().isoformat()


def now_iso() -> str:
    return now().strftime("%Y-%m-%d %H:%M:%S")


_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫,", "01234567890123456789..")


def to_cents(value) -> int:
    """يحوّل مبلغاً بالجنيه (رقم أو نص بأرقام عربية/إنجليزية) إلى قروش."""
    if value is None or value == "":
        raise AppError("المبلغ مطلوب")
    if isinstance(value, bool):
        raise AppError("مبلغ غير صالح")
    if isinstance(value, (int, float)):
        num = float(value)
    else:
        s = str(value).translate(_AR_DIGITS).replace(" ", "")
        s = s.replace("جنيه", "").replace("ج", "")
        if s.count(".") > 1:
            s = s.replace(".", "", s.count(".") - 1)
        try:
            num = float(s)
        except ValueError:
            raise AppError(f"مبلغ غير صالح: {value}")
    if num < 0:
        raise AppError("لا يُسمح بمبالغ سالبة")
    if num > 1e10:
        raise AppError("المبلغ كبير بشكل غير منطقي")
    return int(round(num * 100))


def to_qty(value) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        value = value.translate(_AR_DIGITS)
    try:
        q = round(float(value), 3)
    except (TypeError, ValueError):
        raise AppError(f"كمية غير صالحة: {value}")
    if q < 0:
        raise AppError("لا يُسمح بكميات سالبة")
    return q


def money(cents: int | None) -> str:
    """عرض المبلغ بدون إشارة موجب أو سالب."""
    cents = abs(int(cents or 0))
    pounds, rem = divmod(cents, 100)
    s = f"{pounds:,}"
    if rem:
        s += f".{rem:02d}"
    return f"{s} ج"


def balance_label(cents: int, positive: str = "فائض", negative: str = "عجز", zero: str = "متوازن") -> dict:
    """يعرض الرصيد بكلمة واضحة بدلاً من الإشارات."""
    if cents > 0:
        return {"amount": cents, "label": positive, "text": f"{money(cents)} {positive}"}
    if cents < 0:
        return {"amount": -cents, "label": negative, "text": f"{money(cents)} {negative}"}
    return {"amount": 0, "label": zero, "text": zero}


def parse_date(value: str | None, default_today: bool = True) -> str:
    if not value:
        if default_today:
            return today()
        raise AppError("التاريخ مطلوب")
    s = str(value).strip().translate(_AR_DIGITS)
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return dt.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    raise AppError(f"تاريخ غير صالح: {value} (استخدم YYYY-MM-DD)")


def parse_time(value: str | None) -> str | None:
    if not value:
        return None
    s = str(value).strip().translate(_AR_DIGITS)
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", s)
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise AppError(f"وقت غير صالح: {value} (استخدم HH:MM)")
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def weekday_ar(date_str: str) -> str:
    return WEEKDAYS_AR[dt.date.fromisoformat(date_str).weekday()]


def jdump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)


def normalize_ar(text: str) -> str:
    """تطبيع النص العربي للبحث والمطابقة (الهمزات، التاء المربوطة، الألف المقصورة، التشكيل)."""
    if not text:
        return ""
    t = re.sub(r"[ً-ْـ]", "", str(text))
    t = re.sub("[إأآا]", "ا", t)
    t = t.replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي")
    return re.sub(r"\s+", " ", t).strip().lower()


def period_range(period: str, ref: str | None = None) -> tuple[str, str]:
    """يعيد (من، إلى) شاملة لفترة: day / week / month / year."""
    d = dt.date.fromisoformat(parse_date(ref))
    if period == "day":
        return d.isoformat(), d.isoformat()
    if period == "week":
        # الأسبوع يبدأ يوم السبت (عرف المطاعم في مصر)
        start = d - dt.timedelta(days=(d.weekday() - 5) % 7)
        return start.isoformat(), (start + dt.timedelta(days=6)).isoformat()
    if period == "month":
        start = d.replace(day=1)
        nxt = (start.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        return start.isoformat(), (nxt - dt.timedelta(days=1)).isoformat()
    if period == "year":
        return d.replace(month=1, day=1).isoformat(), d.replace(month=12, day=31).isoformat()
    raise AppError("فترة غير معروفة")
