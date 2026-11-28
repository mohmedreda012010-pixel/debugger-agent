"""تسجيل الدخول للمالك الوحيد، رمز PIN للعمليات الحساسة، وتشفير البيانات الحساسة."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import os
import secrets

from cryptography.fernet import Fernet, InvalidToken

from . import db
from .util import AppError, now

SESSION_DAYS = 30
PIN_WINDOW_MIN = 5          # بعد إدخال PIN صحيح تبقى العمليات الحساسة متاحة 5 دقائق
MAX_FAILED = 5
LOCK_MINUTES = 15


# ---------- كلمات المرور ----------
def hash_secret(secret: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(secret.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode()


def verify_secret(secret: str, stored: str) -> bool:
    try:
        _, salt_b64, h_b64 = stored.split("$")
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(h_b64)
    except ValueError:
        return False
    h = hashlib.scrypt(secret.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return hmac.compare_digest(h, expected)


def _fmt(t: dt.datetime) -> str:
    return t.strftime("%Y-%m-%d %H:%M:%S")


def owner_exists() -> bool:
    return db.scalar("SELECT COUNT(*) FROM owner") > 0


def setup_owner(username: str, password: str, pin: str) -> None:
    username = (username or "").strip()
    if not username:
        raise AppError("اسم المستخدم مطلوب")
    if len(password or "") < 8:
        raise AppError("كلمة المرور يجب أن تكون 8 أحرف على الأقل")
    if not (pin or "").isdigit() or not 4 <= len(pin) <= 8:
        raise AppError("رمز PIN يجب أن يكون من 4 إلى 8 أرقام")
    with db.tx() as c:
        if c.execute("SELECT COUNT(*) FROM owner").fetchone()[0]:
            raise AppError("تم إنشاء حساب المالك مسبقاً. لا يمكن إنشاء حساب آخر.", 409, "exists")
        c.execute(
            "INSERT INTO owner(id,username,password_hash,pin_hash) VALUES(1,?,?,?)",
            (username, hash_secret(password), hash_secret(pin)),
        )


def _check_lock(o: dict) -> None:
    if o["locked_until"] and o["locked_until"] > _fmt(now()):
        raise AppError("تم إيقاف الدخول مؤقتاً بسبب محاولات خاطئة متكررة. حاول بعد 15 دقيقة.", 429, "locked")


def _register_failure() -> None:
    with db.tx() as c:
        c.execute("UPDATE owner SET failed_attempts = failed_attempts + 1 WHERE id=1")
        n = c.execute("SELECT failed_attempts FROM owner WHERE id=1").fetchone()[0]
        if n >= MAX_FAILED:
            c.execute(
                "UPDATE owner SET locked_until=?, failed_attempts=0 WHERE id=1",
                (_fmt(now() + dt.timedelta(minutes=LOCK_MINUTES)),),
            )


def login(username: str, password: str) -> str:
    o = db.row("SELECT * FROM owner WHERE id=1")
    if not o:
        raise AppError("لم يتم إنشاء حساب المالك بعد", 409, "no_owner")
    _check_lock(o)
    if username.strip() != o["username"] or not verify_secret(password, o["password_hash"]):
        _register_failure()
        raise AppError("اسم المستخدم أو كلمة المرور غير صحيحة", 401, "bad_credentials")
    token = secrets.token_urlsafe(32)
    with db.tx() as c:
        c.execute("UPDATE owner SET failed_attempts=0, locked_until=NULL WHERE id=1")
        c.execute("DELETE FROM auth_sessions WHERE expires_at < ?", (_fmt(now()),))
        c.execute(
            "INSERT INTO auth_sessions(token_hash, expires_at) VALUES(?,?)",
            (_token_hash(token), _fmt(now() + dt.timedelta(days=SESSION_DAYS))),
        )
    return token


def logout(token: str) -> None:
    with db.tx() as c:
        c.execute("DELETE FROM auth_sessions WHERE token_hash=?", (_token_hash(token),))


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def check_session(token: str | None) -> dict:
    if not token:
        raise AppError("يجب تسجيل الدخول", 401, "auth")
    s = db.row("SELECT * FROM auth_sessions WHERE token_hash=?", (_token_hash(token),))
    if not s or s["expires_at"] < _fmt(now()):
        raise AppError("انتهت الجلسة، سجّل الدخول مرة أخرى", 401, "auth")
    return s


def verify_pin(token: str, pin: str) -> None:
    o = db.row("SELECT * FROM owner WHERE id=1")
    _check_lock(o)
    if not verify_secret(str(pin or ""), o["pin_hash"]):
        _register_failure()
        raise AppError("رمز PIN غير صحيح", 403, "bad_pin")
    with db.tx() as c:
        c.execute("UPDATE owner SET failed_attempts=0 WHERE id=1")
        c.execute(
            "UPDATE auth_sessions SET pin_verified_until=? WHERE token_hash=?",
            (_fmt(now() + dt.timedelta(minutes=PIN_WINDOW_MIN)), _token_hash(token)),
        )


def require_pin(token: str, pin: str | None) -> None:
    """العمليات الحساسة (تعديل، إلغاء، استرجاع، نسخ احتياطي) تتطلب PIN."""
    if pin:
        verify_pin(token, pin)
        return
    s = check_session(token)
    if not s["pin_verified_until"] or s["pin_verified_until"] < _fmt(now()):
        raise AppError("هذه العملية تحتاج رمز PIN", 403, "pin_required")


def change_credentials(old_password: str, new_password: str | None, new_pin: str | None) -> None:
    o = db.row("SELECT * FROM owner WHERE id=1")
    if not verify_secret(old_password, o["password_hash"]):
        raise AppError("كلمة المرور الحالية غير صحيحة", 403, "bad_credentials")
    with db.tx() as c:
        if new_password:
            if len(new_password) < 8:
                raise AppError("كلمة المرور يجب أن تكون 8 أحرف على الأقل")
            c.execute("UPDATE owner SET password_hash=? WHERE id=1", (hash_secret(new_password),))
        if new_pin:
            if not new_pin.isdigit() or not 4 <= len(new_pin) <= 8:
                raise AppError("رمز PIN يجب أن يكون من 4 إلى 8 أرقام")
            c.execute("UPDATE owner SET pin_hash=? WHERE id=1", (hash_secret(new_pin),))


# ---------- التشفير ----------
_fernet: Fernet | None = None


def _load_key() -> bytes:
    key = os.environ.get("WAHA_ENCRYPTION_KEY")
    if key:
        return key.encode()
    key_path = db.DATA_DIR / "secret.key"
    if key_path.exists():
        return key_path.read_bytes().strip()
    key_path.parent.mkdir(parents=True, exist_ok=True)
    k = Fernet.generate_key()
    key_path.write_bytes(k)
    os.chmod(key_path, 0o600)
    return k


def fernet() -> Fernet:
    global _fernet
    if _fernet is None:
        _fernet = Fernet(_load_key())
    return _fernet


def reset_crypto() -> None:
    global _fernet
    _fernet = None


def encrypt(text: str | None) -> str | None:
    if not text:
        return None
    return fernet().encrypt(text.encode()).decode()


def decrypt(token: str | None) -> str | None:
    if not token:
        return None
    try:
        return fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        return None


def encrypt_bytes(data: bytes) -> bytes:
    return fernet().encrypt(data)


def decrypt_bytes(data: bytes) -> bytes:
    try:
        return fernet().decrypt(data)
    except InvalidToken:
        raise AppError("ملف النسخة الاحتياطية تالف أو مشفر بمفتاح مختلف")
