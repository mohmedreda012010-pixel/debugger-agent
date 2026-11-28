"""النسخ الاحتياطي اليومي المشفر والاسترجاع.

* النسخ تتم بواجهة SQLite backup (آمنة أثناء عمل التطبيق).
* كل نسخة مشفرة بمفتاح التشفير (WAHA_ENCRYPTION_KEY) ومحفوظة في مجلد النسخ.
* يمكن توجيه مجلد النسخ (WAHA_BACKUP_DIR) لمجلد متزامن سحابياً (Google Drive / Dropbox / S3 mount).
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import time
from pathlib import Path

from .. import db, security
from ..util import AppError, now
from . import audit


def backup_dir() -> Path:
    p = Path(os.environ.get("WAHA_BACKUP_DIR", db.DATA_DIR / "backups"))
    p.mkdir(parents=True, exist_ok=True)
    return p


def _raw_copy() -> bytes:
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        dst = sqlite3.connect(tmp)
        with db._write_lock:
            db.get_conn().backup(dst)
        dst.close()
        return Path(tmp).read_bytes()
    finally:
        os.unlink(tmp)


def create_backup(kind: str = "manual") -> dict:
    data = security.encrypt_bytes(_raw_copy())
    name = f"waha-{now().strftime('%Y%m%d-%H%M%S')}-{kind}.wbak"
    path = backup_dir() / name
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)  # كتابة ذرية
    with db.tx() as c:
        cur = c.execute("INSERT INTO backups(filename,size_bytes,kind) VALUES(?,?,?)", (name, len(data), kind))
        audit.log(c, "backup", cur.lastrowid, "create", after={"filename": name}, source="system", summary=f"نسخة احتياطية {name}")
    return {"filename": name, "size_bytes": len(data)}


def list_backups() -> list[dict]:
    out = []
    for p in sorted(backup_dir().glob("*.wbak"), reverse=True):
        st = p.stat()
        out.append({"filename": p.name, "size_bytes": st.st_size,
                    "created_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime))})
    return out


def backup_path(filename: str) -> Path:
    if "/" in filename or "\\" in filename or not filename.endswith(".wbak"):
        raise AppError("اسم ملف غير صالح")
    p = backup_dir() / filename
    if not p.exists():
        raise AppError("النسخة غير موجودة", 404)
    return p


def restore_bytes(encrypted: bytes) -> dict:
    raw = security.decrypt_bytes(encrypted)
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        Path(tmp).write_bytes(raw)
        src = sqlite3.connect(tmp)
        try:
            ok = src.execute("PRAGMA integrity_check").fetchone()[0]
            if ok != "ok":
                raise AppError("ملف النسخة الاحتياطية تالف")
            if not src.execute("SELECT name FROM sqlite_master WHERE name='transactions'").fetchone():
                raise AppError("الملف ليس نسخة احتياطية لدفتر واحة العرب")
        except sqlite3.DatabaseError:
            raise AppError("ملف النسخة الاحتياطية تالف")
        # نسخة أمان من الحالة الحالية قبل الاسترجاع
        safety = create_backup("pre-restore")
        with db._write_lock:
            src.backup(db.get_conn())
        src.close()
    finally:
        os.unlink(tmp)
    with db.tx() as c:
        audit.log(c, "backup", 0, "restore", after={"safety_backup": safety["filename"]}, source="system",
                  summary=f"استرجاع البيانات من نسخة احتياطية (نسخة أمان: {safety['filename']})")
    return {"restored": True, "safety_backup": safety["filename"]}


def restore_file(filename: str) -> dict:
    return restore_bytes(backup_path(filename).read_bytes())


def prune(keep_days: int) -> int:
    cutoff = time.time() - keep_days * 86400
    n = 0
    for p in backup_dir().glob("*-auto.wbak"):
        if p.stat().st_mtime < cutoff:
            p.unlink()
            n += 1
    return n


def ensure_daily_backup() -> dict | None:
    stamp = now().strftime("%Y%m%d")
    if any(backup_dir().glob(f"waha-{stamp}-*-auto.wbak")):
        return None
    res = create_backup("auto")
    from .ledger import setting
    prune(int(setting("backup_keep_days", "30") or 30))
    return res


def start_scheduler(interval_seconds: int = 3600) -> threading.Thread:
    def loop():
        while True:
            try:
                ensure_daily_backup()
            except Exception as e:  # لا نوقف الخادم بسبب فشل النسخ
                print("backup error:", e)
            time.sleep(interval_seconds)

    t = threading.Thread(target=loop, daemon=True, name="daily-backup")
    t.start()
    return t
