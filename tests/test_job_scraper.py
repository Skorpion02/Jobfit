"""El texto de una oferta leída por URL conserva líneas, viñetas y símbolos."""

from types import SimpleNamespace

import pytest

from config.settings import settings
from src.extractor.job_parser import JobParser
from src.scraper import linkedin_job_scraper
from src.scraper.job_scraper import JobScraper

METODOS = ["scrape_job_offer", "scrape_any_job_offer"]  # web y CLI
# LinkedIn tiene su propio lector: con y sin el contenedor de la descripción
LINKEDIN = {"linkedin": "jobs-description__content", "linkedin_general": "otro"}
RELLENO = "<p>Somos una empresa ficticia que busca ampliar su equipo de datos en remoto.</p>" * 2


@pytest.fixture(params=[*METODOS, *LINKEDIN])
def leer(request, monkeypatch):
    """Lee un HTML como si viniera de una URL, sin red, con cada método de lectura"""
    def _leer(cuerpo: str) -> str:
        scraper = JobScraper()
        if request.param in LINKEDIN:
            # El lector general exige más de 200 caracteres
            html = (f"<html><body><main><p>{'Texto de la página. ' * 12}</p>"
                    f"<div class='{LINKEDIN[request.param]}'>{cuerpo}</div></main></body></html>")
            monkeypatch.setattr(linkedin_job_scraper, "fetch_about_html", lambda job_id: html)
            # Si fallara, pasaría al lector genérico, que pide la página a la red
            monkeypatch.setattr(scraper.session, "get", lambda url, **kw: pytest.fail("ha usado la red"))
            return scraper.scrape_job_offer("https://www.linkedin.com/jobs/view/123")
        html = f"<html><body><div class='job-description'>{cuerpo}</div></body></html>"
        respuesta = SimpleNamespace(text=html, raise_for_status=lambda: None)
        monkeypatch.setattr(scraper.session, "get", lambda url, **kw: respuesta)
        return getattr(scraper, request.param)("https://empleo.example.com/oferta/1")
    return _leer


def test_inline_tags_do_not_split_the_line(leer):
    texto = leer(RELLENO + "<ul><li>Experiencia en <strong>Python</strong> y SQL</li></ul>")
    assert "- Experiencia en Python y SQL" in texto.split("\n")


def test_block_tags_do_not_join_words(leer):
    texto = leer(RELLENO + "<ul><li>Python</li><li>SQL</li><li>Docker</li></ul>"
                 "<h2>Oferta</h2><div>Madrid</div>Remoto<br>Jornada completa"
                 "<table><tr><td>Contrato</td><td>Indefinido</td></tr></table>")
    lineas = texto.split("\n")
    for linea in ("- Python", "- SQL", "- Docker", "Oferta", "Madrid", "Remoto",
                  "Jornada completa", "Contrato Indefinido"):
        assert linea in lineas


def test_less_common_block_tags_do_not_join_words(leer):
    texto = leer(RELLENO + "<details><summary>Requisitos</summary>Python</details>"
                 "<table><caption>Condiciones</caption><tr><td>Remoto</td></tr></table>")
    lineas = texto.split("\n")
    for linea in ("Requisitos", "Python", "Condiciones", "Remoto"):
        assert linea in lineas


def test_symbols_are_kept(leer):
    requisitos = "C++, C# y CI/CD con 5+ años por 45.000 € al año (100%) & más"
    assert requisitos in leer(RELLENO + f"<p>{requisitos.replace('&', '&amp;')}</p>").split("\n")


def test_nested_markup_gives_one_bullet_per_item(leer):
    texto = leer(RELLENO + """
        <ul>
          <li><p>Python
              avanzado</p></li>
          <li>Nube:<ul><li><span>AWS</span></li><li>• GCP</li></ul></li>
          <li></li>
        </ul>""")
    vinetas = [linea for linea in texto.split("\n") if linea.startswith("-")]
    assert vinetas == ["- Python avanzado", "- Nube:", "- AWS", "- GCP"]


def test_code_and_comments_are_not_text(leer):
    texto = leer(RELLENO + "<script>var x = 1;</script><style>.a{}</style><!-- oculto --><p>Fin</p>")
    assert "var x" not in texto and ".a{}" not in texto and "oculto" not in texto
    assert texto.endswith("Fin")


def test_blank_lines_and_spaces_are_collapsed(leer):
    texto = leer(RELLENO + "<p>Uno&nbsp;&nbsp;  dos</p><br><br><br><br><p>Tres</p>")
    assert "Uno dos" in texto
    assert "\n\n\n" not in texto and "  " not in texto


@pytest.mark.parametrize("leer", METODOS, indirect=True)
def test_length_limit(leer):
    assert len(leer("<p>Texto de la oferta de empleo</p>" * 1000)) <= 10_003


OFERTA_HTML = """
<h1>Ingeniero de Datos</h1>
<p>Salario: <b>45.000 €</b> - <b>55.000 €</b> brutos</p>
<h2>Requisitos imprescindibles</h2>
<ul><li>5+ años con <strong>Python</strong> y SQL</li><li>C++ o C#</li><li>CI/CD con GitLab</li></ul>
<h2>Requisitos deseables</h2>
<ul><li>Docker y <em>Kubernetes</em></li></ul>
<h2>Qué ofrecemos</h2>
<ul><li>Seguro médico privado</li></ul>
"""

OFERTA_PEGADA = """Ingeniero de Datos
Salario: 45.000 € - 55.000 € brutos

Requisitos imprescindibles
- 5+ años con Python y SQL
- C++ o C#
- CI/CD con GitLab

Requisitos deseables
- Docker y Kubernetes

Qué ofrecemos
- Seguro médico privado
"""


def test_same_offer_in_html_and_pasted_gives_same_data(leer, monkeypatch):
    monkeypatch.setattr(settings, "use_lmstudio", False)
    desde_html = JobParser().extract_job_data(leer(OFERTA_HTML))
    pegada = JobParser().extract_job_data(OFERTA_PEGADA)
    for campo in ("must_have", "nice_to_have", "salary_range"):
        assert desde_html[campo] == pegada[campo]
    # Y no son iguales por estar vacíos
    assert {"python", "sql", "c++", "c#", "ci/cd"} <= set(desde_html["must_have"])
    assert "docker" in desde_html["nice_to_have"]
    assert desde_html["salary_range"] == "45k-55k€"


def test_linkedin_card_fields_do_not_join_words(monkeypatch):
    html = """<html><body>
        <h1 class="top-card-layout__title">Ingeniera <span>de</span> Datos</h1>
        <div class="jobs-unified-top-card__company-name"><a>Acme <b>Datos</b> SL</a></div>
        <span class="jobs-unified-top-card__bullet">Madrid,<!-- --> <span>España</span></span>
        <div class="jobs-description__content"><p>Buscamos <b>perfil</b> senior para el equipo de datos de Acme.</p></div>
        <ul><li class="job-criteria__text">Mínimo <b>5</b> años</li></ul></body></html>"""
    monkeypatch.setattr(linkedin_job_scraper, "fetch_about_html", lambda job_id: html)
    texto = JobScraper().scrape_job_offer("https://www.linkedin.com/jobs/view/123")
    for linea in ("Título: Ingeniera de Datos", "Empresa: Acme Datos SL", "Ubicación: Madrid, España",
                  "Buscamos perfil senior para el equipo de datos de Acme.", "Experience: Mínimo 5 años"):
        assert linea in texto.split("\n")
