# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.1] - 2026-08-01

### Fixed

- `get_observations(end=...)` now expands a partial `end` (e.g. `"2025"` or
  `"2025-06"`) to the end of that period. Because BPstat stamps observations at
  period end, the previous behaviour compared against the period *start* and
  silently dropped the final period(s).
- A non-positive `cache_ttl` now deterministically bypasses the cache instead of
  depending on file-mtime versus `time.time()` resolution.

## [0.2.0] - 2026-08-01

### Added

- Date-range filtering (`start` / `end`) and a `wide=True` pivot (one column per
  series id) on `BPStatClient.get_observations`.
- `BPStatClient.to_csv` and `BPStatClient.to_excel` one-call exports (Excel via
  the `openpyxl` engine).
- `BPStatClient.update_csv` (incremental update of a CSV file in place) and
  `BPStatClient.new_observations` (file-free delta), alongside the existing
  `update_observations`.
- Optional on-disk response cache via `cache_dir` / `cache_ttl`.
- CLI subcommands `to-csv`, `to-excel`, `update-csv`, and `new-observations`,
  plus `--start` / `--end` / `--wide` on `observations` and a `--cache-dir`
  flag.

### Changed

- The `observations` CLI subcommand now always streams CSV to stdout; use
  `to-csv` (or `to-excel`) to write a file.

## [0.1.0] - 2026-07-31

### Added

- `BPStatClient`, a typed wrapper over the Banco de Portugal BPstat REST API
  (`https://bpstat.bportugal.pt/data/v1`) with domain, dataset, series-metadata,
  and observation endpoints, plus context-manager support and configurable
  language, timeout, and session.
- JSON-stat 2.0 parser (`jsonstat_to_dataframe`) that unrolls the cube into a
  tidy long-format DataFrame, handling both dense-array and sparse-object
  `value` encodings and optionally emitting non-time dimension columns.
- Incremental extraction via `BPStatClient.update_observations`: fetches only
  observations newer than those already held, accepting a DataFrame, a CSV
  path, or none, and extracting unseen series in full.
- Typed models `Domain`, `Dataset`, and `Series`.
- `bpstat` command-line interface, built with
  [python-fire](https://github.com/google/python-fire), exposing `domains`,
  `series`, and `observations` subcommands and a global `--lang` flag.
- Test suite (48 tests) with mocked HTTP, and a GitHub Actions CI workflow
  running ruff, mypy, and pytest across Python 3.10–3.12.

[Unreleased]: https://github.com/hmorao95/fetch_bpstat_pt/compare/v0.2.1...HEAD
[0.2.1]: https://github.com/hmorao95/fetch_bpstat_pt/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/hmorao95/fetch_bpstat_pt/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/hmorao95/fetch_bpstat_pt/releases/tag/v0.1.0
