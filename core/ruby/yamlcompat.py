"""YAML loader shim: PyYAML first, ``ruamel.yaml`` (safe) fallback."""
from __future__ import annotations


def safe_load(text: str):
    """Parse YAML using PyYAML if available, else ``ruamel.yaml`` ``YAML(typ="safe")``."""
    try:
        import yaml
        return yaml.safe_load(text)
    except ImportError:
        from ruamel.yaml import YAML
        return YAML(typ="safe").load(text)
