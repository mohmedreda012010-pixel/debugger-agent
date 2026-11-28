"""قاعدة البيانات: SQLite بوضع WAL، مع المخطط الكامل والبيانات الأساسية (الأقسام والمخازن فقط).

كل المبالغ تُخزن بالقرش (عدد صحيح) لمنع أخطاء الكسور العشرية.
"""
from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

DATA_DIR = Path(os.environ.get("WAHA_DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
DB_PATH = Path(os.environ.get("WAHA_DB_PATH", DATA_DIR / "waha.db"))

_local = threading.local()
_write_lock = threading.RLock()

SCHEMA = r"""
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- مالك واحد فقط (id = 1 دائماً)
CREATE TABLE IF NOT EXISTS owner (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    username TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    pin_hash TEXT NOT NULL,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS auth_sessions (
    token_hash TEXT PRIMARY KEY,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    expires_at TEXT NOT NULL,
    pin_verified_until TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS departments (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    requires_items INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS shifts (
    id INTEGER PRIMARY KEY,
    shift_date TEXT NOT NULL,              -- YYYY-MM-DD
    shift_type TEXT NOT NULL CHECK (shift_type IN ('day','night')),
    start_time TEXT,                       -- HH:MM
    end_time TEXT,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','closed')),
    opening_cash INTEGER NOT NULL DEFAULT 0,
    counted_cash INTEGER,                  -- النقدية الفعلية عند الإغلاق
    notes TEXT,
    closed_at TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (shift_date, shift_type)
);

CREATE TABLE IF NOT EXISTS suppliers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    phone_enc TEXT,
    notes TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- العمليات المالية
-- kind:
--   revenue            إيراد (نقدية داخلة)
--   expense            مصروف نقدي (نقدية خارجة، لا يدخل المخزن)
--   purchase           شراء مخزون (نقدية خارجة + إضافة للمخزن بعد تأكيد الاستلام)
--   supply             توريد من مورد (قد يكون آجل: paid_amount أقل من الإجمالي)
--   advance            سلفة عامل (نقدية خارجة)
--   salary             صرف راتب (نقدية خارجة)
--   cash_drop          توريد نقدية للمالك / الخزنة (لا يعتبر مصروفاً، ينقل النقدية فقط)
CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY,
    client_uuid TEXT UNIQUE,               -- مفتاح منع التكرار
    shift_id INTEGER NOT NULL REFERENCES shifts(id),
    department_id INTEGER NOT NULL REFERENCES departments(id),
    kind TEXT NOT NULL CHECK (kind IN ('revenue','expense','purchase','supply','advance','salary','cash_drop')),
    total INTEGER NOT NULL CHECK (total >= 0),       -- المبلغ الإجمالي المعلن
    items_total INTEGER NOT NULL DEFAULT 0,          -- مجموع الأصناف
    paid_amount INTEGER NOT NULL,                    -- المدفوع نقداً فعلياً
    difference_note TEXT,                            -- توضيح الفرق بين الإجمالي ومجموع الأصناف
    description TEXT,
    supplier_id INTEGER REFERENCES suppliers(id),
    worker_id INTEGER REFERENCES workers(id),
    txn_date TEXT NOT NULL,
    notes TEXT,
    source TEXT NOT NULL DEFAULT 'ui' CHECK (source IN ('ui','ai','sync','system')),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','void')),
    void_reason TEXT,
    fingerprint TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_txn_date ON transactions(txn_date);
CREATE INDEX IF NOT EXISTS ix_txn_shift ON transactions(shift_id);
CREATE INDEX IF NOT EXISTS ix_txn_dept ON transactions(department_id);
CREATE INDEX IF NOT EXISTS ix_txn_fp ON transactions(fingerprint, created_at);

CREATE TABLE IF NOT EXISTS transaction_items (
    id INTEGER PRIMARY KEY,
    transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    quantity REAL,
    unit TEXT,
    unit_price INTEGER,
    total INTEGER NOT NULL CHECK (total >= 0),
    description TEXT,
    supplier_name TEXT,
    notes TEXT,
    inventory_item_id INTEGER REFERENCES inventory_items(id),
    sort_order INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_items_txn ON transaction_items(transaction_id);
CREATE INDEX IF NOT EXISTS ix_items_name ON transaction_items(name);

-- المخازن (أماكن التخزين)
CREATE TABLE IF NOT EXISTS locations (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS inventory_items (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    unit TEXT NOT NULL,
    purchase_price INTEGER NOT NULL DEFAULT 0,
    sale_price INTEGER NOT NULL DEFAULT 0,
    supplier_id INTEGER REFERENCES suppliers(id),
    min_quantity REAL NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- الرصيد الحالي لكل صنف في كل مخزن (يُحدّث مع كل حركة داخل نفس المعاملة)
CREATE TABLE IF NOT EXISTS stock (
    item_id INTEGER NOT NULL REFERENCES inventory_items(id),
    location_id INTEGER NOT NULL REFERENCES locations(id),
    quantity REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (item_id, location_id)
);

-- حركات المخزن. لا تؤثر على النقدية إطلاقاً؛ النقدية تُحسب فقط من جدول transactions.
-- type: in (إضافة/استلام) | issue (صرف لقسم = استهلاك داخلي) | transfer (تحويل بين مخازن)
--       | adjust (تسوية جرد) | sale (بيع من المخزن)
CREATE TABLE IF NOT EXISTS stock_movements (
    id INTEGER PRIMARY KEY,
    client_uuid TEXT UNIQUE,
    item_id INTEGER NOT NULL REFERENCES inventory_items(id),
    type TEXT NOT NULL CHECK (type IN ('in','issue','transfer','adjust','sale')),
    quantity REAL NOT NULL,                       -- موجبة دائماً، الاتجاه تحدده from/to
    from_location_id INTEGER REFERENCES locations(id),
    to_location_id INTEGER REFERENCES locations(id),
    to_department_id INTEGER REFERENCES departments(id),
    unit_cost INTEGER NOT NULL DEFAULT 0,
    transaction_id INTEGER REFERENCES transactions(id),
    shift_id INTEGER REFERENCES shifts(id),
    count_id INTEGER REFERENCES stock_counts(id),
    move_date TEXT NOT NULL,
    note TEXT,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','void')),
    source TEXT NOT NULL DEFAULT 'ui',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_mov_item ON stock_movements(item_id, move_date);

CREATE TABLE IF NOT EXISTS stock_counts (
    id INTEGER PRIMARY KEY,
    location_id INTEGER NOT NULL REFERENCES locations(id),
    count_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'applied',
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS stock_count_lines (
    id INTEGER PRIMARY KEY,
    count_id INTEGER NOT NULL REFERENCES stock_counts(id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL REFERENCES inventory_items(id),
    system_quantity REAL NOT NULL,
    actual_quantity REAL NOT NULL,
    difference REAL NOT NULL,
    value_difference INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS workers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    phone_enc TEXT,                                -- مشفر
    salary_type TEXT NOT NULL CHECK (salary_type IN ('daily','monthly')),
    salary_amount INTEGER NOT NULL CHECK (salary_amount >= 0),
    start_date TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    notes TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- قيود العمال. السلف والمدفوعات ترتبط بعملية مالية (transaction_id) حتى تُحسب في النقدية مرة واحدة فقط.
-- type: attendance | absence | leave (إجازة مدفوعة) | unpaid_leave | advance | deduction | bonus | payment
CREATE TABLE IF NOT EXISTS worker_entries (
    id INTEGER PRIMARY KEY,
    client_uuid TEXT UNIQUE,
    worker_id INTEGER NOT NULL REFERENCES workers(id),
    type TEXT NOT NULL CHECK (type IN ('attendance','absence','leave','unpaid_leave','advance','deduction','bonus','payment')),
    entry_date TEXT NOT NULL,
    days REAL NOT NULL DEFAULT 0,
    amount INTEGER NOT NULL DEFAULT 0 CHECK (amount >= 0),
    transaction_id INTEGER REFERENCES transactions(id),
    note TEXT,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','void')),
    source TEXT NOT NULL DEFAULT 'ui',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_we_worker ON worker_entries(worker_id, entry_date);
CREATE UNIQUE INDEX IF NOT EXISTS ux_we_day ON worker_entries(worker_id, entry_date, type)
    WHERE status = 'active' AND type IN ('attendance','absence','leave','unpaid_leave');

-- سجل المراجعة: كل إنشاء وتعديل وإلغاء واسترجاع
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY,
    entity TEXT NOT NULL,
    entity_id INTEGER NOT NULL,
    action TEXT NOT NULL,                 -- create | update | void | restore | close | reopen ...
    before_json TEXT,
    after_json TEXT,
    source TEXT NOT NULL DEFAULT 'ui',
    summary TEXT,
    reverted_by INTEGER REFERENCES audit_log(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_audit_entity ON audit_log(entity, entity_id);

-- اقتراحات المساعد الذكي: لا يُنفذ أي تعديل على البيانات إلا بعد موافقة المالك
CREATE TABLE IF NOT EXISTS ai_proposals (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES ai_conversations(id),
    action TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    requires_pin INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','confirmed','cancelled','failed')),
    result_json TEXT,
    reported INTEGER NOT NULL DEFAULT 0,       -- هل أُبلغ Claude بقرار المالك
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    decided_at TEXT
);

CREATE TABLE IF NOT EXISTS ai_conversations (
    id INTEGER PRIMARY KEY,
    title TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- السجل الكامل للمحادثة كما أُرسل لـ Claude (كتل المحتوى كاملة، إلحاق فقط)
CREATE TABLE IF NOT EXISTS ai_messages (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES ai_conversations(id),
    role TEXT NOT NULL,
    content_json TEXT NOT NULL,
    display_text TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_aimsg_conv ON ai_messages(conversation_id, id);

CREATE TABLE IF NOT EXISTS backups (
    id INTEGER PRIMARY KEY,
    filename TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT 'auto',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

DEPARTMENTS = [
    # code, name, requires_items, sort
    ("kitchen", "المطبخ", 1, 1),
    ("market", "الماركت", 1, 2),
    ("cigarettes", "السجاير", 1, 3),
    ("buffet", "البوفيه", 1, 4),
    ("main_store", "المخزن الكبير", 1, 5),
    ("bathroom", "الحمام", 0, 6),
    ("supplies", "التوريدات", 1, 7),
    ("expenses", "المصروفات", 1, 8),
    ("workers", "العمال", 0, 9),
]

LOCATIONS = [
    ("main_store", "المخزن الكبير"),
    ("kitchen", "مخزن المطبخ"),
    ("buffet", "مخزن البوفيه"),
    ("market", "مخزن الماركت"),
    ("cigarettes", "مخزن السجاير"),
]

DEFAULT_SETTINGS = {
    "theme_primary": "#0b1a33",
    "theme_accent": "#d4a843",
    "day_shift_start": "08:00",
    "day_shift_end": "20:00",
    "night_shift_start": "20:00",
    "night_shift_end": "08:00",
    "backup_keep_days": "30",
    "restaurant_name": "واحة العرب للمأكولات البدوية",
}


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")   # لا ضياع للبيانات عند انقطاع الكهرباء
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def get_conn() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    path = getattr(_local, "path", None)
    if conn is None or path != DB_PATH:
        conn = _connect(DB_PATH)
        _local.conn = conn
        _local.path = DB_PATH
    return conn


def reset_connection() -> None:
    conn = getattr(_local, "conn", None)
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
    _local.conn = None


class _DryRun(Exception):
    pass


@contextmanager
def tx(dry_run: bool = False):
    """معاملة كتابة ذرية: إما تُحفظ كل التغييرات أو لا شيء.

    تدعم التداخل عبر SAVEPOINT. مع dry_run=True تُنفذ العملية كاملة للتحقق ثم يُتراجع عنها
    (تُستخدم لمعاينة اقتراحات المساعد الذكي قبل موافقة المالك).
    """
    conn = get_conn()
    with _write_lock:
        depth = getattr(_local, "depth", 0)
        name = f"sp{depth}"
        if depth == 0:
            conn.execute("BEGIN IMMEDIATE")
        else:
            conn.execute(f"SAVEPOINT {name}")
        _local.depth = depth + 1
        try:
            yield conn
            if dry_run:
                raise _DryRun()
        except BaseException as e:
            _local.depth = depth
            if depth == 0:
                conn.execute("ROLLBACK")
            else:
                conn.execute(f"ROLLBACK TO {name}")
                conn.execute(f"RELEASE {name}")
            if isinstance(e, _DryRun):
                return
            raise
        else:
            _local.depth = depth
            if depth == 0:
                conn.execute("COMMIT")
            else:
                conn.execute(f"RELEASE {name}")


def init_db() -> None:
    conn = get_conn()
    conn.executescript(SCHEMA)
    with tx() as c:
        for code, name, req, sort in DEPARTMENTS:
            c.execute(
                "INSERT INTO departments(code,name,requires_items,sort_order) VALUES(?,?,?,?) "
                "ON CONFLICT(code) DO UPDATE SET name=excluded.name, requires_items=excluded.requires_items, sort_order=excluded.sort_order",
                (code, name, req, sort),
            )
        for code, name in LOCATIONS:
            c.execute("INSERT OR IGNORE INTO locations(code,name) VALUES(?,?)", (code, name))
        for k, v in DEFAULT_SETTINGS.items():
            c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (k, v))
        c.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('schema_version','1')")


def rows(sql: str, params=()) -> list[dict]:
    return [dict(r) for r in get_conn().execute(sql, params).fetchall()]


def row(sql: str, params=()) -> dict | None:
    r = get_conn().execute(sql, params).fetchone()
    return dict(r) if r else None


def scalar(sql: str, params=()):
    r = get_conn().execute(sql, params).fetchone()
    return r[0] if r else None
