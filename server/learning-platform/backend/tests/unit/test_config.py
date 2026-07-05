"""Unit tests for configuration parsing and derived settings.

Focused on the pure helpers and computed fields in ``app.core.config`` that do
not need the environment to be set up in any particular way.
"""

import pytest

from app.core.config import Settings, parse_cors


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("http://a.com,http://b.com", ["http://a.com", "http://b.com"]),
        ("http://a.com, http://b.com ", ["http://a.com", "http://b.com"]),
        ("http://single.com", ["http://single.com"]),
        (["http://a.com", "http://b.com"], ["http://a.com", "http://b.com"]),
    ],
)
def test_parse_cors_valid_inputs(raw, expected) -> None:
    assert parse_cors(raw) == expected


def test_parse_cors_passes_through_json_style_string() -> None:
    # A value that already looks like a JSON list is returned untouched so
    # pydantic can decode it itself.
    assert parse_cors('["http://a.com"]') == '["http://a.com"]'


def test_parse_cors_rejects_unsupported_type() -> None:
    with pytest.raises(ValueError):
        parse_cors(123)


def _make_settings(**overrides) -> Settings:
    base = {
        "PROJECT_NAME": "Test Platform",
        "ENVIRONMENT": "local",
        "SECRET_KEY": "unit-test-secret-key",
        "POSTGRES_SERVER": "db.example.com",
        "POSTGRES_PORT": 5432,
        "POSTGRES_USER": "testuser",
        "POSTGRES_PASSWORD": "testpass",
        "POSTGRES_DB": "testdb",
        "FIRST_SUPERUSER": "admin@example.com",
        "FIRST_SUPERUSER_PASSWORD": "admin-password",
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def test_sqlalchemy_database_uri_is_built_from_postgres_parts() -> None:
    settings = _make_settings()
    assert (
        str(settings.SQLALCHEMY_DATABASE_URI)
        == "postgresql+psycopg://testuser:testpass@db.example.com:5432/testdb"
    )


def test_all_cors_origins_includes_frontend_host() -> None:
    settings = _make_settings(
        BACKEND_CORS_ORIGINS="http://a.com,http://b.com",
        FRONTEND_HOST="http://frontend.example.com",
    )
    assert settings.all_cors_origins == [
        "http://a.com",
        "http://b.com",
        "http://frontend.example.com",
    ]


def test_emails_enabled_reflects_smtp_configuration() -> None:
    assert _make_settings(SMTP_HOST=None).emails_enabled is False
    assert (
        _make_settings(
            SMTP_HOST="smtp.example.com",
            EMAILS_FROM_EMAIL="noreply@example.com",
        ).emails_enabled
        is True
    )
