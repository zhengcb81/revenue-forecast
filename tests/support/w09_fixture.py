"""Helper to unpack the frozen 11-file W09 fixture package into a temp root."""
from __future__ import annotations

import tarfile
from pathlib import Path

ARCHIVE = Path(__file__).resolve().parents[1] / "fixtures" / "w09_package.tar.gz"


def unpack_w09_root(target_dir: Path) -> Path:
    """Extract the frozen W09 package under ``target_dir / 'delivery' / 'w09'``."""
    root = Path(target_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    with tarfile.open(ARCHIVE, "r:gz") as archive:
        archive.extractall(path=root, filter="data")
    return root
