import os
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# Archivos reales de la oficina: no se suben a GitHub. Se buscan en samples/ o en PRINTFLOW_SAMPLES.
SAMPLES = Path(os.environ.get("PRINTFLOW_SAMPLES", ROOT / "samples"))


def sample(name: str) -> Path:
    p = SAMPLES / name
    if not p.exists():
        pytest.skip(f"falta el archivo de muestra {name}")
    return p


@pytest.fixture
def cfg(tmp_path):
    from printflow.config import load_config
    src = ROOT / "config.example.yaml"
    dst = tmp_path / "config.yaml"
    shutil.copy(src, dst)
    return load_config(dst)
