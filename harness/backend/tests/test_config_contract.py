"""The documented production model contract, enforced in code.

The README used to claim that a production instance refuses to boot without a
configured model while ``config.py`` silently accepted the old ``offline``
provider and booted with no provider at all. This module makes the promise a
test: the stricter branch must exist in the shipped code, and it must stay
stricter than the desktop/development degradation path.
"""
from __future__ import annotations

import pytest

from app.config import Settings


def _production_env(monkeypatch) -> None:
    monkeypatch.setattr('app.config.load_dotenv', lambda *args, **kwargs: {})
    monkeypatch.setenv('HARNESS_ENV', 'production')
    monkeypatch.setenv('HARNESS_DATABASE_URL', 'postgresql+psycopg://u:p@db.test/app')
    monkeypatch.setenv('HARNESS_SECRET', 'luminfest-production-secret-0123456789-abcdef')
    monkeypatch.setenv('HARNESS_ALLOWED_HOSTS', 'api.example.test')
    monkeypatch.setenv('HARNESS_LEGAL_TEMPLATE_OK', '1')


def test_production_refuses_to_boot_without_a_model(monkeypatch):
    """The README's promise is not prose: no provider means no production settings."""
    _production_env(monkeypatch)
    monkeypatch.delenv('HARNESS_TUTOR_PROVIDER', raising=False)
    with pytest.raises(ValueError, match='configured language model'):
        Settings.from_env()


def test_production_refuses_the_old_offline_provider(monkeypatch):
    """``offline`` cannot smuggle the degraded experience into a hosted instance."""
    _production_env(monkeypatch)
    monkeypatch.setenv('HARNESS_TUTOR_PROVIDER', 'offline')
    with pytest.raises(ValueError, match='offline is no longer supported'):
        Settings.from_env()


def test_production_accepts_a_configured_provider(monkeypatch):
    """The guard rejects missing configuration, not the production deployment itself."""
    _production_env(monkeypatch)
    monkeypatch.setenv('HARNESS_TUTOR_PROVIDER', 'openai')
    monkeypatch.setenv('HARNESS_TUTOR_URL', 'https://api.openai.com/v1')
    monkeypatch.setenv('HARNESS_TUTOR_MODEL', 'gpt-4o-mini')
    monkeypatch.setenv('HARNESS_TUTOR_KEY', 'test-key')
    settings = Settings.from_env()
    assert settings.provider == 'openai'
