"""Пакет устанавливается и знает свою версию: боты подключают его по версии."""
import tomllib
from pathlib import Path

import bots_core

ROOT = Path(__file__).resolve().parent.parent


def test_installed_version_is_the_one_in_pyproject():
    expected = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assert bots_core.__version__ == expected
