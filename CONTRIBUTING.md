# Contributing

## Setup

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e . pytest pytest-cov ruff mypy
```

## Before a pull request

```bash
ruff check src tests examples
mypy
pytest --cov
```

## Rules

- The engine stays pure: no network, files (beyond package data), clock-dependent or random decisions.
- A behaviour change needs a test and a CHANGELOG line. If golden outputs change, explain why in the pull request.
- A new decision branch emits a reason code.
- Say whether a threshold comes from a published source (cite it) or is an assumption.
- Do not add a runtime dependency without discussing it in an issue.
- Use only synthetic data. Never attach real FIT/GPX/TCX files, health records or location data.
- Do not copy code with an incompatible or unknown license.

Contributions are accepted under the license of the project once chosen (see LICENSE-PENDING.md).
