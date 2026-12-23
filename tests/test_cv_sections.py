"""Secciones que CVParser saca del texto: experiencia, skills, perfil y certificaciones."""

import time

import pytest
from docx import Document

from src.extractor.cv_parser import CVParser


@pytest.fixture
def estructurar():
    return CVParser()._structure_cv_content


@pytest.fixture(params=["txt", "pdf"])
def cv(request, cv_ficticio, cv_ficticio_txt, crear_pdf):
    """El CV ficticio leído desde los dos formatos con extracción propia"""
    ruta = cv_ficticio_txt if request.param == "txt" else crear_pdf(cv_ficticio.splitlines())
    return CVParser().parse_cv(ruta, request.param)


def _resumen(empleos):
    return [(e["title"], e["company"], e["period"], e["description"]) for e in empleos]


def test_experience(cv):
    assert _resumen(cv["experience"]) == [
        ("Ingeniera de datos", "Acme Datos SL", "Julio 2022 - Actual", [
            "Construí pipelines con Airflow y dbt",
            "Diseñé herramientas de trabajo interno",
            "Reduje un 40% el coste de proceso"]),
        ("Analista", "Beta SA", "Enero 2019 - Junio 2022", ["Informes en Power BI"]),
    ]


def test_skills(cv):
    skills = cv["skills"]["technical"] + cv["skills"]["other"]
    assert sorted(skills) == sorted(
        ["Python", "Go", "R", "C#", "scikit-learn", "CI/CD", "Kubernetes", "Docker", "React"])


def test_summary_certifications_and_education(cv):
    assert cv["summary"] == "Ingeniera con ocho cursos impartidos y foco en datos."
    assert cv["certifications"] == ["AWS Solutions Architect 2023"]
    assert len(cv["education"]) == 1
    assert cv["education"][0]["degree"] == "Grado en Matemáticas 2014 - 2018"
    assert cv["education"][0]["institution"] == "Universidad de Ejemplo"
    assert "location" not in cv["personal_info"]


def test_new_keys_exist_even_without_those_sections(estructurar):
    cv = estructurar("Ana Ruiz Soto")
    assert cv["summary"] == "" and cv["certifications"] == []


@pytest.mark.parametrize("periodo", [
    "Julio 2022 - Actual", "Sept. 2021 – Mar. 2023", "07/2022 - Actualidad", "2020 - 2022",
    "March 2020 - Present", "2020-actual", "06/2020-12/2023", "Enero, 2020 - Marzo, 2023",
    "Octubre 2021 – Actualidad", "2024/2025", "2022 / Actual", "julio de 2020 hasta la actualidad",
    "01/07/2020 - 30/06/2022", "MAYO 2019 — PRESENTE",
])
@pytest.mark.parametrize("plantilla", [
    "Analista\nBeta SA\n{}\n- Informes en Power BI",
    "{}\nAnalista\nBeta SA\n- Informes en Power BI",
    "Analista {}\nBeta SA\n- Informes en Power BI",
    "Analista | Beta SA | {}\n- Informes en Power BI",
    "Analista - Beta SA ({})\n- Informes en Power BI",
])
def test_period_formats_and_layouts(estructurar, periodo, plantilla):
    empleos = estructurar("Experiencia\n" + plantilla.format(periodo))["experience"]
    assert _resumen(empleos) == [("Analista", "Beta SA", periodo, ["Informes en Power BI"])]


@pytest.mark.parametrize("empleo", [
    "{t}\n{e}\n{f}\n{d}", "{f}\n{t}\n{e}\n{d}", "{t} {f}\n{e}\n{d}", "{t}\n{f}\n{e}\n{d}",
])
@pytest.mark.parametrize("marca", ["- ", "• ", ""])
def test_several_jobs_keep_their_own_lines(estructurar, empleo, marca):
    """También sin marca de viñeta: python-docx no la incluye en las listas de Word"""
    datos = [("Ingeniera de datos", "Acme Datos SL", "Julio 2022 - Actual", "Construí pipelines con Airflow."),
             ("Analista", "Beta SA", "Enero 2019 - Junio 2022", "Preparé informes para dirección."),
             ("Becaria", "Gamma SL", "2018 - 2019", "Di soporte al equipo de datos.")]
    texto = "\n".join(empleo.format(t=t, e=e, f=f, d=marca + d) for t, e, f, d in datos)
    empleos = estructurar("Experiencia laboral\n" + texto)["experience"]
    assert _resumen(empleos) == [(t, e, f, [d]) for t, e, f, d in datos]


def test_jobs_with_different_layouts_are_all_kept(estructurar):
    cv = estructurar("Experiencia\nAnalista | Beta SA | 2020 - 2022\n- Informes\n"
                     "Becaria - Gamma SL\n2018 - 2020\n- Apoyo\n"
                     "Auxiliar\nDelta SL\n2017 - 2018\n- Archivo")
    assert _resumen(cv["experience"]) == [
        ("Analista", "Beta SA", "2020 - 2022", ["Informes"]),
        ("Becaria", "Gamma SL", "2018 - 2020", ["Apoyo"]),
        ("Auxiliar", "Delta SL", "2017 - 2018", ["Archivo"]),
    ]


def test_experience_without_dates_is_kept(estructurar):
    cv = estructurar("Experiencia\nAnalista\nBeta SA\n- Informes")
    assert _resumen(cv["experience"]) == [("Analista", "Beta SA", "", ["Informes"])]


def test_wrapped_bullet_is_one_bullet(estructurar):
    cv = estructurar("Experiencia\nAnalista\nBeta SA\n2019 - 2022\n- Preparé informes para la\n"
                     "gestión de proyectos\n- Migración 2020 - 2021 a la nube\nBecaria\nGamma SL\n2018 - 2019")
    assert _resumen(cv["experience"]) == [
        ("Analista", "Beta SA", "2019 - 2022",
         ["Preparé informes para la gestión de proyectos", "Migración 2020 - 2021 a la nube"]),
        ("Becaria", "Gamma SL", "2018 - 2019", []),
    ]


@pytest.mark.parametrize("linea", [
    "Diseñé herramientas de trabajo interno", "- Diseñé herramientas de trabajo", "Trabajo en equipo",
    "Lideré proyectos de datos", "Workday y SAP", "Tools Engineer", "- Proyectos",
    "Gestión de proyectos internos", "Responsable de formación",
])
def test_sentences_are_not_section_headers(linea):
    assert CVParser()._detect_section(linea) is None


@pytest.mark.parametrize("linea, seccion", [
    ("EXPERIENCIA PROFESIONAL", "experience"), ("Work Experience:", "experience"),
    ("Trayectoria profesional", "experience"), ("Historial laboral", "experience"),
    ("Formación académica", "education"), ("EDUCACION", "education"),
    ("Habilidades y competencias", "skills"), ("Technical Skills", "skills"), ("Idiomas", "skills"),
    ("Proyectos personales", "projects"), ("Sobre mí", "summary"), ("PERFIL PROFESIONAL", "summary"),
    ("Professional Summary", "summary"), ("Certificaciones", "certifications"),
    ("Conocimientos técnicos", "skills"), ("Cursos y certificaciones", "certifications"),
])
def test_section_headers(linea, seccion):
    assert CVParser()._detect_section(linea) == seccion


def test_pdf_with_uppercase_headers(crear_pdf, cv_ficticio):
    titulos = {"Perfil profesional", "Experiencia laboral", "Habilidades", "Certificaciones", "Educación"}
    ruta = crear_pdf([li.upper() if li in titulos else li for li in cv_ficticio.splitlines()])
    cv = CVParser().parse_cv(ruta, "pdf")
    assert [e["title"] for e in cv["experience"]] == ["Ingeniera de datos", "Analista"]
    assert cv["summary"] == "Ingeniera con ocho cursos impartidos y foco en datos."


@pytest.mark.parametrize("linea, esperadas", [
    ("Python - SQL - Docker", ["Python", "SQL", "Docker"]),
    ("• Go; C | R", ["Go", "C", "R"]),
    ("Lenguajes: Python, C++, .NET, Node.js.", ["Python", "C++", ".NET", "Node.js"]),
    ("AWS (EC2, S3), CI/CD", ["AWS (EC2, S3)", "CI/CD"]),
    ("Inglés: C1", ["Inglés: C1"]),
    # "integrados" contiene "grado", pero no es una línea de formación
    ("Sistemas integrados, Linux", ["Sistemas integrados", "Linux"]),
    ("Grado en Matemáticas", []),
])
def test_skill_separators(estructurar, linea, esperadas):
    skills = estructurar(f"Habilidades\n{linea}")["skills"]
    assert sorted(skills["technical"] + skills["other"]) == sorted(esperadas)


@pytest.mark.parametrize("cabecera, ubicacion", [
    ("Valencia, España", "Valencia, España"),
    ("ana@example.com | 600 111 222 | Getafe, Madrid", "Getafe, Madrid"),
    ("ana@example.com · Valencia, España · 600 111 222", "Valencia, España"),
    ("Ubicación: Cuernavaca, Morelos", "Cuernavaca, Morelos"),
    ("Buenos Aires, Argentina", "Buenos Aires, Argentina"),
    ("Stack: React, Angular", None),
    ("React, Angular", None),
])
def test_location_in_header(estructurar, cabecera, ubicacion):
    cv = estructurar(f"Ana Ruiz Soto\n{cabecera}\nExperiencia\nAnalista\nBeta SA\n2019 - 2022")
    assert cv["personal_info"].get("location") == ubicacion


def test_location_is_not_taken_from_the_body(estructurar):
    cv = estructurar("Ana Ruiz Soto\nExperiencia\nAnalista\nBeta SA\n2019 - 2022\n"
                     "Stack: React, Angular\n- Clientes de Madrid, Sevilla")
    assert "location" not in cv["personal_info"]
    universidad = estructurar("Ana Ruiz Soto\nEducación\nGrado en Física 2014 - 2018\nUniversidad de Valencia")
    assert "location" not in universidad["personal_info"]
    en_contacto = estructurar("Ana Ruiz Soto\nExperiencia\nAnalista\n2019 - 2022\nContacto\nValencia, España")
    assert en_contacto["personal_info"]["location"] == "Valencia, España"


@pytest.mark.parametrize("linea, seccion", [
    # Los 19 títulos de la auditoría
    ("Experiencia previa", "experience"), ("Experiencia docente", "experience"),
    ("Experiencia internacional", "experience"), ("Experiencia en consultoría", "experience"),
    ("Experiencia Profesional en IT", "experience"), ("Experiencia (10 años)", "experience"),
    ("Áreas de experiencia", "experience"), ("experiencia laboral", "experience"),
    ("Formación universitaria", "education"), ("Formación continua", "education"),
    ("Estudios universitarios", "education"), ("Estudios realizados", "education"),
    ("Education & Training", "education"), ("Academic Background", "education"),
    ("Habilidades blandas", "skills"), ("Habilidades sociales", "skills"),
    ("Habilidades interpersonales", "skills"), ("Idiomas y nivel", "skills"),
    ("Side Projects", "projects"),
    # Otros con palabras que no están en ninguna lista
    ("EXPERIENCIA HOSTELERA", "experience"), ("Experiencia como docente", "experience"),
    ("Volunteer Experience", "experience"), ("Vida laboral", "experience"),
    ("Formación reglada y complementaria:", "education"), ("Educational Background", "education"),
    ("Habilidades de comunicación", "skills"), ("Competencias transversales", "skills"),
    ("Proyectos freelance", "projects"), ("Cursos realizados", "certifications"),
    ("Otra experiencia profesional", "experience"), ("Experiencia de campo", "experience"),
    ("Teaching experience", "experience"), ("experiencia en ventas", "experience"),
    ("Situación laboral", "experience"), ("Academic qualifications", "education"),
    ("Computer skills", "skills"), ("Nivel de idiomas", "skills"), ("Técnicas", "skills"),
    ("Premios y logros", "projects"), ("Open source projects", "projects"),
])
def test_headers_with_unlisted_words(linea, seccion):
    assert CVParser()._detect_section(linea) == seccion


@pytest.mark.parametrize("linea", [
    "Formación de nuevos empleados", "Formación a usuarios finales", "Proyectos de migración a Azure",
    "Experiencia con React", "Experiencia liderando equipos", "Experiencia docente demostrada.",
    "Experiencia en banca y", "Experience Designer", "Customer Experience", "Education Manager",
    "Idiomas: Inglés C1", "Idiomas Inglés, Francés", "Experiencia de usuario",
    "Managed projects", "Leading projects",
])
def test_phrases_that_start_like_a_header(linea):
    assert CVParser()._detect_section(linea) is None


CV_TITULOS_LIBRES = """Ana Ruiz Soto
ana@example.com
Experiencia previa
Analista
Beta SA
2019 - 2022
- Preparé informes en Power BI
- Formación continua del equipo de soporte
Experiencia internacional
Becaria
Gamma SL
2018 - 2019
- Di soporte al equipo de datos
Formación universitaria
Grado en Matemáticas 2014 - 2018
Universidad de Ejemplo
Formación Profesional Informática 2012 - 2014
Centro de Ejemplo
Habilidades técnicas
Python, SQL
Habilidades sociales
Trabajo en equipo
"""


def test_cv_with_free_headers_keeps_every_section(tmp_path):
    ruta = tmp_path / "cv.txt"
    ruta.write_text(CV_TITULOS_LIBRES, encoding="utf-8")
    cv = CVParser().parse_cv(str(ruta), "txt")
    assert [(e["title"], e["company"], e["period"]) for e in cv["experience"]] == [
        ("Analista", "Beta SA", "2019 - 2022"), ("Becaria", "Gamma SL", "2018 - 2019")]
    # Una titulación que empieza como un título de sección no se pierde
    assert [e["degree"] for e in cv["education"]] == [
        "Grado en Matemáticas 2014 - 2018", "Formación Profesional Informática 2012 - 2014"]
    assert {"Python", "SQL", "Trabajo en equipo"} <= set(cv["skills"]["technical"] + cv["skills"]["other"])


def test_docx_from_the_cli_keeps_experience_and_education(tmp_path):
    """Los pasos de `main.py --cli`: leer, adaptar y exportar"""
    from src.generator.cv_adapter import CVAdapter

    entrada, salida = tmp_path / "cv.txt", tmp_path / "cv.docx"
    entrada.write_text(CV_TITULOS_LIBRES, encoding="utf-8")
    adaptador = CVAdapter()
    cv = CVParser().parse_cv(str(entrada), "txt")
    adaptado = adaptador.adapt_cv(cv, {"title": "Analista", "must_have": ["sql"], "nice_to_have": []},
                                  {"matches": [], "missing_requirements": [], "coverage_percentage": 0.0})
    adaptador.export_to_docx(adaptado, str(salida))
    texto = "\n".join(p.text for p in Document(str(salida)).paragraphs)
    for esperado in ("Beta SA", "Gamma SL", "Grado en Matemáticas"):
        assert esperado in texto


def test_lowercase_header_needs_a_blank_line_before(estructurar):
    # Sin línea en blanco, "experiencia en ventas" es la continuación de una frase
    trabajo = "\nanalista\nbeta sa\n2019 - 2022\n- informes"
    titulo = estructurar("ana ruiz soto\n\nexperiencia en ventas" + trabajo)
    assert [e["company"] for e in titulo["experience"]] == ["beta sa"]
    frase = estructurar("Perfil\nComercial con amplia\nexperiencia en ventas\nHabilidades\nExcel")
    assert frase["summary"] == "Comercial con amplia experiencia en ventas"


def test_wrapped_line_is_not_a_header(estructurar):
    cv = estructurar("Experiencia\nAnalista\nBeta SA\n2019 - 2022\n- Responsable de la\n"
                     "formación académica\n- Informes\nBecaria\nGamma SL\n2018 - 2019\n- Apoyo")
    assert [e["company"] for e in cv["experience"]] == ["Beta SA", "Gamma SL"]
    assert cv["education"] == []


@pytest.mark.parametrize("linea", [
    "Analista{}Beta SA", "Analista |{}Beta SA", "{}", "Ana{}|{}Madrid, España", "x{}-{}y",
])
@pytest.mark.parametrize("espacio", [" ", "\t", "\u00a0"])
@pytest.mark.parametrize("seccion", ["", "Experiencia\n", "Educación\n", "Habilidades\n"])
def test_long_runs_of_spaces_do_not_block(estructurar, linea, espacio, seccion):
    texto = seccion + linea.replace("{}", espacio * 100_000) + "\n2019 - 2022\n- Informes"
    inicio = time.perf_counter()
    cv = estructurar(texto)
    assert time.perf_counter() - inicio < 1
    assert cv["raw_text"] == texto


@pytest.mark.parametrize("formato", ["txt", "pdf"])
def test_long_runs_of_spaces_in_a_file(tmp_path, monkeypatch, cv_ficticio, formato):
    texto = cv_ficticio.replace("Acme Datos SL", "Acme" + " " * 100_000 + "Datos SL")
    ruta = tmp_path / f"cv.{formato}"
    ruta.write_text(texto, encoding="utf-8")
    parser = CVParser()
    monkeypatch.setattr(parser, "_extract_pdf_text", lambda _: texto)
    inicio = time.perf_counter()
    cv = parser.parse_cv(str(ruta), formato)
    assert time.perf_counter() - inicio < 1
    assert cv["raw_text"] == texto  # lo que recibe el LLM no se toca
    assert cv["experience"][0]["company"] == "Acme Datos SL"


def test_tab_still_separates_header_data(estructurar):
    cv = estructurar("Ana Ruiz Soto\nana@example.com \t  Valencia, España\nExperiencia\nAnalista")
    assert cv["personal_info"]["location"] == "Valencia, España"
