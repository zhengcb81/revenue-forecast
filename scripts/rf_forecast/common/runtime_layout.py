"""Locate a conventional skill copy and construct native stage invocations."""

from pathlib import Path


def package_directory() -> Path:
    return Path(__file__).resolve().parents[1]


def skill_root() -> Path | None:
    package = package_directory()
    scripts = package.parent
    root = scripts.parent
    if scripts.name == "scripts" and (root / "SKILL.md").is_file():
        return root
    return None


def runtime_directory() -> Path:
    root = skill_root()
    return root if root is not None else package_directory()


def legacy_script(name: str) -> Path | None:
    root = skill_root()
    return root / "scripts" / name if root is not None else None


def stage_arguments(script: Path | None, module: str) -> tuple[str, ...]:
    if script is None:
        return "-m", module
    return (str(script),)
