# CLAUDE.md

This project's agent instructions live in [AGENTS.md](AGENTS.md). Read and follow
them.

@AGENTS.md

Key reminders for this repo:

- Run the full quality gate before committing (see AGENTS.md): ruff,
  ruff-format, codespell, deptry, interrogate, mypy, ty, pytest (pytest also
  checks the version agrees across pyproject, CITATION and the README).
- Branch, open a PR, squash-merge when CI is green.
- Commit as the repository owner.
- Tests never hit the BPstat API: stub HTTP with `responses`.
- The API needs no key. Never commit secrets; any future credential comes from an
  environment variable.
- Releases bump the version in `pyproject.toml`, `CITATION.cff`,
  `src/bpstat/__init__.py`, the README citation and `uv.lock` together.
- Citation and data terms: keep `CITATION.cff`, the README citation and the README
  "Data and terms" section up to date; commit or ship nothing that BPstat's terms forbid redistributing.
