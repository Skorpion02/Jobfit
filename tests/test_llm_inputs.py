"""El LLM recibe el CV y la oferta completos (sin pasar por lo que entienda el parser)."""

import logging

import pytest

from src.extractor.cv_parser import CVParser
from src.generator import cv_full_analyzer as fa
from src.generator.cv_full_analyzer import CVFullAnalyzer

FRAGMENTOS = [
    "ocho cursos", "Go", "C#", "scikit-learn", "AWS Solutions Architect 2023",
    "Reduje un 40%", "herramientas de trabajo", "Julio 2022 - Actual",
]


def _cv_largo(caracteres: int) -> str:
    lineas, total, i = [], 0, 0
    while total <= caracteres:
        lineas.append(f"- Línea número {i:04d} del CV con texto de relleno")
        total += len(lineas[-1]) + 1
        i += 1
    return "\n".join(lineas)


@pytest.mark.parametrize("entregable", ["A", "B", "C", "D", "E"])
def test_prompts_contain_whole_cv(analizar, llm_simulado, cv_ficticio_txt, cv_ficticio, entregable):
    analizar(cv_ficticio_txt)
    prompt = llm_simulado.prompt_de(entregable)
    for fragmento in FRAGMENTOS:
        assert fragmento in prompt
    # No solo los fragmentos: el CV va entero y tal como se extrajo
    assert cv_ficticio.strip() in prompt


def test_job_with_eight_bullets_keeps_them_all(analizar, llm_simulado, cv_ficticio, tmp_path):
    vinetas = [f"- Tarea {n} con un resultado medible" for n in range(1, 9)]
    ruta = tmp_path / "cv.txt"
    ruta.write_text(cv_ficticio.replace("- Informes en Power BI", "\n".join(vinetas)), encoding="utf-8")
    analizar(str(ruta))
    for entregable in "ABCDE":
        for vineta in vinetas:
            assert vineta in llm_simulado.prompt_de(entregable)


def test_section_fallback_keeps_every_bullet_and_certifications():
    # Reserva sin raw_text: tampoco recorta viñetas
    texto = fa._cv_to_text({
        "experience": [{"title": "Analista", "company": "Beta SA", "period": "2019 - 2022",
                        "description": [f"Tarea {n}" for n in range(1, 9)]}],
        "certifications": ["AWS Solutions Architect 2023"],
        "raw_text": "corto",
    })
    assert all(f"Tarea {n}" in texto for n in range(1, 9))
    assert "AWS Solutions Architect 2023" in texto


@pytest.mark.parametrize("entregable", ["A", "B", "C", "D", "E", "F"])
def test_prompts_contain_whole_offer(analizar, llm_simulado, cv_ficticio_txt, oferta_ficticia, entregable):
    relleno = "\n".join(f"Detalle {n} del puesto y del equipo" for n in range(150))
    analizar(cv_ficticio_txt, oferta=f"{oferta_ficticia}\n{relleno}\nFINAL-DE-LA-OFERTA")
    assert "FINAL-DE-LA-OFERTA" in llm_simulado.prompt_de(entregable)


def test_offer_summarised_by_llm_does_not_replace_original_text():
    # Con LLM, `description` es un resumen: el texto original debe llegar igualmente
    texto = fa._job_to_text({"title": "Analista", "description": "Resumen breve",
                             "raw_text": "Texto original de la oferta. " * 10 + "FINAL"})
    assert "FINAL" in texto


def test_checklist_prompt_contains_end_of_adapted_cv(analizar, llm_simulado, cv_ficticio_txt):
    cv_adaptado = _cv_largo(5000) + "\nFINAL-DEL-CV-ADAPTADO"
    llm_simulado.respuestas["D"] = cv_adaptado
    analizar(cv_ficticio_txt)
    assert "FINAL-DEL-CV-ADAPTADO" in llm_simulado.prompt_de("F")


def test_long_cv_is_cut_at_line_break_and_reported(analizar, llm_simulado, tmp_path, caplog):
    cv = _cv_largo(15000)
    ruta = tmp_path / "cv.txt"
    ruta.write_text(cv, encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        salida = analizar(str(ruta))

    enviado = llm_simulado.prompt_de("A").split("CV:\n", 1)[1].split("\n\nPreferencias", 1)[0]
    assert 11_000 < len(enviado) <= 12_000
    # Se corta entre líneas: la última que se envía está entera
    assert enviado.split("\n")[-1] in cv.split("\n")
    assert "12.000" in salida["estado"] and "CV" in salida["estado"]
    assert any("12000" in r.getMessage() for r in caplog.records)
    assert "Línea número" not in caplog.text  # el log no lleva contenido del CV


def test_cv_within_limit_is_not_reported_as_cut(analizar, llm_simulado, tmp_path):
    cv = _cv_largo(11_000)
    ruta = tmp_path / "cv.txt"
    ruta.write_text(cv, encoding="utf-8")
    salida = analizar(str(ruta))
    assert cv in llm_simulado.prompt_de("E")
    assert "12.000" not in salida["estado"]


def test_text_at_the_limit_is_untouched():
    texto = "a" * fa.MAX_TEXT_CHARS
    assert fa._cv_to_text({"raw_text": texto}) == texto


def test_long_offer_is_reported_as_cut(analizar, cv_ficticio_txt):
    estado = analizar(cv_ficticio_txt, oferta="Función del puesto\n" * 1000)["estado"]
    assert "12.000" in estado and "oferta" in estado and "CV" not in estado


def test_long_text_with_no_useful_line_break_is_still_sent(llm_simulado):
    # Un único salto al principio no debe dejar el CV en una línea
    CVFullAnalyzer().analyze({"raw_text": "Ana Ruiz\n" + "palabra " * 3000}, {"title": "Analista"})
    enviado = llm_simulado.prompt_de("A").split("CV:\n", 1)[1].split("\n\nPreferencias", 1)[0]
    assert 11_900 < len(enviado) <= 12_000


def test_pdf_raw_text_keeps_uppercase_lines(analizar, llm_simulado, crear_pdf, cv_ficticio):
    # La limpieza de PDF descarta líneas en mayúsculas de más de 5 palabras
    ruta = crear_pdf(cv_ficticio.splitlines() + ["Stack", "JAVA SQL AWS GCP DOCKER LINUX"])
    assert "JAVA SQL AWS GCP DOCKER LINUX" in CVParser().parse_cv(ruta, "pdf")["raw_text"]
    analizar(ruta)
    prompt = llm_simulado.prompt_de("D")
    for fragmento in FRAGMENTOS + ["JAVA SQL AWS GCP DOCKER LINUX"]:
        assert fragmento in prompt
