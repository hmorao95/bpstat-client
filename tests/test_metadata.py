"""This module checks the packaging metadata: versions agree and the package ships typed."""

from __future__ import annotations  # For postponed evaluation of annotations

from pathlib import Path  # For the repository root

import bpstat  # For the package version and location

# Repository root (this file lives in ``tests/``).
ROOT = Path(__file__).resolve().parents[1]


def _pyproject_version() -> str:
    """This function returns the ``version`` declared in ``pyproject.toml``."""
    pyproject = (ROOT / "pyproject.toml").read_text("utf-8")
    return next(
        line.split('"')[1]
        for line in pyproject.splitlines()
        if line.startswith("version = ")
    )


def test_version_matches_citation():
    """This function checks that the pyproject and CITATION.cff versions agree."""
    citation = (ROOT / "CITATION.cff").read_text("utf-8")
    assert f'version: "{_pyproject_version()}"' in citation


def test_version_matches_package():
    """This function checks that ``bpstat.__version__`` matches pyproject."""
    assert bpstat.__version__ == _pyproject_version()


def test_version_matches_readme_citation():
    """This function checks that the README citation line names the pyproject version."""
    readme = (ROOT / "README.md").read_text("utf-8")
    assert f"(version {_pyproject_version()})" in readme


def test_package_is_typed():
    """This function checks that the PEP 561 ``py.typed`` marker ships with the package."""
    assert (ROOT / "src" / "bpstat" / "py.typed").is_file()
