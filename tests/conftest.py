import pytest
from argon2 import PasswordHasher

from backend.services import auth
from backend.settings import Settings, get_settings


@pytest.fixture(autouse=True)
def quick_password_hashing(monkeypatch: pytest.MonkeyPatch):
    """Real argon2 settings are slow on purpose; hundreds of tests sign in."""
    monkeypatch.setattr(auth, "_HASHER", PasswordHasher(time_cost=1, memory_cost=8, parallelism=1))
    monkeypatch.setattr(auth, "_NO_SUCH_USER", auth._HASHER.hash("no account has this password"))


@pytest.fixture(autouse=True)
def isolate_settings(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """Tests never load the real env file or real secrets."""
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    # Each test gets its own database; the real one is never touched.
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
