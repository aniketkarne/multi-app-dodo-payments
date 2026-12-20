"""
Correlation ID plumbing contract tests.

Self-contained on purpose: no conftest.py, no shared fixtures, so this file can
land independently of the other test suites in flight.

Covers:
- middleware ordering (correlation must wrap the request logger and CORS)
- the request logger actually sees the correlation ID
- CORS preflight responses carry X-Correlation-ID
- 500 responses carry X-Correlation-ID
- hostile inbound X-Correlation-ID values are not reflected
- the context variable does not leak past the request
"""
import os
import sys
import logging
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Settings are required at import time and read from the environment.
for _key, _value in {
    "DODO_API_KEY": "test-dodo-key",
    "MYSQL_HOST": "localhost",
    "MYSQL_USER": "test",
    "MYSQL_PASSWORD": "test",
    "MYSQL_DATABASE": "test_db",
    "API_KEY_ENCRYPTION_KEY": "test_encryption_key_min_32_characters_long",
    "WEBHOOK_SIGNING_SECRET": "test-webhook-secret",
    "ENVIRONMENT": "development",
    "CORS_ORIGINS": "http://localhost:3000",
}.items():
    os.environ.setdefault(_key, _value)

from fastapi import APIRouter  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

import main as main_module  # noqa: E402
from middleware.correlation import (  # noqa: E402
    CorrelationIdFilter,
    CorrelationIdMiddleware,
    correlation_id_var,
    normalise_correlation_id,
)


@pytest.fixture(scope="module")
def client():
    return TestClient(main_module.app, raise_server_exceptions=False)


@pytest.fixture(scope="module")
def boom_client():
    """A client whose app has a route that always raises."""
    router = APIRouter()

    @router.get("/__boom__")
    async def boom():
        raise RuntimeError("kaboom")

    main_module.app.include_router(router)
    return TestClient(main_module.app, raise_server_exceptions=False)


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record)


@pytest.fixture
def captured_main_logs():
    handler = _Capture()
    handler.setLevel(logging.DEBUG)
    handler.addFilter(CorrelationIdFilter())

    logger = logging.getLogger("main")
    previous_level = logger.level
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    try:
        yield handler
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)


# --- ordering ---------------------------------------------------------------

def test_correlation_middleware_is_outermost():
    """Index 0 of user_middleware is the outermost layer in Starlette."""
    assert main_module.app.user_middleware[0].cls is CorrelationIdMiddleware


def test_request_logger_runs_inside_correlation_middleware():
    names = [m.cls.__name__ for m in main_module.app.user_middleware]
    assert names.index("CorrelationIdMiddleware") < names.index("BaseHTTPMiddleware")
    assert names.index("CorrelationIdMiddleware") < names.index("CORSMiddleware")


# --- plumbing ---------------------------------------------------------------

def test_request_logs_carry_the_correlation_id(client, captured_main_logs):
    response = client.get("/health", headers={"X-Correlation-ID": "trace-abc-123"})

    assert response.status_code == 200
    assert response.headers["X-Correlation-ID"] == "trace-abc-123"

    started = [r for r in captured_main_logs.records if r.getMessage().startswith("Request started")]
    completed = [r for r in captured_main_logs.records if r.getMessage().startswith("Request completed")]

    assert started, "request logger did not emit a start record"
    assert completed, "request logger did not emit a completion record"
    for record in started + completed:
        assert record.correlation_id == "trace-abc-123"


def test_cors_preflight_response_carries_correlation_id(client):
    allowed_origin = main_module.settings.cors_origins_list[0]
    response = client.options(
        "/health",
        headers={
            "Origin": allowed_origin,
            "Access-Control-Request-Method": "GET",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == allowed_origin
    assert response.headers.get("X-Correlation-ID")


def test_unhandled_exception_response_carries_correlation_id(boom_client):
    response = boom_client.get("/__boom__", headers={"X-Correlation-ID": "trace-boom-1"})

    assert response.status_code == 500
    assert response.headers["X-Correlation-ID"] == "trace-boom-1"


def test_unhandled_exception_log_carries_correlation_id(boom_client, captured_main_logs):
    boom_client.get("/__boom__", headers={"X-Correlation-ID": "trace-boom-2"})

    unhandled = [r for r in captured_main_logs.records if "Unhandled exception" in r.getMessage()]

    assert unhandled, "global exception handler did not log"
    assert unhandled[0].correlation_id == "trace-boom-2"


def test_unhandled_exception_mints_an_id_when_none_supplied(boom_client):
    response = boom_client.get("/__boom__")

    assert response.status_code == 500
    assert response.headers.get("X-Correlation-ID")


# --- inbound value hygiene --------------------------------------------------

@pytest.mark.parametrize(
    "hostile",
    [
        "abc\r\nX-Injected: yes",
        "abc\nX-Injected: yes",
        "A" * 5000,
        "has spaces",
        "semi;colon",
        "",
    ],
)
def test_hostile_correlation_id_is_not_reflected(client, hostile):
    response = client.get("/health", headers={"X-Correlation-ID": hostile})

    assert response.status_code == 200
    echoed = response.headers["X-Correlation-ID"]
    assert echoed != hostile
    assert "\r" not in echoed and "\n" not in echoed
    assert len(echoed) == 36  # minted UUID4


def test_reasonable_correlation_ids_are_preserved(client):
    for value in ("abc-123", "9f8e7d6c5b4a", "req_42", "trace:deadbeef", "v1.2.3"):
        response = client.get("/health", headers={"X-Correlation-ID": value})
        assert response.headers["X-Correlation-ID"] == value


def test_normalise_rejects_oversized_values():
    assert normalise_correlation_id("A" * 65) != "A" * 65
    assert normalise_correlation_id("A" * 64) == "A" * 64


def test_normalise_rejects_none_and_empty():
    for value in (None, ""):
        minted = normalise_correlation_id(value)
        assert len(minted) == 36


# --- no context leakage -----------------------------------------------------

def test_context_variable_is_reset_after_the_request(client):
    correlation_id_var.set(None)

    client.get("/health", headers={"X-Correlation-ID": "trace-leak-check"})

    assert correlation_id_var.get() is None
