"""
scripts/generate_api_key.py — mint an X-API-Key for an existing app.

Storage must match what middleware/auth.py's verify_api_key accepts on
main (raw key lookup) and mirror routers/apps.py's register format.
"""
import os
import sys

os.environ.setdefault("DODO_API_KEY", "test-key")
os.environ.setdefault("API_KEY_ENCRYPTION_KEY", "test-encryption-key-32-chars-min")
os.environ.setdefault("WEBHOOK_SIGNING_SECRET", "test-webhook-secret")
os.environ.setdefault("MYSQL_HOST", "127.0.0.1")
os.environ.setdefault("MYSQL_USER", "test")
os.environ.setdefault("MYSQL_PASSWORD", "test")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

import pytest  # noqa: E402
from sqlalchemy import create_engine, event, func  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from services.database import Base, AppRegistry, APIKey  # noqa: E402
from scripts.generate_api_key import generate_api_key  # noqa: E402


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()

    @event.listens_for(session, "before_flush")
    def _assign_ids(flush_session, *args):
        # SQLite does not autoincrement BIGINT primary keys
        pending = [obj for obj in flush_session.new
                   if getattr(obj, "id", "sentinel") is None]
        if not pending:
            return
        with flush_session.no_autoflush:
            next_id = (flush_session.query(func.max(type(pending[0]).id)).scalar() or 0) + 1
        for obj in pending:
            obj.id = next_id
            next_id += 1

    session.add(AppRegistry(
        id=1,  # SQLite does not autoincrement BIGINT primary keys
        app_name="anikets-suppper-app",
        app_display_name="Anikets Supper App",
        app_secret_key="deadbeef",
    ))
    session.commit()
    yield session
    session.close()


def test_mints_key_matching_register_format(db):
    key_obj, raw_key = generate_api_key(db, "anikets-suppper-app")

    assert raw_key.startswith("pk_live_anikets-suppper-app_")
    assert key_obj.api_key == raw_key  # verify_api_key on main looks up raw
    assert key_obj.api_key_prefix == "pk_live_anikets-"
    assert key_obj.app_name == "anikets-suppper-app"
    assert bool(key_obj.is_active) is True
    assert key_obj.key_type == "LIVE"

    stored = db.query(APIKey).filter(APIKey.app_name == "anikets-suppper-app").one()
    assert stored.api_key == raw_key


def test_keys_are_unique_per_call(db):
    _, first = generate_api_key(db, "anikets-suppper-app")
    _, second = generate_api_key(db, "anikets-suppper-app")
    assert first != second
    assert db.query(APIKey).count() == 2


def test_unknown_app_is_rejected(db):
    with pytest.raises(ValueError):
        generate_api_key(db, "no-such-app")
    assert db.query(APIKey).count() == 0
