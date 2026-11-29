from dataclasses import dataclass
from hashlib import sha256
from importlib.resources import files
import json

from rf_forecast.common.runtime_layout import package_directory


@dataclass(frozen=True)
class SourceStageArtifacts:
    """Byte identities of the released legacy command and installed source owner."""

    launcher_path: str
    implementation_path: str
    launcher_sha256: str
    installed_sha256: str
    archived_sha256: str


def source_stage_artifacts() -> SourceStageArtifacts:
    root = package_directory()
    metadata = json.loads(files("rf_forecast.sources").joinpath("source_stage_artifacts.json").read_bytes())
    implementation = root / "sources/source_preparation.py"
    return SourceStageArtifacts(
        launcher_path="scripts/source_preparation.py",
        implementation_path="scripts/rf_forecast/sources/source_preparation.py",
        launcher_sha256=metadata["launcher_sha256"],
        installed_sha256=sha256(implementation.read_bytes()).hexdigest(),
        archived_sha256=metadata["pre_package_source_sha256"],
    )
