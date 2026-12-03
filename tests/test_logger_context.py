"""
utils/logger.py LoggerAdapter — context must reach the structured sinks.

JsonFormatter and MixpanelHandler both read record.extra_fields; context
passed through get_logger_with_context() has to land there too, and
context keys that collide with LogRecord reserved names must not crash
the log call.
"""
import json
import logging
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

from utils.logger import JsonFormatter, get_logger_with_context  # noqa: E402


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record)


def _logger_with(handler):
    logger = logging.getLogger("test-logger-context")
    logger.handlers = [handler]
    logger.setLevel(logging.INFO)
    logger.propagate = False
    return logger


def test_context_reaches_structured_fields():
    capture = _Capture()
    adapter = get_logger_with_context("test-logger-context", user_id="u1", session_id="s9")
    adapter.logger = _logger_with(capture)

    adapter.info("paid", extra={"extra_fields": {"path": "/checkout"}})

    assert len(capture.records) == 1
    fields = capture.records[0].extra_fields
    assert fields["user_id"] == "u1"
    assert fields["session_id"] == "s9"
    assert fields["path"] == "/checkout"


def test_context_appears_in_json_output():
    capture = _Capture()
    adapter = get_logger_with_context("test-logger-context", user_id="u1")
    adapter.logger = _logger_with(capture)

    adapter.info("paid")

    line = JsonFormatter().format(capture.records[0])
    parsed = json.loads(line)
    assert parsed["user_id"] == "u1"
    assert parsed["message"] == "paid"


def test_reserved_names_do_not_crash_the_log_call():
    capture = _Capture()
    adapter = get_logger_with_context(
        "test-logger-context", message="m", levelname="X", module="boom"
    )
    adapter.logger = _logger_with(capture)

    adapter.info("still logged")  # must not raise

    assert len(capture.records) == 1
    fields = capture.records[0].extra_fields
    assert fields["module"] == "boom"
    assert fields["message"] == "m"
    assert fields["levelname"] == "X"
    assert capture.records[0].getMessage() == "still logged"


def test_call_site_fields_override_context():
    capture = _Capture()
    adapter = get_logger_with_context("test-logger-context", user_id="from-context")
    adapter.logger = _logger_with(capture)

    adapter.info("paid", extra={"extra_fields": {"user_id": "from-call"}})

    assert capture.records[0].extra_fields["user_id"] == "from-call"
