"""Entrypoint do script de console ``job-agent`` definido no ``pyproject.toml``."""

from __future__ import annotations

import sys


def main() -> None:
    from main import main as cli_main

    sys.exit(cli_main())
