# Agent guide

Instructions for AI coding agents working in this repository. Human contributors
may find it useful too.

## What this is

`bpstat-client` (import name `bpstat`) is a small, typed Python wrapper around
the Banco de Portugal [BPstat](https://bpstat.bportugal.pt/) statistics API
(`https://bpstat.bportugal.pt/data/v1`). It browses domains and datasets,
resolves series metadata, downloads observations and parses the JSON-stat 2.0
cubes the API returns into tidy pandas DataFrames, with date filtering, a wide
pivot, CSV/Excel export, incremental updates and a
python-fire CLI. There is no response cache.

Layout:

- `src/bpstat/`: the package.
  - `client.py`: `BPStatClient`, a subclass of wrapkit's `BaseClient` (which
    brings the session, `close` and `with`, the User-Agent, the timeout, the
    retries and the throttle), the whole HTTP and data layer.
  - `jsonstat.py`: the JSON-stat 2.0 parser (`jsonstat_to_dataframe`).
  - `models.py`: frozen dataclasses `Domain`, `Dataset`, `Series`.
  - `exceptions.py`: `BPStatError` and its subclasses.
  - `cli.py`: the Fire CLI (`BPStatCLI`, `main`, and `cli`, the console
    script's entry, which returns `None`).
  - `__main__.py`: enables `python -m bpstat` by calling `cli()`.
  - `__init__.py`: re-exports the public API; `py.typed` marks it typed.
- `tests/`: network-mocked pytest suite (no API calls), with a
  `test_<module>.py` for each module plus feature-level test files.
- `docs/`: the Sphinx site (built in CI, published to GitHub Pages from `main`).
- `examples/`: runnable examples; `legacy_extraction_script.py` is kept verbatim
  for provenance and is excluded from ruff.

Shared plumbing comes from [`wrapkit`](https://github.com/hmorao95/wrapkit),
from PyPI (`wrapkit>=0.11,<0.12` in `pyproject.toml`): the client base class
(`wrapkit.client.BaseClient`), the package logger, CLI logging and the
plain log-file formatter, the CLI runner (`main()` calls `wrapkit.cli.run`,
which returns the subcommand's value and masks secrets in error output), the
CLI's text and boolean-flag helpers, the tidy
shape's column order/dtypes/sort, polars conversion, CSV/Parquet writing and
the update behind `update_csv` (`wrapkit.incremental.update_frame`). Fix
shared bugs there, release it to PyPI, then raise the bound
here. These stay here: the inclusive end-of-period
date filter and the period-start rule; Excel export (`_write_excel` in
`client.py`, which keeps pandas' default sheet name, and like
`wrapkit.io.write_frame` writes text starting with `=` as text and moves the
finished file over the old one); and the incremental helpers (per-series
strictly-newer cutoff, `_relabelled` for a series whose label or unit has changed,
`_same_dimensions` for files with dimensions).

BPstat answers in pages of ten (datasets of a domain, series of a cube), with the
next page's address in `extension.next_page`: follow it or refuse, never hand back
the first page as if it were all.

## Setup

Managed with [uv](https://docs.astral.sh/uv/). One command:

```bash
uv sync
```

`.python-version` pins the local environment to Python 3.12, the minimum
supported version. CI sets `UV_PYTHON` for each job (3.12 for the checks,
3.12 and 3.13 for the tests). Keep that variable. A `--python` flag on
`uv sync` alone does not hold, because the next `uv run` reads
`.python-version` and rebuilds `.venv` on 3.12.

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
publishes the site to GitHub Pages on pushes to `main`. Pages live
in `docs/` (MyST Markdown, plus `api.rst` for autodoc): keep `usage.md` in step
with the README when a feature changes.

Do not weaken the gate to make it pass. Fix the code, or if a rule is genuinely
wrong for a case, add a narrowly-scoped ignore with a comment explaining why.

`pre-commit` runs the hooks in `.pre-commit-config.yaml`: `uvx pre-commit run
--all-files` (or `uvx pre-commit install` once, to run them on every commit).
Besides the file checks, ruff, codespell, mypy and ty, they check
`pyproject.toml` (validate-pyproject), that `uv.lock` matches it (uv-lock) and
the workflows (zizmor, actionlint, check-github-workflows). mypy and ty run
through `uv run` at the locked versions; every other hook is pinned to a commit
SHA. Update them with `uvx pre-commit autoupdate --freeze`, then set ruff and
codespell back to the versions in `uv.lock` if it moved them past those.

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
  point, which adds `lang` and calls `BaseClient._send`: the shared throttle
  (`RATE_LIMIT`, keyed by the base URL's host and port, `_throttle_key`),
  retries with `RETRY_POLICY`, and the User-Agent, added only when the
  session has none or requests' stock one (`force_user_agent = False`).
  `_check` turns non-success responses into `BPStatHTTPError`; `_announce`
  logs the query URL-encoded, as it is sent. Tests stub HTTP with
  `responses`; never hit the network in tests. `tests/conftest.py` loads
  `wrapkit.testing`: its `wrapkit_sleeps` and `wrapkit_fresh_throttles`
  fixtures back the autouse `sleeps` fixture, and `cli_logger_fixture` undoes
  CLI logging setup.
- **No caching**: the client never stores API answers on disk (provider terms
  restrict storing their content); do not add a response cache back.
- **Secrets**: none are needed today. If credentials are ever required, read them
  from environment variables; never commit, log or cache them.
- **Line length**: formatter targets 88; `E501` allows up to 150.
- **Imports**: fire is loaded only when the CLI runs (`wrapkit.cli.run`
  imports it), so importing the library does not load it.

## Writing for human readers

- Comments, docstrings, docs, changelog entries, commit messages and PR
  descriptions are for whoever reads them later, not for the agent session
  that wrote them. Write with that reader in mind.
- Write public text from the final code and from facts you checked. Lead with
  the behaviour a user sees, or the problem being fixed, then explain the
  implementation. Use the real names of functions, files and parameters.
- Leave out abandoned approaches, intermediate edits, the tools and local
  commands you ran, branch or draft status and the session's history, unless
  the reader needs them.
- A PR description says what changed and why. It does not repeat the checks CI
  runs, but it does mention what CI cannot show, such as a run against the live
  API or a decision about the provider's data terms.
- Keep existing comments that are still useful; edit them only when the change
  makes them wrong.
- Before finishing, reread every text you changed as someone with none of the
  session's context.

## Code review

- Review thoroughly: report bugs, regressions, missing or weak tests, unclear
  code, needless complexity and departures from this guide.
- Number the findings, order them from most to least severe, give the file and
  line of each and say whether it blocks the merge.
- Review the change itself. Leave pre-existing problems in untouched code out
  of it, and don't hold human authors to rules meant only for agents (such as
  committing as the repo owner).

## Tests

- Never hit the network. Register routes with `responses` (see the fixtures and
  `BASE` URL in `tests/conftest.py`); unregistered URLs fail the test, and so
  does any request from a test without `@responses.activate` (the autouse
  `_offline` fixture).
- CLI tests drive `bpstat.cli.main([...])` with an argv list.
- Add tests for every new behavior; keep coverage healthy.

## Dependencies

- Add runtime deps with `uv add <pkg>`; dev/typing deps go in the `dev`/`typing`
  groups in `pyproject.toml`.
- A dependency used only at runtime by pandas (e.g. `openpyxl`) must be added to
  `[tool.deptry.per_rule_ignores] DEP002`, since it is not imported directly.

## Citation and data terms

Keep `CITATION.cff` and the README citation in step with each release (the
author e-mail is the GitHub no-reply address), and keep the README "Data and
terms" section true: the MIT License covers the code only, Banco de Portugal's
two conditions and credit line are stated, and nothing that BPstat's terms
forbid redistributing is committed or shipped in the package.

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
- Releases publish to PyPI as `bpstat-client`: publishing a GitHub release runs
  `.github/workflows/publish.yml` (also `workflow_dispatch`), which on a release
  checks that the tag, `pyproject` and `CITATION` versions agree, then runs
  `uv build` and `uv publish` through PyPI Trusted Publishing (needs the Trusted
  Publisher and the `pypi` environment).
- Workflow actions are pinned to commit SHAs (with the tag in a comment), and
  each workflow grants only `contents: read` unless a job needs more;
  Dependabot keeps the pins current.
