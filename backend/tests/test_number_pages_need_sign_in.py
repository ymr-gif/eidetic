"""The usage number pages answer only someone who is signed in, and most of them
only an admin. /health stays open: the uptime check uses it."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.graph import router as graph_router
from api.system import router as system_router
from auth.security import get_current_user
from core.db import get_db
from observability.metrics_api import router as metrics_router

ADMIN_PAGES = [
    "/metrics/overview",
    "/metrics/models",
    "/metrics/latency",
    "/system/hardware",
    "/hardware",
    "/graph/health",
    "/metrics/prometheus",
]
SIGNED_IN_PAGES = ["/breakers"]


@pytest.fixture
def app():
    app = FastAPI()
    for router in (metrics_router, system_router, graph_router):
        app.include_router(router)

    async def _no_db():
        yield None

    app.dependency_overrides[get_db] = _no_db
    return app


def _sign_in(app, role):
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1, role=role)


@pytest.mark.parametrize("path", ADMIN_PAGES + SIGNED_IN_PAGES)
def test_signed_out_gets_401(app, path):
    assert TestClient(app).get(path).status_code == 401


@pytest.mark.parametrize("path", ADMIN_PAGES)
def test_normal_user_gets_403_on_admin_pages(app, path):
    _sign_in(app, "user")
    assert TestClient(app).get(path).status_code == 403


def test_normal_user_keeps_the_breaker_strip(app):
    _sign_in(app, "user")
    assert TestClient(app).get("/breakers").status_code == 200


@pytest.mark.parametrize("path", ["/metrics/overview", "/metrics/models", "/metrics/latency", "/hardware"])
def test_admin_still_reads_the_numbers(app, path):
    _sign_in(app, "admin")
    assert TestClient(app).get(path).status_code == 200


def test_the_second_copy_of_the_numbers_needs_sign_in():
    pytest.importorskip("arq")
    import main

    assert TestClient(main.app).get("/prometheus").status_code == 401
