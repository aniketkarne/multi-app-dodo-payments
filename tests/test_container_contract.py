"""
Contract tests for the container build and dependency manifest.

These pin the promises the Dockerfile / docker-compose / requirements.txt make
to whoever runs `docker compose up`: that the healthcheck actually detects an
unhealthy service, that the compose file does not reference files that are not
in the repo, and that requirements.txt carries no dependency with a known
published CVE.

Stdlib + PyYAML only - no app import, no MySQL, no Dodo key.
"""
import ast
import os
import re
import subprocess

import pytest
import yaml

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCKERFILE = os.path.join(REPO_ROOT, "Dockerfile")
COMPOSE = os.path.join(REPO_ROOT, "docker-compose.yml")
REQUIREMENTS = os.path.join(REPO_ROOT, "requirements.txt")


def read(path):
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


# --------------------------------------------------------------------------
# Dockerfile healthcheck
# --------------------------------------------------------------------------

def healthcheck_command():
    """Return the shell command the Dockerfile HEALTHCHECK runs."""
    text = read(DOCKERFILE)
    match = re.search(r"^HEALTHCHECK[^\n]*\\\n\s*CMD\s+(.+?)\s*$", text, re.M)
    assert match, "Dockerfile has no HEALTHCHECK ... CMD line"
    return match.group(1)


def run_healthcheck_against(status_code):
    """Run the real HEALTHCHECK command against a stub /health returning status_code.

    The stub binds an ephemeral port; the command under test is rewritten only
    to point at that port, so its status-checking logic runs verbatim.
    """
    import http.server
    import threading

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"stub"}')

        def log_message(self, format, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        cmd = healthcheck_command()
        cmd = cmd.replace("localhost:8001", "127.0.0.1:%d" % port)
        cmd = cmd.replace("127.0.0.1:8001", "127.0.0.1:%d" % port)
        env = dict(os.environ, SERVICE_PORT=str(port))
        return subprocess.run(
            ["/bin/sh", "-c", cmd],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
        )
    finally:
        server.shutdown()


def test_healthcheck_fails_on_http_500():
    """A service answering 500 must mark the container unhealthy.

    requests.get() does not raise on 4xx/5xx, so a healthcheck that only calls
    it exits 0 and Docker reports the container healthy while every request
    fails.
    """
    result = run_healthcheck_against(500)
    assert result.returncode != 0, (
        "healthcheck exited 0 against an HTTP 500 response: the container is "
        "reported healthy while the service is failing. stderr=%r" % result.stderr
    )


def test_healthcheck_passes_on_http_200():
    """The healthy path must still succeed - guards against over-correcting."""
    result = run_healthcheck_against(200)
    assert result.returncode == 0, (
        "healthcheck failed against a healthy HTTP 200 response: %r" % result.stderr
    )


def test_healthcheck_does_not_depend_on_requests():
    """The probe must not need an HTTP client that is not in the runtime image.

    requests is only pulled in transitively by mixpanel; pinning the probe to
    it makes the healthcheck fail closed on a slim install.
    """
    cmd = healthcheck_command()
    assert "requests" not in cmd, (
        "HEALTHCHECK imports requests, which is not a direct dependency: %r" % cmd
    )


def test_healthcheck_uses_the_configured_port():
    """The probe must follow SERVICE_PORT, not a hardcoded 8001.

    QUICKSTART.md tells operators to change SERVICE_PORT in docker-compose.yml
    when the port is taken; a hardcoded probe would then fail forever.
    """
    cmd = healthcheck_command()
    assert "SERVICE_PORT" in cmd, (
        "HEALTHCHECK hardcodes a port instead of reading SERVICE_PORT: %r" % cmd
    )


# --------------------------------------------------------------------------
# docker-compose integrity
# --------------------------------------------------------------------------

def test_compose_waits_for_database_health():
    """payment-service must not start until payment-db passes its healthcheck.

    init_db() runs in the FastAPI lifespan and raises on failure, so starting
    the API before MySQL accepts connections crash-loops the container.
    """
    compose = yaml.safe_load(read(COMPOSE))
    service = compose["services"]["payment-service"]
    depends = service.get("depends_on")
    assert depends, "payment-service has no depends_on"

    if isinstance(depends, list):
        pytest.fail(
            "depends_on is a bare list, so compose only waits for the container "
            "to start, not for MySQL to accept connections: %r" % depends
        )

    assert depends["payment-db"].get("condition") == "service_healthy", (
        "depends_on must gate on service_healthy: %r" % depends
    )


def test_compose_has_no_deprecated_version_key():
    """Compose v2 warns on every invocation about the obsolete `version` key."""
    compose = yaml.safe_load(read(COMPOSE))
    assert "version" not in compose, (
        "docker-compose.yml still sets the obsolete top-level `version` key"
    )


# --------------------------------------------------------------------------
# requirements.txt
# --------------------------------------------------------------------------

def parse_requirements():
    """Yield (name, specifier) for every non-comment requirement line."""
    for raw in read(REQUIREMENTS).splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        match = re.match(r"^([A-Za-z0-9._-]+)\s*(.*)$", line)
        assert match, "unparseable requirement line: %r" % raw
        yield match.group(1).lower().replace("_", "-"), match.group(2).strip()


def pinned_version(name):
    for req_name, spec in parse_requirements():
        if req_name == name:
            match = re.match(r"^==\s*([^\s;]+)$", spec)
            return match.group(1) if match else None
    return None


def test_no_duplicate_requirements():
    """A package listed twice is silently resolved to whichever pip sees last."""
    seen = {}
    duplicates = []
    for name, _ in parse_requirements():
        if name in seen:
            duplicates.append(name)
        seen[name] = True
    assert not duplicates, "requirements.txt lists the same package twice: %s" % duplicates


def test_no_unused_dependencies():
    """Every declared dependency must be imported by the code or be a transitive need.

    python-jose, passlib, structlog and python-multipart are declared but never
    imported anywhere in the repo, and each carries published CVEs.
    """
    declared = {name for name, _ in parse_requirements()}

    imported = set()
    for dirpath, dirnames, filenames in os.walk(REPO_ROOT):
        dirnames[:] = [d for d in dirnames
                       if d not in {".git", ".venv", "venv", "__pycache__", "node_modules"}]
        for filename in filenames:
            if not filename.endswith(".py"):
                continue
            path = os.path.join(dirpath, filename)
            try:
                tree = ast.parse(read(path))
            except (SyntaxError, UnicodeDecodeError):
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        imported.add(alias.name.split(".")[0].lower())
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module.split(".")[0].lower())

    # import name -> distribution name, for the ones that differ
    aliases = {
        "python-jose": "jose",
        "python-multipart": "multipart",
        "python-dotenv": "dotenv",
        "python-dateutil": "dateutil",
        "pydantic-settings": "pydantic_settings",
        "pytest-asyncio": "pytest_asyncio",
        "pytest-cov": "pytest_cov",
        "uvicorn": "uvicorn",
    }
    # Not imported directly, but required at runtime by something that is.
    #   cryptography  - pymysql caching_sha2_password / sha256_password auth
    #   requests      - mixpanel's HTTP transport
    #   python-dotenv - pydantic-settings reads env_file via it
    #   pymysql       - the mysql+pymysql:// driver in Settings.database_url
    transitive = {"cryptography", "requests", "python-dotenv", "pymysql"}

    unused = []
    for name in sorted(declared):
        module = aliases.get(name, name.replace("-", "_"))
        if module in imported or name in transitive:
            continue
        unused.append(name)

    assert not unused, (
        "requirements.txt declares dependencies no module imports: %s" % unused
    )


def test_no_known_vulnerable_pins():
    """Pinned versions must be at or above the fixed release for published CVEs.

    Floors taken from the OSV advisories for each package.
    """
    floors = {
        # CVE-2024-33663 (algorithm confusion), CVE-2024-33664 (DoS)
        "python-jose": (3, 4, 0),
        # CVE-2024-24762 (ReDoS), CVE-2024-53981 (DoS), CVE-2026-24486
        "python-multipart": (0, 0, 22),
        # CVE-2024-35195 (verify=False leak), CVE-2024-47081 (netrc leak)
        "requests": (2, 32, 4),
        # CVE-2024-0727, CVE-2024-26130
        "cryptography": (42, 0, 4),
    }

    def as_tuple(version):
        return tuple(int(part) for part in re.findall(r"\d+", version)[:3])

    too_old = []
    for name, floor in floors.items():
        version = pinned_version(name)
        if version is None:
            continue  # not pinned (or removed) - nothing to assert
        if as_tuple(version) < floor:
            too_old.append("%s==%s is below the fixed release %s"
                           % (name, version, ".".join(str(p) for p in floor)))

    assert not too_old, "requirements.txt pins vulnerable versions: %s" % too_old


def test_test_dependencies_are_not_runtime_dependencies():
    """pytest must not ship in the production image.

    Keeping the test stack in requirements.txt means every deploy pulls pytest
    and its plugins into the runtime container.
    """
    declared = {name for name, _ in parse_requirements()}
    leaked = sorted(declared & {"pytest", "pytest-asyncio", "pytest-cov"})
    assert not leaked, (
        "test-only packages are declared as runtime dependencies: %s" % leaked
    )


def test_dev_requirements_file_exists():
    """The split must actually ship a dev manifest for CI and local runs."""
    path = os.path.join(REPO_ROOT, "requirements-dev.txt")
    assert os.path.exists(path), "requirements-dev.txt is missing"


def test_dev_requirements_covers_the_test_stack():
    path = os.path.join(REPO_ROOT, "requirements-dev.txt")
    if not os.path.exists(path):
        pytest.skip("requirements-dev.txt not present")
    text = read(path).lower()
    for package in ("pytest", "pytest-asyncio", "pytest-cov"):
        assert package in text, "requirements-dev.txt is missing %s" % package


def test_dockerfile_installs_runtime_requirements_only():
    """The image must not `pip install -r requirements-dev.txt`."""
    text = read(DOCKERFILE)
    assert "requirements-dev.txt" not in text, (
        "Dockerfile installs the dev requirements into the runtime image"
    )
