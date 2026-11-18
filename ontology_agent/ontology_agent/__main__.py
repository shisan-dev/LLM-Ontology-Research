"""Entrypoint for ``python -m ontology_agent``."""
from .app import cli_main

if __name__ == "__main__":
    raise SystemExit(cli_main())
