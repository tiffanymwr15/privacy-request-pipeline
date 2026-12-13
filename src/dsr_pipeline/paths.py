"""Repo paths and YAML reads.

Config lives at the repository root, next to this package's ``src`` directory.
Editable install (``pip install -e .``) keeps ``__file__`` inside that tree.
"""

from pathlib import Path

import yaml


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def read_yaml(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        payload = yaml.safe_load(handle)
    if not isinstance(payload, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    return payload
