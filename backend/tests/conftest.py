import os
import sys
import tempfile
from pathlib import Path

import pytest

_TMP = tempfile.mkdtemp(prefix="pabx-test-")
os.environ.update(
    PABX_DATABASE_URL=f"sqlite:///{_TMP}/test.db",
    PABX_AMI_ENABLED="false",
    PABX_ASTERISK_CONF_DIR=f"{_TMP}/conf",
    PABX_RECORDINGS_DIR=f"{_TMP}/rec",
    PABX_SOUNDS_DIR=f"{_TMP}/sounds",
    PABX_ADMIN_EMAIL="root@test.local",
    PABX_ADMIN_PASSWORD="segredo123",
    PABX_SECRET_KEY="test-secret-key-with-at-least-32-bytes!!",
)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402

TMP = Path(_TMP)


@pytest.fixture()
def client():
    Base.metadata.drop_all(engine)
    with TestClient(app) as c:
        yield c


def login(client, email="root@test.local", password="segredo123"):
    r = client.post("/api/auth/login", data={"username": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture()
def root(client):
    return login(client)


@pytest.fixture()
def tenant(client, root):
    r = client.post(
        "/api/tenants",
        json={
            "name": "Provedor Acme", "slug": "acme", "max_extensions": 5, "max_trunks": 2,
            "admin_email": "admin@acme.com", "admin_password": "acme1234",
        },
        headers=root,
    )
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture()
def admin(client, tenant):
    return login(client, "admin@acme.com", "acme1234")
