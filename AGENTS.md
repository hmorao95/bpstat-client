# Agent guide

Instructions for AI coding agents working in this repository. Human contributors
may find it useful too.

## What this is

`bpstat-pt-api` (import name `bpstat`) is a small, typed Python wrapper around
the Banco de Portugal [BPstat](https://bpstat.bportugal.pt/) statistics API
(`https://bpstat.bportugal.pt/data/v1`). It browses domains and datasets,
resolves series metadata, downloads observations and parses the JSON-stat 2.0
cubes the API returns into tidy pandas DataFrames, with date filtering, a wide
pivot, CSV/Excel export, incremental updates and a
python-fire CLI. There is no response cache.

Layout:

- `src/bpstat/`: the package.
  - `client.py`: `BPStatClient`, the whole HTTP and data layer.
  - `jsonstat.py`: the JSON-stat 2.0 parser (`jsonstat_to_dataframe`).
  - `models.py`: frozen dataclasses `Domain`, `Dataset`, `Series`.
  - `exceptions.py`: `BPStatError` and its subclasses.
  - `__main__.py`: the Fire CLI (`BPStatCLI`, `main`); also enables
    `python -m bpstat`.
  - `__init__.py`: re-exports the public API; `py.typed` marks it typed.
- `tests/`: network-mocked pytest suite (no API calls).
- `docs/`: the Sphinx site (built in CI, not deployed).
- `examples/`: runnable examples; `legacy_extraction_script.py` is kept verbatim
  for provenance and is excluded from ruff.

Shared plumbing comes from [`wrapkit`](https://github.com/hmorao95/wrapkit),
pinned by git tag in `pyproject.toml`: the package logger, CLI logging and the
plain log-file formatter, the CLI's text and boolean-flag helpers, the tidy
shape's column order/dtypes/sort, polars conversion and CSV/Parquet writing. Fix
shared bugs there, release a tag, then bump the pin here. These stay here:
`main()` calls Fire itself (wrapkit's `run()` returns `None`, and callers and
tests use the subcommand's return value); the inclusive end-of-period
date filter and the period-start rule; Excel export (pandas' default sheet
name); and the incremental helpers (per-series strictly-newer cutoff).

## Setup

Managed with [uv](https://docs.astral.sh/uv/). One command:

```bash
uv sync
```

`.python-version` pins the local environment to Python 3.12, the oldest version
that reads `.pth` files as UTF-8. On Windows, 3.10 and 3.11 read them in the
ANSI code page, so the editable install breaks when the clone's path has
non-ASCII characters and `import bpstat` fails. The supported floor is still
3.10: CI sets `UV_PYTHON` for each job (3.10 for the checks, 3.10 to 3.12 for
the tests). Keep that variable. A `--python` flag on `uv sync` alone does not
hold, because the next `uv run` reads `.python-version` and rebuilds `.venv` on
3.12.

To test 3.10 or 3.11 locally, use a separate environment with `src` on the
path, e.g.
`UV_PROJECT_ENVIRONMENT=$LOCALAPPDATA/Temp/bpstat-pt-api310 PYTHONPATH=src uv run -p 3.10 pytest`.

Run anything through `uv run` (the console script lives in `.venv`):

```bash
uv run bpstat domains
uv run python -m bpstat --help
```

The BPstat API is public: no API key or other secret is needed, for live use or
for the tests.

## Quality gate (must pass before every commit)

CI runs exactly these; run them locally first:

```bash
uv run ruff check .
uv run ruff format --check .
uv run codespell src tests docs README.md CHANGELOG.md
uv run deptry src
uv run interrogate -c pyproject.toml src tests         # docstring coverage >= 95%
uv run mypy                                             # strict
uv run ty check
uv run pytest                                           # also checks pyproject == CITATION == README
uv run --group docs sphinx-build -W --keep-going -b html docs docs/_build/html   # docs build, warnings are errors
```

`uv run pytest` also enforces test coverage >= 95% (`fail_under` in
`[tool.coverage.report]`).
The docs build runs in its own workflow (`.github/workflows/docs.yml`), which
uploads the HTML as a `docs-html` artifact; the site is not deployed. Pages live
in `docs/` (MyST Markdown, plus `api.rst` for autodoc): keep `usage.md` in step
with the README when a feature changes.

Do not weaken the gate to make it pass. Fix the code, or if a rule is genuinely
wrong for a case, add a narrowly-scoped ignore with a comment explaining why.

## Conventions

- **Docstrings**: Google style: a summary line, an explanatory paragraph where
  useful, then `Args:` / `Returns:` / `Raises:`. Every public and most private
  functions are documented; `interrogate` and the ruff `D`/`DOC` rules enforce
  this. Comment non-obvious lines.
- **Typing**: `mypy --strict` and `ty check` must pass; annotate everything.
  `from __future__ import annotations` is on.
- **Exceptions**: assign the message to a `msg` variable, then `raise` (ruff
  `EM`). Package errors derive from `BPStatError`.
- **HTTP**: every request goes through the single `BPStatClient._get` choke
  point, which adds `lang` and turns non-success
  responses into `BPStatHTTPError`. Tests stub HTTP with `responses`; never hit
  the network in tests.
- **No caching**: the client never stores API answers on disk (provider terms
  restrict storing their content); do not add a response cache back.
- **Secrets**: none are needed today. If credentials are ever required, read them
  from environment variables; never commit, log or cache them.
- **Line length**: formatter targets 88; `E501` allows up to 150.
- **Imports**: fire is imported lazily inside `main()` on purpose.

## Tests

- Never hit the network. Register routes with `responses` (see the fixtures and
  `BASE` URL in `tests/conftest.py`); unregistered URLs fail the test.
- CLI tests drive `bpstat.__main__.main([...])` with an argv list.
- Add tests for every new behavior; keep coverage healthy.

## Dependencies

- Add runtime deps with `uv add <pkg>`; dev/typing deps go in the `dev`/`typing`
  groups in `pyproject.toml`.
- A dependency used only at runtime by pandas (e.g. `openpyxl`) must be added to
  `[tool.deptry.per_rule_ignores] DEP002`, since it is not imported directly.

## Git and releases

- Work on a branch (`feature/…`, `fix/…`, `chore/…`), open a PR, and squash-merge
  once CI is green. Reference issues with `Closes #N`.
- **Commit as the repo owner.** Do not skip hooks or bypass signing.
- **Releasing** (SemVer): after merging to `main`,
  1. move the `[Unreleased]` changelog items under a new `## [X.Y.Z] - <date>`
     section and update the compare links at the bottom;
  2. bump the version in **`pyproject.toml`**, **`CITATION.cff`** (`version` and
     `date-released`), **`src/bpstat/__init__.py`** (`__version__`), the README
     citation line, and **`uv.lock`** (`uv lock`);
  3. commit, push, wait for CI;
  4. `git tag -a vX.Y.Z` and `gh release create vX.Y.Z`.
- Publishing is manual: a published GitHub release no longer publishes to PyPI
  (the package is not on PyPI yet). Run the Publish workflow
  (`.github/workflows/publish.yml`: uv build + `uv publish` via PyPI Trusted
  Publishing, no token) by hand once a Trusted Publisher exists.
  The Trusted Publisher needs a `pypi` environment on the repository.
