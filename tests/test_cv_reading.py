"""Lectura del archivo del CV: si no se puede leer, se dice y no se sigue."""

import logging

import pytest
from docx import Document

import src.extractor.cv_parser as cv_parser
from src.extractor.cv_parser import CVParser


def _escribir(tmp_path, nombre, datos: bytes) -> str:
    ruta = tmp_path / nombre
    ruta.write_bytes(datos)
    return str(ruta)


def _docx_corto(tmp_path) -> str:
    doc = Document()
    doc.add_paragraph("Ana Ruiz")
    ruta = tmp_path / "corto.docx"
    doc.save(ruta)
    return str(ruta)


# nombre del caso -> (función que crea el archivo, texto que debe orientar al usuario)
CASOS_DE_ERROR = {
    "pdf_corrupto": (lambda tmp, pdf: _escribir(tmp, "cv.pdf", b"%PDF-1.4\nbasura\n%%EOF"), "dañado"),
    "pdf_vacio": (lambda tmp, pdf: _escribir(tmp, "cv.pdf", b""), "dañado"),
    "pdf_sin_texto": (lambda tmp, pdf: pdf([]), "escaneado"),
    "docx_corrupto": (lambda tmp, pdf: _escribir(tmp, "cv.docx", b"no es un docx"), "dañado"),
    "docx_casi_vacio": (lambda tmp, pdf: _docx_corto(tmp), "texto"),
    "doc_antiguo": (lambda tmp, pdf: _escribir(tmp, "cv.doc", b"\xd0\xcf\x11\xe0" * 200), "DOCX o PDF"),
    "txt_vacio": (lambda tmp, pdf: _escribir(tmp, "cv.txt", b""), "texto"),
    "txt_solo_espacios": (lambda tmp, pdf: _escribir(tmp, "cv.txt", b"a \n" * 60 + b" " * 500), "texto"),
    "txt_binario": (lambda tmp, pdf: _escribir(tmp, "cv.txt", bytes(range(256)) * 4), "texto"),
    "formato_no_soportado": (lambda tmp, pdf: _escribir(tmp, "cv.odt", b"x" * 500), "PDF, DOCX o TXT"),
}


@pytest.mark.parametrize("caso", CASOS_DE_ERROR)
def test_unreadable_cv_stops_before_the_llm(analizar, llm_simulado, tmp_path, crear_pdf, caso):
    crear, pista = CASOS_DE_ERROR[caso]
    salida = analizar(crear(tmp_path, crear_pdf))

    assert salida["estado"].startswith("❌")
    assert pista in salida["estado"]
    assert "Traceback" not in salida["estado"] and "```" not in salida["estado"]
    assert salida["A"] == salida["estado"]
    assert salida["txt"] is None and salida["docx"] is None
    # Ni análisis ni extracción de la oferta
    assert llm_simulado.llamadas == 0


@pytest.mark.parametrize("caso", CASOS_DE_ERROR)
def test_parser_raises_cv_read_error(tmp_path, crear_pdf, caso):
    crear, pista = CASOS_DE_ERROR[caso]
    ruta = crear(tmp_path, crear_pdf)
    with pytest.raises(cv_parser.CVReadError, match=pista) as error:
        CVParser().parse_cv(ruta, ruta.rsplit(".", 1)[1])
    assert isinstance(error.value, ValueError)


def test_txt_that_cannot_be_opened(analizar, llm_simulado, tmp_path):
    salida = analizar(str(tmp_path / "no_existe.txt"))
    assert "No se ha podido abrir" in salida["estado"]
    assert str(tmp_path) not in salida["estado"]
    assert llm_simulado.llamadas == 0


def test_txt_in_cp1252(analizar, llm_simulado, tmp_path, cv_ficticio):
    texto = cv_ficticio + "Año de compañía en España"
    ruta = _escribir(tmp_path, "cv.txt", texto.encode("cp1252"))
    analizar(ruta)
    assert "Año de compañía en España" in llm_simulado.prompt_de("D")


@pytest.mark.parametrize("codificacion", ["utf-8", "utf-8-sig", "utf-16"])
def test_txt_in_other_encodings(tmp_path, cv_ficticio, codificacion):
    ruta = _escribir(tmp_path, "cv.txt", cv_ficticio.replace("\n", "\r\n").encode(codificacion))
    assert CVParser().parse_cv(ruta, "txt")["raw_text"] == cv_ficticio


def test_docx_with_experience_in_a_table(analizar, llm_simulado, tmp_path):
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "Ana Ruiz Soto - ana@example.com"
    doc.add_paragraph("Experiencia laboral")
    tabla = doc.add_table(rows=3, cols=2)
    titulo = tabla.cell(0, 0).merge(tabla.cell(0, 1))
    titulo.text = "Trayectoria en datos"
    tabla.cell(1, 0).text = "Ingeniera de datos en Acme Datos SL"
    tabla.cell(1, 1).text = "Construí pipelines con Airflow y dbt para todo el equipo"
    lateral = tabla.cell(1, 0).merge(tabla.cell(2, 0))
    interior = tabla.cell(2, 1).add_table(rows=1, cols=1)
    interior.cell(0, 0).text = "Detalle en una tabla anidada"
    doc.add_paragraph("Educación")
    doc.add_paragraph("Grado en Matemáticas 2014 - 2018")
    ruta = tmp_path / "cv.docx"
    doc.save(ruta)

    analizar(str(ruta))
    prompt = llm_simulado.prompt_de("D")
    esperado = ["Ana Ruiz Soto - ana@example.com", "Experiencia laboral", "Trayectoria en datos",
                "Ingeniera de datos en Acme Datos SL", "Construí pipelines con Airflow",
                "Detalle en una tabla anidada", "Grado en Matemáticas 2014 - 2018"]
    posiciones = [prompt.find(texto) for texto in esperado]
    assert -1 not in posiciones
    assert posiciones == sorted(posiciones), "el orden del documento se conserva"
    # Las celdas combinadas, en horizontal y en vertical, salen una sola vez
    assert prompt.count("Trayectoria en datos") == 1
    assert prompt.count(lateral.text.strip()) == 1


def test_error_details_go_to_the_log_without_cv_content(analizar, monkeypatch, app_jobfit,
                                                        cv_ficticio_txt, caplog):
    mensaje = "dato privado del CV"  # aparte: la traza muestra la línea del raise

    def fallo(*args, **kwargs):
        raise KeyError(mensaje)

    monkeypatch.setattr(app_jobfit.full_analyzer, "analyze", fallo)
    with caplog.at_level(logging.DEBUG):
        salida = analizar(cv_ficticio_txt)
    assert salida["estado"].startswith("❌")
    assert "Traceback" not in salida["estado"] and "dato privado" not in salida["estado"]
    registro = "\n".join(
        logging.Formatter().format(r) for r in caplog.records if r.levelno >= logging.ERROR)
    assert "Traceback" in registro and "KeyError" in registro and "analyze_full_cv" in registro
    assert "dato privado" not in registro


def test_web_lets_old_doc_reach_the_explanation(app_jobfit):
    # Si Gradio rechaza el .doc al subirlo, el usuario no llega a ver cómo convertirlo
    import gradio as gr

    subidas = [b for b in app_jobfit.create_interface().blocks.values()
               if isinstance(b, gr.File) and b.file_types]
    assert subidas and all(".doc" in b.file_types for b in subidas)
