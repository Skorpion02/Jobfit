"""Flujo completo sin LLM: oferta -> requisitos -> matching semántico con el CV."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from config.settings import settings
from src.extractor.job_parser import JobParser
from src.matcher.semantic_matcher import SemanticMatcher


JOB_TEXT = """
Desarrollador Python Senior
Empresa: TechCorp
Ubicación: Madrid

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
"""

CV_TEXT = """
Juan Pérez
Desarrollador Python con 5 años de experiencia

Experiencia:
- Desarrollo web con Python y Django durante 3 años
- Bases de datos PostgreSQL y MySQL
- Control de versiones con Git y GitHub
- Deployment con Docker
- APIs REST
- Conocimientos en AWS

Educación:
- Ingeniería Informática
- Certificación AWS
"""


@pytest.fixture(scope="module")
def job_data():
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(settings, "use_lmstudio", False)
        return JobParser().extract_job_data(JOB_TEXT)


@pytest.fixture(scope="module")
def match_result(job_data):
    requirements = job_data["must_have"] + job_data["nice_to_have"]
    return SemanticMatcher().match_requirements_to_cv(requirements, CV_TEXT)


def test_parser_returns_top_level_requirements(job_data):
    # El parser devuelve must_have / nice_to_have en el primer nivel (no bajo 'requirements')
    assert job_data["source"] == "rules"
    assert job_data["must_have"], "debe haber requisitos obligatorios"
    assert job_data["nice_to_have"], "debe haber requisitos deseables"


def test_every_requirement_is_classified(job_data, match_result):
    requirements = job_data["must_have"] + job_data["nice_to_have"]
    matched = [m["requirement"] for m in match_result["matches"]]
    missing = list(match_result["missing_requirements"])
    assert sorted(matched + missing) == sorted(requirements)


def test_matching_finds_cv_skills(match_result):
    matched = " ".join(m["requirement"].lower() for m in match_result["matches"])
    assert "python" in matched
    assert 0 < match_result["coverage_percentage"] <= 100
    assert 0 < match_result["overall_match"] <= 1
    for match in match_result["matches"]:
        assert 0 <= match["similarity"] <= 1
