"""La interfaz dice qué entregables ha generado realmente la IA."""

import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from docx import Document

from config.settings import settings
from src.extractor.cv_parser import CVParser
from src.extractor.job_parser import JobParser
from src.generator import cv_full_analyzer as fa
from src.generator.cv_full_analyzer import CVFullAnalyzer
from src.llm.lmstudio_client import LMStudioClient

NOTA_IA = "análisis generado con IA"
NOTA_BASICA = "modo básico"


@pytest.fixture
def fuentes(llm_simulado, cv_ficticio_txt, oferta_ficticia):
    """Ejecuta el analizador sin interfaz y devuelve su resultado"""
    def _ejecutar():
        return CVFullAnalyzer().analyze(
            CVParser().parse_cv(cv_ficticio_txt, "txt"), JobParser().extract_job_data(oferta_ficticia))
    return _ejecutar


def _comprobar_notas(salida, generados):
    for letra in "ABCEF":  # D es el texto del CV: no lleva nota
        assert (NOTA_IA in salida[letra]) == (letra in generados), letra
        assert (NOTA_BASICA in salida[letra]) == (letra not in generados), letra


def test_six_of_six(analizar, fuentes, cv_ficticio_txt):
    resultado = fuentes()
    assert resultado["llm_sources"] == dict.fromkeys("ABCDEF", True)
    assert resultado["llm_used"] is True


def test_six_of_six_in_interface(analizar, cv_ficticio_txt):
    salida = analizar(cv_ficticio_txt)
    _comprobar_notas(salida, "ABCDEF")
    assert salida["estado"].startswith("✅")
    assert "⚠️" not in salida["estado"]
    assert Path(salida["txt"]).read_text(encoding="utf-8") == salida["D"]
    texto_docx = "\n".join(p.text for p in Document(salida["docx"]).paragraphs)
    assert "FINAL-DEL-CV-ADAPTADO" in texto_docx


def test_every_call_fails(llm_simulado, fuentes):
    llm_simulado.fallar()  # disponible, pero ninguna llamada responde
    resultado = fuentes()
    assert resultado["llm_sources"] == dict.fromkeys("ABCDEF", False)
    assert resultado["llm_used"] is False


@pytest.mark.parametrize("disponible", [True, False])
def test_zero_of_six_in_interface(analizar, llm_simulado, cv_ficticio_txt, disponible):
    llm_simulado.fallar()
    llm_simulado.available = disponible
    salida = analizar(cv_ficticio_txt)
    _comprobar_notas(salida, "")
    assert salida["estado"].startswith("⚠️")
    assert "✅" not in salida["estado"]
    assert NOTA_BASICA in salida["estado"].lower()
    assert salida["txt"] is None and salida["docx"] is None
    assert "CV reescrito no generado" in salida["D"]
    # Si el servicio responde pero no sirve, no se dice que no está disponible
    for texto in (salida["A"], salida["D"], salida["E"]):
        assert ("no disponible" in texto) == (not disponible)


def test_mixed_case(llm_simulado, fuentes):
    llm_simulado.fallar("B", "D")
    resultado = fuentes()
    # Sin CV reescrito no hay nada que revisar: F tampoco se pide
    assert resultado["llm_sources"] == {
        "A": True, "B": False, "C": True, "D": False, "E": True, "F": False}
    assert resultado["llm_used"] is True
    assert "F" not in llm_simulado.claves()


def test_mixed_case_in_interface(analizar, llm_simulado, cv_ficticio_txt):
    llm_simulado.fallar("B", "D")
    salida = analizar(cv_ficticio_txt)
    _comprobar_notas(salida, "ACE")
    assert salida["estado"].startswith("⚠️")
    assert "3 de 6" in salida["estado"]
    assert "B, D y F" in salida["estado"]
    assert salida["txt"] is None and salida["docx"] is None


def test_only_one_basic_deliverable(analizar, llm_simulado, cv_ficticio_txt):
    llm_simulado.respuestas["C"] = "esto no es JSON"
    salida = analizar(cv_ficticio_txt)
    _comprobar_notas(salida, "ABDEF")
    assert salida["estado"].startswith("⚠️") and "5 de 6" in salida["estado"]
    # D sí se generó: las descargas siguen disponibles
    assert Path(salida["txt"]).is_file() and Path(salida["docx"]).is_file()


def test_exception_in_one_call_only_affects_that_deliverable(llm_simulado, fuentes):
    llm_simulado.respuestas["E"] = RuntimeError("fallo simulado")
    sources = fuentes()["llm_sources"]
    assert [letra for letra, ia in sources.items() if not ia] == ["E"]


def test_rewritten_cv_with_only_notes_is_not_a_cv(llm_simulado, fuentes):
    # Tras quitar las notas del LLM no queda CV: no vale como generado
    llm_simulado.respuestas["D"] = "### Notas adicionales\n" + "Texto que no es un CV. " * 20
    assert fuentes()["llm_sources"]["D"] is False


def test_fallback_checklist_does_not_mark_anything_as_ok(llm_simulado, fuentes):
    llm_simulado.fallar("F")
    puntos = fuentes()["F_checklist"]["checklist"]
    assert puntos
    assert {punto["estado"] for punto in puntos} == {"advertencia"}


def test_provider_name_is_used_in_status(analizar, monkeypatch, cv_ficticio_txt):
    monkeypatch.setattr(settings, "llm_provider_name", "Groq")
    assert "Groq" in analizar(cv_ficticio_txt)["estado"]


@pytest.fixture
def cliente_real(monkeypatch, llm_simulado):
    """Cliente real de LM Studio; solo se sustituye la llamada a la API.

    Contesta lo mismo que `llm_simulado`. Las claves de `cortadas` llegan con
    finish_reason="length" y sin sus últimos caracteres: {"D": 20} le quita 20 a D.
    """
    monkeypatch.setattr(settings, "use_lmstudio", False)
    cliente = LMStudioClient()  # sin comprobar la conexión: los tests no usan red
    monkeypatch.setattr(settings, "use_lmstudio", True)
    cliente.available = True
    cliente.cortadas = {}

    def create(messages, max_tokens, **kwargs):
        contenido = llm_simulado.chat_completion(messages[-1]["content"])
        quitar = cliente.cortadas.get(llm_simulado.claves()[-1])
        return SimpleNamespace(
            choices=[SimpleNamespace(
                message=SimpleNamespace(content=contenido[:-quitar] if quitar else contenido),
                finish_reason="length" if quitar else "stop")],
            usage=SimpleNamespace(prompt_tokens=7636, completion_tokens=556, total_tokens=8192))

    monkeypatch.setattr(cliente.client.chat.completions, "create", create)
    monkeypatch.setattr(fa, "lmstudio_client", cliente)
    return cliente


def test_complete_answers_through_the_real_client(analizar, cliente_real, cv_ficticio_txt):
    salida = analizar(cv_ficticio_txt)
    assert salida["estado"].startswith("✅")
    assert Path(salida["docx"]).is_file()


def test_cut_cv_is_not_presented_as_complete(analizar, cliente_real, llm_simulado, cv_ficticio_txt, caplog):
    cliente_real.cortadas = {"D": 20}
    with caplog.at_level(logging.DEBUG):
        salida = analizar(cv_ficticio_txt)

    assert salida["estado"].startswith("⚠️") and "D y F" in salida["estado"]
    assert salida["txt"] is None and salida["docx"] is None
    assert "F" not in llm_simulado.claves()
    # El texto de D explica la causa y qué hacer, sin culpar a la conexión
    assert "CV reescrito no generado" in salida["D"]
    assert "se ha cortado" in salida["D"] and "16.384" in salida["D"] and "más cortos" in salida["D"]
    assert "Comprueba que LM Studio está abierto" not in salida["D"]
    # El servicio sigue disponible: E se genera después
    _comprobar_notas(salida, "ABCE")
    avisos = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("cortado" in aviso for aviso in avisos)
    assert "Acme" not in caplog.text and "Ana Ruiz" not in caplog.text


def test_cut_cv_in_llm_sources(cliente_real, fuentes):
    cliente_real.cortadas = {"D": 20}
    assert fuentes()["llm_sources"] == {
        "A": True, "B": True, "C": True, "D": False, "E": True, "F": False}
    assert cliente_real.available is True


def test_cut_json_is_not_repaired(cliente_real, fuentes):
    # _safe_json cierra las llaves que faltan: el resultado parecería completo
    cliente_real.cortadas = {"E": 1}
    assert [letra for letra, ia in fuentes()["llm_sources"].items() if not ia] == ["E"]


def test_cut_notice_disappears_in_the_next_analysis(analizar, cliente_real, llm_simulado, cv_ficticio_txt):
    cliente_real.cortadas = {"D": 20}
    analizar(cv_ficticio_txt)
    cliente_real.cortadas = {}
    llm_simulado.respuestas["D"] = "Respuesta demasiado corta para ser un CV"
    assert "se ha cortado" not in analizar(cv_ficticio_txt)["D"]


def test_public_demo_does_not_ask_to_load_a_model(analizar, cliente_real, cv_ficticio_txt, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", True)
    cliente_real.cortadas = {"D": 20}
    texto = analizar(cv_ficticio_txt)["D"]
    assert "se ha cortado" in texto and "más cortos" in texto and "16.384" not in texto
