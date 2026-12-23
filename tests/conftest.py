"""Fixtures compartidas: CV ficticio, LLM simulado y fábricas de archivos de prueba.

Nada de esto usa la red ni un LLM real, y todas las personas son inventadas.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from config import prompts
from config.settings import settings

CV_FICTICIO = """Curriculum Vitae
Ana Ruiz Soto
ana@example.com · 600 111 222
Perfil profesional
Ingeniera con ocho cursos impartidos y foco en datos.

Experiencia laboral
Ingeniera de datos
Acme Datos SL
Julio 2022 - Actual
- Construí pipelines con Airflow y dbt
- Diseñé herramientas de trabajo interno
- Reduje un 40% el coste de proceso
Analista
Beta SA
Enero 2019 - Junio 2022
- Informes en Power BI

Habilidades
Python, Go, R, C#, scikit-learn, CI/CD, Kubernetes, Docker, React

Certificaciones
AWS Solutions Architect 2023

Educación
Grado en Matemáticas 2014 - 2018
Universidad de Ejemplo
"""

OFERTA_FICTICIA = """Ingeniero de Datos
Ubicación: Madrid
Salario: 45.000 - 55.000 €

Requisitos imprescindibles:
- Experiencia en Python y SQL
- Conocimientos de Airflow

Requisitos deseables:
- Docker
"""

CV_REESCRITO = (
    "Ana Ruiz Soto\nana@example.com\n\nPERFIL PROFESIONAL\nIngeniera de datos.\n\n"
    "EXPERIENCIA PROFESIONAL\nIngeniera de datos | Acme Datos SL | Julio 2022 - Actual\n"
    "- Construí pipelines con Airflow y dbt\n- Reduje un 40% el coste de proceso\n\n"
    "HABILIDADES\nPython, Go, R, C#\n\nEDUCACIÓN\nGrado en Matemáticas\nFINAL-DEL-CV-ADAPTADO"
)


class LLMSimulado:
    """Sustituye a `lmstudio_client`: guarda los prompts y devuelve lo que se configure.

    `respuestas` tiene una entrada por entregable ("A" a "F") y otra, "insights", para la
    extracción de logros y stack. Con None simula que esa llamada falla; si el valor es una
    excepción, la lanza.
    """

    _INICIOS = {
        clave: plantilla.split("{", 1)[0]
        for clave, plantilla in {
            "A": prompts.DIAGNOSIS_PROMPT,
            "B": prompts.KEYWORDS_PROMPT,
            "C": prompts.CHANGES_PROMPT,
            "D": prompts.CV_REWRITE_PROMPT,
            "E": prompts.VARIANTS_PROMPT,
            "F": prompts.ATS_CHECKLIST_PROMPT,
            "insights": prompts.EXTRACT_CV_INSIGHTS_PROMPT,
        }.items()
    }

    def __init__(self):
        self.available = True
        self.model = "modelo-simulado"
        self.prompts = []  # [(clave, prompt), ...] en orden de llegada
        self.ofertas = []  # textos recibidos por extract_job_info
        self.respuestas = {
            "A": json.dumps({
                "resumen_oferta": "Resumen de la IA", "score": 72, "razon_score": "Encaja",
                "fortalezas": [{"fortaleza": "Airflow", "cita_cv": "pipelines con Airflow"}],
                "gaps": [{"gap": "SQL", "impacto": "medio"}],
            }),
            "B": json.dumps({"keywords": [{
                "keyword": "Airflow", "categoria": "herramienta", "estado": "presente",
                "ubicacion_cv": "Experiencia", "sugerencia": "Ya presente"}]}),
            "C": json.dumps({"cambios": [{
                "prioridad": "alto", "seccion": "Perfil", "que_cambiar": "Cambio de la IA",
                "ejemplo": "Ejemplo", "impacto": "Impacto"}]}),
            "D": CV_REESCRITO,
            "E": json.dumps({
                "ats_first": {"resumen": "Resumen ATS de la IA", "skills": "Python"},
                "recruiter_first": {"resumen": "Resumen humano de la IA", "skills": "Python"}}),
            "F": json.dumps({"checklist": [
                {"punto": "Punto de la IA", "estado": "ok", "detalle": "Correcto"}]}),
            "insights": json.dumps({"logros": ["Reduje un 40%"], "stack": ["Python"]}),
        }

    @property
    def llamadas(self) -> int:
        """Total de llamadas recibidas, de análisis o de extracción de la oferta"""
        return len(self.prompts) + len(self.ofertas)

    def prompt_de(self, clave: str) -> str:
        """Único prompt recibido para ese entregable"""
        recibidos = [prompt for c, prompt in self.prompts if c == clave]
        assert len(recibidos) == 1, f"{clave}: {len(recibidos)} llamadas"
        return recibidos[0]

    def claves(self) -> list:
        return [clave for clave, _ in self.prompts]

    def fallar(self, *claves: str) -> None:
        for clave in claves or list(self.respuestas):
            self.respuestas[clave] = None

    def chat_completion(self, prompt, system_message=None, temperature=0.1, max_tokens=2000):
        clave = next(c for c, inicio in self._INICIOS.items() if prompt.startswith(inicio))
        self.prompts.append((clave, prompt))
        respuesta = self.respuestas[clave]
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta

    def extract_job_info(self, job_text):
        self.ofertas.append(job_text)
        return None  # JobParser pasa a la extracción por reglas


@pytest.fixture
def cv_ficticio() -> str:
    return CV_FICTICIO


@pytest.fixture
def cv_ficticio_txt(tmp_path) -> str:
    ruta = tmp_path / "cv_ficticio.txt"
    ruta.write_text(CV_FICTICIO, encoding="utf-8")
    return str(ruta)


@pytest.fixture
def oferta_ficticia() -> str:
    return OFERTA_FICTICIA


@pytest.fixture
def llm_simulado(monkeypatch) -> LLMSimulado:
    """LLM simulado, conectado al analizador y al parser de ofertas"""
    from src.extractor import job_parser
    from src.generator import cv_full_analyzer as fa

    llm = LLMSimulado()
    monkeypatch.setattr(settings, "use_lmstudio", True)
    monkeypatch.setattr(fa, "lmstudio_client", llm)
    monkeypatch.setattr(job_parser, "lmstudio_client", llm)
    return llm


@pytest.fixture(scope="session")
def app_jobfit():
    from interface.gradio_app import JobFitApp
    return JobFitApp()


@pytest.fixture
def analizar(app_jobfit, llm_simulado):
    """Ejecuta `analyze_full_cv` como la web y devuelve las salidas por nombre"""
    nombres = ("A", "B", "C", "D", "E", "F", "txt", "docx", "estado")

    def _analizar(ruta_cv, oferta=OFERTA_FICTICIA, url=""):
        salida = app_jobfit.analyze_full_cv(
            ruta_cv, url, oferta, "ES", "2 páginas", "", "", "")
        assert len(salida) == len(nombres)
        return dict(zip(nombres, salida))

    return _analizar


@pytest.fixture
def crear_pdf(tmp_path):
    """Escribe a mano un PDF mínimo de una página, con una línea de texto por elemento"""

    def _crear(lineas, nombre="cv.pdf") -> str:
        ordenes = []
        for i, linea in enumerate(lineas):
            texto = linea.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
            ordenes.append(f"BT /F1 10 Tf 50 {800 - 14 * i} Td ({texto}) Tj ET")
        flujo = "\n".join(ordenes).encode("cp1252")
        objetos = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 5 0 R "
            b"/Resources << /Font << /F1 4 0 R >> >> >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            b"<< /Length %d >>\nstream\n%s\nendstream" % (len(flujo), flujo),
        ]
        pdf, posiciones = b"%PDF-1.4\n", []
        for numero, objeto in enumerate(objetos, start=1):
            posiciones.append(len(pdf))
            pdf += b"%d 0 obj\n%s\nendobj\n" % (numero, objeto)
        inicio_xref = len(pdf)
        pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objetos) + 1)
        pdf += b"".join(b"%010d 00000 n \n" % posicion for posicion in posiciones)
        pdf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (
            len(objetos) + 1, inicio_xref)
        ruta = tmp_path / nombre
        ruta.write_bytes(pdf)
        return str(ruta)

    return _crear
