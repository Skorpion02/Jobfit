"""La disponibilidad de LM Studio se vuelve a comprobar sin reiniciar la app."""

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx
import pytest
from openai import APIConnectionError

from config.settings import settings
from src.llm.lmstudio_client import LMStudioClient


class FakeServer:
    """Sustituye a `client.with_options(...)`: responde o falla según `up`."""

    def __init__(self):
        self.up = False
        self.calls = 0
        self.models = SimpleNamespace(list=self._list)

    def _list(self):
        self.calls += 1
        if not self.up:
            raise APIConnectionError(request=httpx.Request("GET", "http://lmstudio/v1/models"))
        return SimpleNamespace(data=[SimpleNamespace(id="qwen2.5-7b-instruct")])


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr(settings, "use_lmstudio", True)
    monkeypatch.setattr(settings, "lmstudio_recheck_seconds", 0)
    fake = FakeServer()
    # La comprobación usa self.client.with_options(timeout=..., max_retries=0)
    monkeypatch.setattr("openai.OpenAI.with_options", lambda self, **kw: fake)
    return fake


def test_detects_lmstudio_opened_later(server):
    client = LMStudioClient()
    assert client.available is False

    server.up = True  # el usuario abre LM Studio con la app ya arrancada
    assert client.available is True
    assert client.model == "qwen2.5-7b-instruct"


def test_respects_recheck_interval(server, monkeypatch):
    monkeypatch.setattr(settings, "lmstudio_recheck_seconds", 3600)
    client = LMStudioClient()
    calls_after_start = server.calls

    server.up = True
    assert client.available is False  # aún dentro del intervalo: no se reintenta
    assert server.calls == calls_after_start
    assert client.refresh() is True  # comprobación forzada (p. ej. al cargar la página)


def test_connection_error_switches_to_rules_mode(server):
    server.up = True
    client = LMStudioClient()
    assert client.available is True

    def broken_create(**kwargs):
        raise APIConnectionError(request=httpx.Request("POST", "http://lmstudio/v1/chat/completions"))

    client.client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=broken_create)),
        with_options=lambda **kw: server,
    )
    server.up = False  # el usuario cierra LM Studio
    assert client.chat_completion("hola") is None
    assert client.available is False

    server.up = True  # y lo vuelve a abrir
    assert client.available is True


def test_disabled_never_connects(server, monkeypatch):
    monkeypatch.setattr(settings, "use_lmstudio", False)
    server.up = True
    client = LMStudioClient()
    assert client.available is False
    assert client.refresh() is False
    assert server.calls == 0
