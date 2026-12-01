"""Tests de la extracción por reglas de JobParser (modo sin LM Studio)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from config.settings import settings
from src.extractor.job_parser import JobParser


@pytest.fixture(autouse=True)
def rules_only(monkeypatch):
    """Fuerza el modo por reglas aunque LM Studio esté abierto en la máquina."""
    monkeypatch.setattr(settings, "use_lmstudio", False)


@pytest.fixture
def parser():
    return JobParser()


SENIOR_PYTHON = """
Desarrollador Python Senior
Empresa: TechCorp
Ubicación: Madrid
Banda salarial: 45.000€ - 55.000€ brutos/año

Funciones:
• Diseñar APIs REST

Requisitos imprescindibles:
• Python 3.8+
• Django o Flask
• Base de datos (PostgreSQL, MySQL)
• Git y GitHub

Requisitos deseables:
• Docker
• AWS o Azure
• React
• Experiencia con APIs REST

Qué ofrecemos:
• Seguro médico privado
"""

MID_DATA = """
Data Scientist (Mid)
Empresa: DataCorp
Ubicación: Madrid, híbrido
Salario: 40.000 - 50.000 EUR

Requisitos imprescindibles:
- 3 años de experiencia con Python y pandas
- Machine learning con scikit-learn
- SQL avanzado
- Power BI

Requisitos deseables:
- Docker
"""


def lower(items):
    return [item.lower() for item in items]


class TestRulesExtraction:
    def test_uses_rules_source(self, parser):
        assert parser.extract_job_data(SENIOR_PYTHON)["source"] == "rules"

    def test_basic_fields(self, parser):
        data = parser.extract_job_data(SENIOR_PYTHON)
        assert data["title"] == "Desarrollador Python Senior"
        assert data["seniority"] == "senior"
        assert data["location"] == "Madrid"
        assert data["salary_range"] == "45k-55k€"

    def test_must_and_nice_follow_sections(self, parser):
        data = parser.extract_job_data(SENIOR_PYTHON)
        must, nice = lower(data["must_have"]), lower(data["nice_to_have"])
        for tech in ("python", "postgresql", "git"):
            assert tech in must
        for tech in ("docker", "react"):
            assert tech in nice
            assert tech not in must
        # Las viñetas se conservan como requisitos
        assert "django o flask" in must

    def test_offer_section_is_not_a_requirement(self, parser):
        data = parser.extract_job_data(SENIOR_PYTHON)
        everything = lower(data["must_have"] + data["nice_to_have"])
        assert not any("seguro médico" in item for item in everything)

    def test_mid_offer(self, parser):
        data = parser.extract_job_data(MID_DATA)
        assert data["title"] == "Data Scientist"
        # "SQL avanzado" no debe convertir la oferta en senior
        assert data["seniority"] == "mid"
        assert data["salary_range"] == "40k-50k€"
        assert data["years_experience"] == "3"
        must = lower(data["must_have"])
        for tech in ("python", "pandas", "scikit-learn", "sql", "power bi"):
            assert tech in must
        assert lower(data["nice_to_have"]) == ["docker"]

    def test_no_duplicates(self, parser):
        data = parser.extract_job_data(MID_DATA)
        everything = lower(data["must_have"] + data["nice_to_have"])
        assert len(everything) == len(set(everything))


class TestSeniority:
    @pytest.mark.parametrize("text, expected", [
        ("Data Scientist (Mid)\nRequisitos: Python", "mid"),
        ("Analista de Datos Semi Senior\nRequisitos: SQL", "mid"),
        ("Junior Backend Developer\nRequisitos: Go", "junior"),
        ("Senior Data Engineer\nRequirements: Spark", "senior"),
        ("Data Analyst\nRequisitos: SQL avanzado, Excel avanzado", None),
    ])
    def test_seniority(self, parser, text, expected):
        assert parser.extract_job_data(text)["seniority"] == expected


class TestSalary:
    @pytest.mark.parametrize("text, expected", [
        ("Salario: 40.000 - 50.000 EUR", "40k-50k€"),
        ("Banda salarial: 45.000€ - 55.000€ brutos/año", "45k-55k€"),
        ("Salary: 60k-75k", "60k-75k"),  # sin moneda en la oferta: no se inventa
        ("Salary: $90,000 - $110,000", "90k-110k$"),
        ("Sueldo: 30.000 €", "30k€"),
        ("Experiencia de 3 - 5 años", None),
        ("Sin información económica", None),
    ])
    def test_salary(self, parser, text, expected):
        assert parser._extract_salary(text) == expected


class TestTitleAndTechs:
    def test_title_from_single_paragraph(self, parser):
        text = ("Data Scientist (Mid) en Madrid. Requisitos: Python, pandas, "
                "scikit-learn, SQL, Power BI. Deseable: Docker.")
        data = parser.extract_job_data(text)
        assert data["title"] == "Data Scientist"
        assert "docker" in lower(data["nice_to_have"])

    def test_title_keeps_original_case(self, parser):
        text = "Analista de Datos Semi Senior\nUbicación: Valencia\nRequisitos: SQL"
        assert parser.extract_job_data(text)["title"] == "Analista de Datos Semi Senior"

    def test_short_tech_is_whole_word(self, parser):
        text = "Junior Backend Developer\nTrabajarás con Google Cloud.\nRequisitos: Go, SQL, Git"
        must = lower(parser.extract_job_data(text)["must_have"])
        assert "go" in must
        # "go" dentro de "google" no cuenta: solo debe aparecer una vez
        assert must.count("go") == 1

    def test_empty_text(self, parser):
        data = parser.extract_job_data("")
        assert data["must_have"] == [] and data["nice_to_have"] == []
