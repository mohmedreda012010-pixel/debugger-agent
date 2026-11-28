import importlib
import pytest


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("WAHA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("WAHA_BACKUP_DIR", str(tmp_path / "backups"))
    from app import db, security
    db.reset_connection()
    db.DATA_DIR = tmp_path
    db.DB_PATH = tmp_path / "test.db"
    security.reset_crypto()
    db.init_db()
    yield
    db.reset_connection()
