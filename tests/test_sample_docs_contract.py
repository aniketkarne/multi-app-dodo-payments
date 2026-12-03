"""
Contract between scripts/setup_sample_data.py and the setup docs
(QUICKSTART.md, LOCAL_DEVELOPMENT.md, PROJECT_STRUCTURE.md).

Every app name and product id the docs tell the user to copy-paste must
exist in the sample data the setup script actually creates, and every
generate_api_key.py invocation shown must be runnable as printed.
"""
import os
import re
import sys

os.environ.setdefault("DODO_API_KEY", "test-key")
os.environ.setdefault("API_KEY_ENCRYPTION_KEY", "test-encryption-key-32-chars-min")
os.environ.setdefault("WEBHOOK_SIGNING_SECRET", "test-webhook-secret")
os.environ.setdefault("MYSQL_HOST", "127.0.0.1")
os.environ.setdefault("MYSQL_USER", "test")
os.environ.setdefault("MYSQL_PASSWORD", "test")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

from scripts.setup_sample_data import SAMPLE_APP_NAME, SAMPLE_PRODUCTS  # noqa: E402

DOC_NAMES = ["QUICKSTART.md", "LOCAL_DEVELOPMENT.md", "PROJECT_STRUCTURE.md"]
SAMPLE_PRODUCT_IDS = {p["product_id"] for p in SAMPLE_PRODUCTS}


def _doc_text(name):
    with open(os.path.join(REPO_ROOT, name), encoding="utf-8") as fh:
        return fh.read()


def test_docs_generate_api_key_invocations_are_runnable():
    """Every generate_api_key.py command in the docs: proper space + real app."""
    for name in DOC_NAMES:
        text = _doc_text(name)
        command_lines = [
            line for line in text.splitlines()
            if "generate_api_key.py" in line and "python" in line
        ]
        assert command_lines, f"{name}: expected at least one generate_api_key.py command"
        for line in command_lines:
            assert f"generate_api_key.py {SAMPLE_APP_NAME}" in line, (
                f"{name}: broken command {line.strip()!r} — must be "
                f"'generate_api_key.py {SAMPLE_APP_NAME}'"
            )
        # no glued forms anywhere (script name followed directly by an app name)
        for mention in re.findall(r"generate_api_key\.py[A-Za-z0-9_-]*", text):
            assert mention == "generate_api_key.py", (
                f"{name}: {mention!r} glues the app name to the script name"
            )


def test_docs_app_names_match_sample_data():
    """Every app_name in the docs' request examples is the sample app."""
    for name in DOC_NAMES:
        text = _doc_text(name)
        for app_name in re.findall(r'"app_name":\s*"([^"]+)"', text):
            assert app_name == SAMPLE_APP_NAME, (
                f"{name}: example app_name {app_name!r} is not created by "
                f"setup_sample_data.py (creates {SAMPLE_APP_NAME!r})"
            )


def test_docs_product_ids_match_sample_data():
    """Every product_id in the docs' request examples exists in sample data."""
    for name in DOC_NAMES:
        text = _doc_text(name)
        for product_id in re.findall(r'"product_id":\s*"([^"]+)"', text):
            assert product_id in SAMPLE_PRODUCT_IDS, (
                f"{name}: example product_id {product_id!r} is not created by "
                f"setup_sample_data.py (creates {sorted(SAMPLE_PRODUCT_IDS)})"
            )


def test_sample_product_ids_are_unique_and_ordered():
    ids = [p["product_id"] for p in SAMPLE_PRODUCTS]
    assert len(ids) == len(set(ids)), "duplicate product_id in sample data"
    orders = [p["display_order"] for p in SAMPLE_PRODUCTS]
    assert len(orders) == len(set(orders)), "duplicate display_order in sample data"


def test_docs_mention_the_sample_app():
    """The app the script creates is the app the docs talk about."""
    for name in DOC_NAMES:
        assert SAMPLE_APP_NAME in _doc_text(name), (
            f"{name}: never mentions the app setup_sample_data.py creates"
        )
