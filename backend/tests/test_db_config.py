"""Managed-PostgreSQL TLS settings."""

import pytest

from app.core import config
from app.db import session


def _with(monkeypatch: pytest.MonkeyPatch, **env: str) -> None:
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    config.get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _restore_settings():  # type: ignore[no-untyped-def]
    yield
    config.get_settings.cache_clear()


def test_no_ca_file_or_sqlite_adds_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    # Explicitly empty: a developer's backend/.env may set a CA file.
    _with(
        monkeypatch,
        BAC_DATABASE_URL="postgresql+asyncpg://u:p@db.example.com:5432/x?ssl=require",
        BAC_DATABASE_CA_FILE="",
    )
    assert session.db_connect_args() == {}
    _with(monkeypatch, BAC_DATABASE_URL="sqlite+aiosqlite:///x.db", BAC_DATABASE_CA_FILE="certs/ca.pem")
    assert session.db_connect_args() == {}


def test_missing_ca_file_is_reported_clearly(monkeypatch: pytest.MonkeyPatch) -> None:
    _with(
        monkeypatch,
        BAC_DATABASE_URL="postgresql+asyncpg://u:p@db.example.com:5432/x",
        BAC_DATABASE_CA_FILE="certs/does-not-exist.pem",
    )
    with pytest.raises(RuntimeError, match="BAC_DATABASE_CA_FILE not found") as err:
        session.db_connect_args()
    assert str(session.BACKEND_DIR) in str(err.value)  # relative paths resolve from the backend folder


def test_ca_file_enables_verified_tls(monkeypatch: pytest.MonkeyPatch) -> None:
    import ssl

    import certifi

    _with(
        monkeypatch,
        BAC_DATABASE_URL="postgresql+asyncpg://u:p@db.example.com:5432/x",
        BAC_DATABASE_CA_FILE=certifi.where(),  # any valid PEM bundle
    )
    ctx = session.db_connect_args()["ssl"]
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is True
