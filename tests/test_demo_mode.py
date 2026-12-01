"""Modo demo (Hugging Face Spaces) y proveedor de IA configurable."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from config.settings import settings
from interface.gradio_app import DEMO_DISABLED_MESSAGE, JobFitApp
from src.llm.lmstudio_client import LMStudioClient


@pytest.fixture(scope="module")
def app():
    return JobFitApp()


def test_api_key_is_configurable(monkeypatch):
    monkeypatch.setattr(settings, "use_lmstudio", False)
    monkeypatch.setattr(settings, "lmstudio_api_key", "test-key")
    assert LMStudioClient().client.api_key == "test-key"


def test_default_api_key_for_lm_studio():
    assert settings.lmstudio_api_key == "lm-studio"


def test_demo_mode_hides_logs_and_diagnostics(app, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", True)
    # Aunque la pestaña esté oculta, los endpoints de la API siguen existiendo
    assert app.get_recent_logs(100) == DEMO_DISABLED_MESSAGE
    assert app.get_diagnostics() == DEMO_DISABLED_MESSAGE


def test_local_mode_keeps_logs_and_diagnostics(app, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", False)
    assert app.get_diagnostics() != DEMO_DISABLED_MESSAGE
    assert app.get_recent_logs(50) != DEMO_DISABLED_MESSAGE


def test_demo_status_uses_provider_name(app, monkeypatch):
    monkeypatch.setattr(settings, "use_lmstudio", True)
    monkeypatch.setattr(settings, "demo_mode", True)
    monkeypatch.setattr(settings, "llm_provider_name", "Groq")
    from src.llm import lmstudio_client as module
    monkeypatch.setattr(module.lmstudio_client, "refresh", lambda: False)
    status = app._get_lmstudio_status()
    assert "Groq" in status
    assert "LM Studio" not in status

