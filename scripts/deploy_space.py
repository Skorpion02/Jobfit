"""Publica JobFit como demo en un Space de Hugging Face (Docker).

Uso:
    python scripts/deploy_space.py --dry-run           # solo muestra qué se subiría
    HF_TOKEN=... HF_SPACE=usuario/jobfit python scripts/deploy_space.py

Variables de entorno:
    HF_TOKEN       token de Hugging Face con permiso de escritura (obligatorio)
    HF_SPACE       id del Space, p. ej. "usuario/jobfit" (obligatorio)
    GROQ_API_KEY   si se indica, se guarda como secreto del Space (LMSTUDIO_API_KEY)
    DEMO_LLM_URL / DEMO_LLM_MODEL / DEMO_LLM_NAME   para cambiar de proveedor o modelo

El Space se crea si no existe. Su README es space/README.md (lleva la cabecera que
Hugging Face necesita), no el README del repositorio.
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Lo que no hace falta para construir y ejecutar la imagen
EXCLUDED_PREFIXES = (".github/", "assets/", "docs/", "notebooks/", "space/")
EXCLUDED_SUFFIXES = (".bat",)
EXCLUDED_FILES = {"README.md"}

# Configuración pública de la demo (no secreta): se guarda como variables del Space
DEMO_VARIABLES = {
    "DEMO_MODE": "true",
    "USE_LMSTUDIO": "true",
    "LMSTUDIO_BASE_URL": os.environ.get("DEMO_LLM_URL", "https://api.groq.com/openai/v1"),
    "LMSTUDIO_MODEL": os.environ.get("DEMO_LLM_MODEL", "llama-3.1-8b-instant"),
    "LLM_PROVIDER_NAME": os.environ.get("DEMO_LLM_NAME", "Groq"),
}


def tracked_files() -> list[str]:
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, check=True,
                         capture_output=True, text=True).stdout
    return [f for f in out.splitlines() if f]


def files_to_upload() -> list[str]:
    return [
        f for f in tracked_files()
        if not f.startswith(EXCLUDED_PREFIXES)
        and not f.endswith(EXCLUDED_SUFFIXES)
        and f not in EXCLUDED_FILES
    ]


def build_staging(target: Path) -> list[str]:
    files = files_to_upload()
    for rel in files:
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dest)
    shutil.copy2(ROOT / "space" / "README.md", target / "README.md")
    return files + ["README.md (space/README.md)"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="no sube nada")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        staging = Path(tmp)
        uploaded = build_staging(staging)
        print(f"{len(uploaded)} archivos para el Space:")
        for f in uploaded:
            print(f"  {f}")
        print("Variables del Space:", ", ".join(f"{k}={v}" for k, v in DEMO_VARIABLES.items()))

        if args.dry_run:
            print("--dry-run: no se ha subido nada")
            return 0

        token, space = os.environ.get("HF_TOKEN"), os.environ.get("HF_SPACE")
        if not token or not space:
            print("Faltan HF_TOKEN y/o HF_SPACE", file=sys.stderr)
            return 1

        from huggingface_hub import HfApi

        api = HfApi(token=token)
        api.create_repo(space, repo_type="space", space_sdk="docker", exist_ok=True)

        for key, value in DEMO_VARIABLES.items():
            api.add_space_variable(space, key, value)

        groq_key = os.environ.get("GROQ_API_KEY")
        if groq_key:
            api.add_space_secret(space, "LMSTUDIO_API_KEY", groq_key)
            print("Secreto LMSTUDIO_API_KEY actualizado")
        else:
            print("Aviso: sin GROQ_API_KEY. Si el Space no tiene el secreto LMSTUDIO_API_KEY, "
                  "la demo funcionará solo en modo básico (reglas).")

        sha = os.environ.get("GITHUB_SHA", "local")[:7]
        # delete_patterns="*" deja el Space igual que el repo (Hugging Face conserva .gitattributes)
        api.upload_folder(
            folder_path=str(staging),
            repo_id=space,
            repo_type="space",
            commit_message=f"Deploy {sha} from GitHub",
            delete_patterns="*",
        )
        print(f"Publicado: https://huggingface.co/spaces/{space}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
