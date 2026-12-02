import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DATAPACK = ROOT / "data" / "reference" / "QazTwin_Lite_DataPack.xlsx"
EMULATOR = ROOT / "data" / "reference" / "iot_emulator.py"


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    """Every test gets its own empty store and accounts, so tests never touch data/."""
    from app import auth, store

    monkeypatch.setattr(store, "STORE_DIR", tmp_path / "store")
    monkeypatch.setattr(auth, "ACCOUNTS_PATH", tmp_path / "accounts.json")
    monkeypatch.setattr(auth, "SECRET_PATH", tmp_path / "secret.key")
    yield tmp_path / "store"


@pytest.fixture
def anon():
    """A client without a session."""
    from fastapi.testclient import TestClient

    from app.live import hub
    from app.main import app

    hub.__init__()  # fresh live state
    with TestClient(app) as c:
        yield c


@pytest.fixture
def client(anon):
    """A client logged in to the demo account (it owns the data-pack enterprises)."""
    from app import auth

    r = anon.post("/api/auth/login", json={"login": auth.DEMO_LOGIN, "password": auth.DEMO_PASSWORD})
    assert r.status_code == 200, r.text
    return anon


@pytest.fixture
def datapack_bytes():
    return DATAPACK.read_bytes()


@pytest.fixture
def emulator():
    import importlib.util

    spec = importlib.util.spec_from_file_location("iot_emulator", EMULATOR)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
