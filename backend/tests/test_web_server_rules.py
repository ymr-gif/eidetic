"""What the public web server (docker/nginx.frontend.conf) lets through and which
browser protections it sends. Reads the file; no nginx needed."""
import re
from pathlib import Path

import pytest

CONF = Path(__file__).resolve().parents[2] / "docker" / "nginx.frontend.conf"


def _directives() -> str:
    return "\n".join(l for l in CONF.read_text().splitlines() if not l.strip().startswith("#"))


def _hidden(path: str) -> bool:
    rules = re.findall(r"location ~ (\S+) \{\s*return 404;", _directives())
    return any(re.search(rule, path) for rule in rules)


@pytest.mark.parametrize("path", [
    "/api/prometheus", "/api/prometheus/", "/api/metrics", "/api/metrics/prometheus",
    "/api/docs", "/api/docs/oauth2-redirect", "/api/redoc", "/api/openapi.json",
])
def test_operator_pages_are_not_public(path):
    assert _hidden(path)


@pytest.mark.parametrize("path", [
    "/api/health", "/api/auth/token", "/api/chat/stream", "/api/metrics/overview", "/api/breakers",
])
def test_the_app_itself_still_gets_through(path):
    assert not _hidden(path)


def test_operator_pages_are_hidden_by_the_production_config_too():
    prod = CONF.with_name("nginx.prod.conf").read_text()
    rule = re.search(r"location ~ (\S+) \{\s*return 404;", CONF.read_text()).group(1)
    assert f"location ~ {rule}" in prod


def test_browser_protections_reach_every_answer():
    conf = _directives()
    server_level = conf[:conf.index("location ")]
    for header in ("Content-Security-Policy", "X-Frame-Options", "X-Content-Type-Options",
                   "Referrer-Policy", "Permissions-Policy"):
        assert f"add_header {header} " in server_level
    # One add_header inside a location would switch all of the above off there.
    assert "add_header" not in conf[conf.index("location "):]


def test_only_our_own_scripts_may_run():
    policy = re.search(r'Content-Security-Policy "([^"]+)"', _directives()).group(1)
    scripts = next(p.strip() for p in policy.split(";") if p.strip().startswith("script-src"))
    assert scripts == "script-src 'self'"


def test_database_and_monitoring_ports_stay_on_this_machine():
    compose = CONF.with_name("docker-compose.yml").read_text()
    for port in ("7474:7474", "7687:7687", "9090:9090", "3001:3000", "8888:8080"):
        assert f'- "127.0.0.1:{port}"' in compose


def test_file_reader_has_a_memory_limit():
    compose = CONF.with_name("docker-compose.yml").read_text()
    service = re.search(r"\n  arq-worker:\n(.*?)\n  \w[\w-]*:\n", compose, re.S).group(1)
    assert re.search(r"^    mem_limit: \d+[mg]$", service, re.M)
