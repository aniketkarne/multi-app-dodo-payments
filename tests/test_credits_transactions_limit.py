"""
GET /credits/{app_name}/{user_id}/transactions — the `limit` parameter
must be bounded. Negative/zero limits blow up MySQL (invalid LIMIT) or
silently mean "no limit" on SQLite, and huge limits are unbounded reads.
"""
import os
import sys
from datetime import datetime, timedelta

os.environ.setdefault("DODO_API_KEY", "test-key")
os.environ.setdefault("API_KEY_ENCRYPTION_KEY", "test-encryption-key-32-chars-min")
os.environ.setdefault("WEBHOOK_SIGNING_SECRET", "test-webhook-secret")
os.environ.setdefault("MYSQL_HOST", "127.0.0.1")
os.environ.setdefault("MYSQL_USER", "test")
os.environ.setdefault("MYSQL_PASSWORD", "test")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, StaticPool  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from services.database import Base, CreditTransaction, TransactionType, get_db  # noqa: E402
from middleware.auth import get_current_app_name  # noqa: E402
from routers import credits  # noqa: E402


@pytest.fixture()
def client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,  # one shared in-memory DB across TestClient threads
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()

    base = datetime(2026, 1, 1)
    for i in range(5):
        session.add(CreditTransaction(
            id=i + 1,  # SQLite does not autoincrement BIGINT primary keys
            transaction_id=f"txn-{i}",
            app_name="anikets-suppper-app",
            user_id="user-1",
            type=TransactionType.DEDUCTION,
            amount=1,
            balance_before=10 - i,
            balance_after=9 - i,
            created_at=base + timedelta(minutes=i),
        ))
    session.commit()

    app = FastAPI()
    app.include_router(credits.router)

    def override_db():
        yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_app_name] = lambda: "anikets-suppper-app"

    with TestClient(app) as tc:
        yield tc
    session.close()


def _get(client, query):
    return client.get("/credits/anikets-suppper-app/user-1/transactions" + query)


@pytest.mark.parametrize("query", ["?limit=-1", "?limit=0", "?limit=101", "?limit=1000000"])
def test_out_of_bounds_limit_is_rejected(client, query):
    assert _get(client, query).status_code == 422


def test_default_and_bounded_limits_work(client):
    default = _get(client, "")
    assert default.status_code == 200
    assert len(default.json()) == 5

    capped = _get(client, "?limit=2")
    assert capped.status_code == 200
    rows = capped.json()
    assert len(rows) == 2
    # newest first
    assert rows[0]["transaction_id"] == "txn-4"
    assert rows[1]["transaction_id"] == "txn-3"
