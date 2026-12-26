# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.10.1] - 2026-12-26

### Fixed

- On Windows, with Python 3.12.4 or later, a workbook written by `to_excel()` could
  be opened only by the account that wrote it, administrators and the system, even
  in a folder shared with others. A workbook now has the access rights of its
  folder, also when it replaces an earlier one.
- **Workbooks to correct:** those that 0.10.0 wrote on Windows. The figures are right
  and nothing has to be fetched again. `icacls FILE` lists the rights of a file. In
  an affected one no entry has the mark `(I)`, for inherited, and the groups or users
  who have rights to the folder are missing. `icacls FILE /reset` gives the file the
  rights of its folder.
- In a folder where Windows lets files be changed but not created, `to_excel()` never
  came to an end. It now raises `PermissionError` at once, and the earlier workbook
  stays as it was.
- When `to_excel()` replaces a workbook on Linux or macOS, the workbook keeps its
  mode. 0.10.0 gave it that of a new file, so a workbook that only its owner could
  read became as open as any new file. **Check the mode** (`ls -l`) of workbooks
  that 0.10.0 replaced and that others should not read, and set it with `chmod`; it
  is then kept.
- `to_excel()` writes to the file behind a symbolic link again. 0.10.0 put the
  workbook in place of the link, and the file behind it kept the earlier figures.
  **If a workbook was named by a link**, create the link again and run the export
  again.
- `to_excel()` refuses a read-only workbook on every system, before it writes
  anything. 0.10.0 replaced it on Linux and macOS.
- `to_excel()` writes to a device, such as `NUL` or `/dev/stdout`, again. 0.10.0
  raised an error.

CSV and Parquet files (`to_csv()`, `to_parquet()`, `update_csv()`) are written by
wrapkit, which has the two faults on Windows up to version 0.11.9. They stay until
wrapkit is updated; `icacls FILE /reset` helps with those files too.

## [0.10.0] - 2026-12-26

### Fixed

- `get_datasets()` returns all the datasets of a domain. BPstat lists them ten at
  a time and only the first ten were read, without a warning: domain 19
  (monetary financial institutions' balance sheet) has 25 datasets and domain 8
  (payment systems) has 19; on 25 December 2026 no other domain had more than
  ten. Such a domain now takes one request per ten datasets. **List domains 8 and
  19 again** if you stored their datasets with 0.9.0: a list that was cut has
  exactly ten entries (the method failed on every call in earlier versions). No
  file of observations is affected.
- `get_dataset_jsonstat()` with more than ten series raises `ValueError`. BPstat
  gives ten series in one answer and the rest on further pages, so the cube
  lacked every later series without a warning (12 of 23 in one case). An answer
  that still holds only part of the series raises `BPStatError`. Ask for ten at a
  time, or use `get_observations()`, which takes any number. **Fetch again what
  you built from this method with more than ten series**, in every version so
  far: a stored answer that was cut has an address in `extension.next_page`.
  `get_observations()`, the exports and `update_csv()` ask for one series at
  a time and were right.
- `get_series()` returns the series in the order asked for, as documented. BPstat
  answers in ascending order of id, so code that paired a list of ids with the
  result by position (`zip(ids, client.get_series(ids))`) gave series the wrong
  label, dataset and description, in every version so far. **Check files made that
  way**, unless the ids were in ascending order, each once and all known. Ids that
  BPstat does not know are left out, so pair by `Series.id` all the same.
- An id given twice is fetched once. `get_observations()`, `new_observations()`,
  `to_csv()`, `to_excel()` and `to_parquet()` returned or wrote each of its rows
  twice, in every version so far (`update_csv()` and `wide=True` did not).
  **Files exported with a repeated id** hold each of its rows twice: drop the
  repeats, or export them again.
- An empty selection (`[]`, or a command without ids such as `bpstat to-csv
  vat.csv`) raises `ValueError` before any request. One id given as text
  (`"88877"`) or as a NumPy integer counts as that id; the text was taken apart
  into the series 8, 8, 8, 7 and 7.
- A `start` after the `end` raises `ValueError` before any request, in Python and
  on the command line. `to_csv()`, `to_excel()` and `to_parquet()` fetched
  nothing in that range and wrote it over an existing file of the same name: only
  the header was left, and the command exited with 0. `start` is compared with
  the end of the period that `end` names, so `start="2025-03", end="2025"` is
  valid. **A file written with exchanged dates holds only the header**: fetch it
  again.
- `--start 2026.10` and `--end 2026.10` mean October. The command line read the
  month as a number, 2026.1, and took it for January. The documented `2026-10`
  was right. **Fetch again files made with a month written that way** that ends in
  10: they start, or end, in January of that year. Both bounds are now read as
  typed, so `--start None`, which meant no bound, is an error: leave the option out.
- `update_csv()` no longer leaves one series with two units or two labels. Run with
  another `lang` than before (easy to do on the command line, where `--lang PT` goes
  before the command), it gave the rows of the two-year look-back the other
  language's unit (tidy shape) or series and dimension labels (default shape), while
  older rows kept theirs, so that grouping by them split the series. Values were
  right. A series whose label, unit or dimension labels differ from the stored ones
  is now compared in full, with a warning in the log that names it (the command line
  prints it). If Banco de Portugal converts a series, the values before the
  look-back are therefore replaced together with the unit.

  **No file has to be fetched again.** The next `update_csv()` gives a tidy file one
  unit per series and returns the corrected rows as revised; a file in the default
  shape gets one label per series as soon as there is a new or revised observation.
  Use the language you want to keep. Stored dates that BPstat no longer gives keep
  what they had, and `new_observations()` and `update_observations()` still give new
  rows the labels of the client's language, whatever the earlier rows carry.
- `update_csv(..., include_dimensions=True)` can add a series of another dataset to
  a file, and refresh some of the series of a file that holds several datasets.
  Datasets have other dimensions, and since 0.9.0 both calls raised
  `SchemaChangeError`; the file was left as it was. The file now gets the new
  columns at the end, empty in the rows it held, which stay as they were.
  `include_dimensions` switched on or off is still refused, and so is a stored
  series whose own dimensions have changed. The message no longer advises
  `allow_schema_change=True`, an option that `update_csv()` does not have.
- The look-back of `update_csv()` is counted from today when the last stored date of
  a series lies in the future, as with projections: counted from that date, it left
  out the periods being revised. **Files to fetch again:** those with such a series,
  if BPstat has any (not checked): delete the rows of the series and update the
  file.
- `to_excel()` leaves an existing workbook as it was when the new one cannot be
  written: a full disk, a stopped program, a character that Excel does not allow,
  or too many rows. The earlier file was cut or unreadable afterwards. A table with
  more rows than an Excel sheet holds (1,048,575 below the header) raises
  `ValueError` and points to `to_csv()` and `to_parquet()`. CSV and Parquet files
  were safe already.
- Tables printed on the command line (`observations`, `new-observations`) no longer
  have a blank line after every row when the output is redirected to a file on
  Windows, nor one at the end. **Files made with `>` on Windows** hold those blank
  lines; pandas skips them, Excel shows them. Run the command again if they are in
  the way.

### Changed

- The development lock file moves to wrapkit 0.11.8. The supported range is the
  same (`wrapkit>=0.11,<0.12`).

### Documentation

- The README gave `88878` as personal income tax. It is the **tax on oil
  products**; personal income tax is `88899`. The long shape shows the right label,
  but the tidy and wide shapes hold the id only. **Fetch `88899` instead if you
  took `88878` for personal income tax**: in December 2025 the two were 3,721 and
  18,584 million euros. `bpstat series 88878` prints what a series is.
- The README and the usage guide say that the State budget tax series they use
  (`88877`, `88878`, `88899`, `88900`) are totals for the year to date, and that
  BPstat has 75 domains, not 77.

## [0.9.0] - 2026-12-24

### Fixed

- `get_datasets()` failed with `TypeError: string indices must be integers` on
  every call, because the API answers with a JSON-stat collection and the
  client expected a plain list. It now returns the domain's datasets.
  `Dataset.from_dict` reads an entry of that collection, and `Dataset.raw`
  holds the whole entry.
- `start` or `end` written as an SDMX month (`2024-M06`) was read as 1 January
  2024 without an error, so `start` kept too many rows and `end` dropped the
  year. It now means June 2024. A bound that names no year, quarter, month or
  date (`2024-M13`, an empty text) raises `ValueError`.

### Changed

- `update_csv()` runs on wrapkit's shared update, `update_frame`, instead of
  chaining `select_new` and `upsert` and writing with `DataFrame.to_csv`.
  What it adds, keeps and returns is unchanged, and so are the look-back
  window and the sort, but:
  - the CSV is written through `wrapkit.io.write_frame`, so it has the same
    bytes on every run and operating system (`\n` line endings; on Windows
    the file used to have `\r\n`);
  - when the file is rewritten, rows re-fetched inside the look-back window
    carry the fetched series label (and dimension labels), where only new or
    revised rows used to; a label change alone is still not a revision;
  - a stored file with other columns (`include_dimensions` switched on or
    off) raises `wrapkit.incremental.SchemaChangeError` and is left as it is,
    instead of being merged into a file with mixed rows.
- Require wrapkit 0.11 (`wrapkit>=0.11,<0.12`). Nothing changes for users of this package: 0.11 adds a shared update engine (`wrapkit.incremental.update_frame`) that a later release may use.
- Require wrapkit 0.10 (`wrapkit>=0.10,<0.11`). Every answer the client
  receives is now recorded with its time and hashes, and the client can record
  and replay snapshots; files written through `wrapkit.io.write_frame` are now
  the same bytes on every run and OS (CSV with `\n` line endings).
- Require wrapkit 0.9 (`wrapkit>=0.9,<0.10`).
- Require wrapkit 0.8 (`wrapkit>=0.8,<0.9`).
- `BPStatClient` is built on wrapkit's `BaseClient` (`wrapkit.client`),
  which now provides the session handling (`close`, `with`), the User-Agent,
  the timeout, the retries and the throttle. No cache folder is passed:
  every call still goes to the API. The constructor, methods, return values,
  exceptions and their messages, the limit, the request log line and the CLI
  are unchanged. Small differences:
  - requests now carry the wrappers' User-Agent
    (`Mozilla/5.0 (compatible; bpstat-client/<version>; +<project URL>)`)
    instead of requests' stock one; a caller's session that sets its own
    keeps it;
  - `repr(client)` reads `BPStatClient(lang='EN', timeout=30.0)`;
  - the client gains a `session` property and `user_agent` and `retries`
    attributes;
  - `base_url=""` falls back to the default URL;
  - the DEBUG line `HTTP <status> for <path> in <seconds>s` comes once per
    attempt, from wrapkit, and no longer a second time from the client after
    the last attempt (whose timing included retries and waits);
  - a connection error is re-raised as the same `requests` exception type,
    without the original chained to it.
- Require wrapkit 0.7 (`wrapkit>=0.7,<0.8`).
- Require wrapkit 0.6 (`wrapkit>=0.6,<0.7`), whose `write_frame`
  refuses Excel output to a `.xls` name instead of writing an `.xlsx`
  workbook under it.
- Every import carries a comment on what the module uses it for, and every
  docstring summary starts with "This module", "This class", "This method" or
  "This function".

## [0.8.1] - 2026-12-14

### Security

- `BPStatClient.to_excel` and `bpstat to-excel` write text that starts with
  `=`, in a cell or a column header, as text rather than as a live formula, so
  a value such as `=HYPERLINK(...)` in the API's data cannot run when the
  workbook is opened. The workbook always uses the openpyxl engine; the sheet
  name (`Sheet1`), the columns and the missing index are unchanged.
- An unexpected error in the `bpstat` command (one that is not an API,
  network, argument or file error) now prints its traceback with the secrets
  registered on the `bpstat` logger's `wrapkit.log.RedactFilter` masked, and
  exits 1 as before. `main()` now runs the CLI through `wrapkit.cli.run`;
  its return value, the `Error: ...` line and the exit codes are unchanged.
- Requires `wrapkit>=0.5,<0.6` (was `>=0.4,<0.5`), which also masks
  secrets logged on child loggers. `fire` is no longer a direct dependency; it
  comes with wrapkit.

## [0.8.0] - 2026-12-12

### Changed

- The documentation is published to GitHub Pages, at
  <https://hmorao95.github.io/bpstat-client/>: the Docs workflow deploys the site on
  pushes to `main` instead of keeping it as a run artifact.
- Code moved to the standard wrapper layout: the Fire CLI (`BPStatCLI`,
  `main`, `cli`) moved from `bpstat/__main__.py` to `bpstat/cli.py`, and
  `__main__.py` now only runs `cli()` for `python -m bpstat`. The console
  script now targets `bpstat.cli:cli`. Public imports from `bpstat` and the
  `bpstat` command are unchanged.
- Contributor tooling: `CLAUDE.md` now only points to `AGENTS.md`, which gains
  guidance on writing for human readers and on code review. New pre-commit
  hooks check `pyproject.toml`, the `uv.lock` sync and the workflows; every
  hook is pinned to a commit SHA. Added `.gitattributes` (LF line endings),
  `.editorconfig` and a pull request template.

### Security

- The GitHub Actions workflows pin every action to a commit SHA, check out
  without persisting the token, and grant only read access except where a job
  needs more (PyPI publishing). Dependabot waits seven days before proposing a
  new release.

### Fixed

- The `bpstat` console command now exits 0 on success. It used to exit 1 after
  every command that returns output, and print that output a second time to
  stderr, because the console script passed the command's return value to
  `sys.exit`. The console script now calls a new `bpstat.__main__:cli`, which
  returns `None`; `main()` still returns the subcommand's value.

## [0.7.0] - 2026-12-06

### Changed

- No further releases are made under the old name `bpstat-pt-api`; its last release is 0.6.0. Install `bpstat-client` instead.
- Renamed to `bpstat-client` (was `bpstat-pt-api`): the PyPI distribution and the repository (and the console command, where it carried the old name). The import package is unchanged.

## [0.6.0] - 2026-12-06

### Added

- Requests now keep to BPstat's request limit. BPstat publishes no number
  (its API guide asks to avoid unnecessary requests), so the client sends at
  most one request per second, stated once as `bpstat.client.RATE_LIMIT`. A
  shared throttle gates every request, retries included, across all clients
  in the process; cache hits do not wait.
- `BPStatClient(requests_per_second=...)` and the CLI's
  `--requests-per-second` flag slow requests down. `None` or `0` (the default)
  means one per second; a faster rate raises `wrapkit.http.RateLimitError`.
- Transient failures (HTTP 429 and 5xx, dropped connections) are retried up
  to four times, honouring a numeric `Retry-After` in full up to two minutes.
  The CLI logs each retry as a WARNING before the final error line.

### Changed

- Published to PyPI as `bpstat-client`; wrapkit now comes from PyPI (`wrapkit>=0.4,<0.5`).
- **Breaking:** Python 3.12 is now the minimum supported version (3.10
  reached end of life in October 2026); 3.10 and 3.11 users keep 0.5.2, the
  last release that supports them. The `typing-extensions` dependency (needed
  only before 3.11) is dropped.
- Lock refreshed; soupsieve 4.x (security fixes).
- The author e-mail in `pyproject.toml` and `CITATION.cff` is now the GitHub
  no-reply address.
- Behaviour change: the client used to send requests back to back with no
  throttle and no retries. Multi-series fetches and long series-id lists now
  take about one second per request.
- README: the "License" section is now "Data and terms". The MIT License
  covers the code only; BPstat's conditions (use is free; reproduce accurately,
  name Banco de Portugal as the source, flag any change; read 2026-12-05) are
  stated.

### Removed

- **Breaking:** the optional on-disk response cache is gone. Provider terms
  restrict storing their content, so the wrapper no longer keeps API answers
  on disk. Removed: the `cache_dir` and `cache_ttl` arguments of
  `BPStatClient`, the `DEFAULT_CACHE_TTL` constant (`bpstat.client`) and the
  CLI's `--cache-dir` flag. Passing `cache_dir` now raises `TypeError`. Every
  call goes to the API; with a cache directory set, a repeat request used to
  be served from disk and is now sent again. The one-request-per-second limit
  (`RATE_LIMIT`, enforced by the shared throttle) still applies to every
  request. Cache folders you created with `cache_dir` (for example
  `.bpstat-cache`) are no longer read and can be deleted by hand.

## [0.5.2] - 2026-12-01

### Changed

- wrapkit is now pinned at
  [v0.2.10](https://github.com/hmorao95/wrapkit/releases/tag/v0.2.10) (was
  v0.2.9). Its only change is to `DiskCache`, which now treats an entry dated
  ahead of the clock as expired; bpstat has its own cache and does not use
  `DiskCache`, so nothing changes here.

### Fixed

- `update_csv` and `update_observations` read a stored CSV with pandas'
  default missing-value markers, so a label or dimension code such as
  `NA`, `N/A` or `null` came back as missing (and was written back
  empty). Only an empty field now counts as missing.
- An empty (zero-byte) CSV passed to `update_csv` or
  `update_observations` raised `EmptyDataError`; it now counts as no
  stored data, like a missing file.
- A compact month bound such as `start="202402"` (or `--start 202402`)
  raised `DateParseError`; it is now read as February 2024.

## [0.5.1] - 2026-11-18

### Changed

- wrapkit is now pinned at v0.2.9 (was v0.2.6). Its fixes are in parts this
  package does not use, so nothing changes here. v0.2.9's security fixes
  cover `RedactFilter`, the error line of wrapkit's `cli.run` and
  `DiskCache`; bpstat needs no key, has its own CLI runner and cache, and
  uses none of the three.

### Fixed

- Asking for more than 100 series at once failed: the ids went out in one
  request, which the API answers with HTTP 400 ("no more than 100
  elements"). This broke `get_series`, `get_observations`, the `to_*`
  writers and `update_csv` on a file holding more than 100 series. The
  metadata is now requested in chunks of 100 and combined, in the
  requested order.
- The CLI printed a traceback instead of a one-line `Error: ...` for
  several ordinary mistakes. `bpstat series 1,2` (which Fire reads as one
  tuple) now asks for both ids, and a list such as `[1,2]` works too; an id
  that is not a whole number and a `--lookback-days` that is not a whole
  number of days are reported as errors; a network failure (for example
  running offline) and an output path that cannot be written now exit
  with code 1 and a short message.
- On Windows, a clone whose path has non-ASCII characters (such as
  `C:\Users\João\...`) left `bpstat` unimportable when `uv sync` built the
  environment on Python 3.10 or 3.11, which read the editable install's `.pth`
  file in the ANSI code page. The development environment now defaults to
  Python 3.12 (`.python-version`), which reads it as UTF-8. CI still runs the
  checks on 3.10 and the tests on 3.10 to 3.12. The README gives workarounds
  for 3.10 and 3.11.

## [0.5.0] - 2026-11-04

### Fixed

- `update_csv` (and the CLI's `update-csv`) now picks up Banco de Portugal
  revisions. It used to keep only dates after the last one stored, so a
  revised value already in the file was never updated. Each run now
  re-checks, per series, the observations from `lookback_days` (new
  argument and `--lookback-days` flag, default 730) before the last stored
  date and overwrites stored values that changed; older history is left as
  stored. The rows a run returns, and the count in its log line and CLI
  status line (now "Added or revised N observations in <path>"), include
  revised rows. The first run after upgrading rewrites any values revised
  in the last two years. The stored CSV is now read back with exact float
  parsing, so a full-precision value is not mistaken for a revision.
  `update_observations` and `new_observations` still return only strictly
  newer dates.
- wrapkit is now pinned at v0.2.6 (was v0.2.1), which brings these fixes:
  - Comparing a column that goes between missing and a value no longer crashes
    the update.
  - A numeric key matches whether it reads `110` or `110.0`, so a revised row
    replaces the stored one instead of being added next to it.

## [0.4.1] - 2026-11-03

### Changed

- `.gitignore` now also ignores LaTeX build files (`*.aux`, `*.log`,
  `*.synctex.gz`, `*.fdb_latexmk` and the like) and Jupyter checkpoints
  (`.ipynb_checkpoints/`). No change to the package.

## [0.4.0] - 2026-11-03

### Changed

- wrapkit pin moved from v0.2.0 to [v0.2.1](https://github.com/hmorao95/wrapkit/releases/tag/v0.2.1):
  log lines mask registered secrets longest first, so a secret that
  contains another is never masked in pieces. No other change here.
- The shared plumbing now comes from
  [`wrapkit`](https://github.com/hmorao95/wrapkit) v0.2.0, a new runtime
  dependency installed from GitHub by tag: the package logger, the CLI's
  console/file logging and plain log-file formatter, the CLI date-bound text
  helper, the tidy shape's column order, dtypes and sort, polars conversion,
  and CSV/Parquet writing. `colorlog` now arrives through it (`fire` stays a
  direct dependency, as `main()` still calls it). The public API, outputs and
  messages are unchanged.
- `--dimensions`, `--wide` and `--tidy` now work in any position, including
  right before a series id (`bpstat observations --tidy 88877`); before, Fire
  took the id as the flag's value.
- In the tidy shape a blank unit-of-measure label is now `<NA>`, like a missing
  one (it was an empty string).
- `pre-commit` is no longer a dev dependency: run the hooks with
  `uvx pre-commit` (for example `uvx pre-commit install`). This drops
  `virtualenv` and `filelock` from `uv.lock`; filelock has no patched release
  for Python 3.10.
- The manual Publish workflow's version check (tag = pyproject = CITATION) now runs
  when the workflow is started from a release tag; it was tied to release events,
  which no longer trigger the workflow.

## [0.3.0] - 2026-11-01

### Added

- Documentation site (Sphinx + PyData theme + MyST) in `docs/`: installation,
  usage guide, API reference generated from the docstrings, glossary and the
  changelog. `.github/workflows/docs.yml` builds it on every push and pull
  request with warnings as errors and uploads the HTML as a `docs-html`
  artifact; it is not deployed. A `docs` dependency group provides Sphinx, the
  theme and MyST; build locally with
  `uv run --group docs sphinx-build docs docs/_build/html`.
- `get_observations(..., tidy=True)`: opt-in long shape shared with the
  author's other wrappers, with columns `date` (period start, from the
  period-end `reference_date` and the series' periodicity), `series_id`,
  `value` and `unit` (the cube's unit-of-measure dimension). The default output
  is unchanged. `tidy` also works through `to_csv`, `to_excel`, `update_csv`,
  `new_observations`, `update_observations` and the CLI (`--tidy`).
- `get_observations(..., as_polars=True)`: return a `polars.DataFrame`; polars
  is an optional extra (`bpstat-pt-api[polars]`).
- `to_parquet()` and the `bpstat to-parquet` command; `pyarrow` is now a
  runtime dependency.

- Logging: the library now logs to the `bpstat` logger (silent by default via a
  `NullHandler`). Requests, HTTP status and timing, cache hits and expiries and
  each series fetched are logged at DEBUG; a summary per fetch, export and
  incremental update at INFO.
- CLI flags `--log-level` (colored console output on stderr, via `colorlog`;
  default `warning`, so output is unchanged) and `--log-file` (appends a full
  DEBUG log with timestamps), accepted with any subcommand. On a failed command
  the traceback goes to the log.
- `py.typed` marker, so type checkers use the package's inline annotations
  (PEP 561).
- `AGENTS.md` and `CLAUDE.md` with the contributor and agent conventions.
- `.github/workflows/publish.yml`: on a published GitHub release, checks that the
  tag, `pyproject.toml` and `CITATION.cff` versions agree, builds with uv and
  uploads to PyPI via Trusted Publishing.
- Tests that the version agrees across `pyproject.toml`, `CITATION.cff`,
  `bpstat.__version__` and the README citation, that `py.typed` ships, and that
  the CLI exits cleanly on an API error.
- `ty check` alongside mypy, in CI and pre-commit; `ty` joins the `typing`
  dependency group.

### Changed

- The repository was renamed from `fetch_bpstat_pt` to `bpstat-pt-api`, and the
  distribution from `bpstat` to `bpstat-pt-api`. The import name (`bpstat`) and
  the CLI command (`bpstat`) are unchanged. GitHub redirects the old URLs.
- The CLI now imports python-fire lazily inside `main()`, so importing
  `bpstat.__main__` no longer loads Fire.
- The CLI prints a one-line `Error: ...` message and exits with status 1 on a
  `BPStatError` or `ValueError`, instead of a traceback.
- Tooling aligned with the owner's reference wrapper (`eia-api`): the ruff rule
  set adds `DOC`, `PT`, `T10` and uses `TC` (was `TCH`), with fewer and narrower
  ignores; `docstring-code-format` is on; codespell is configured in
  `pyproject.toml`; interrogate also covers `tests/`; mypy no longer pins
  `python_version`; typing stubs moved to a `typing` dependency group, both
  groups installed by default (`[tool.uv] default-groups`).
- CI runs ruff, ruff format, codespell, deptry, interrogate, mypy, ty and pytest
  on Python 3.10, and pytest on 3.11 and 3.12.
- Pre-commit uses the upstream pre-commit-hooks, ruff and codespell hooks, and
  runs mypy and ty through uv.
- README restructured (Installation, Usage, Command line, Development,
  Citation, License). The quickstart no longer shows the removed
  `observations --output` flag; it uses `to-csv`.
- Removed the unused `dead`, `pytest-mock` and `pre-commit-hooks` dev
  dependencies.
- CI fails when test coverage drops below 95%: `fail_under = 95` in
  `[tool.coverage.report]`, which `uv run pytest` enforces (coverage was
  97.45% when the threshold was set).

### Fixed

- `BPStatClient(cache_dir="")` no longer caches in the current directory: any
  empty value (`None` or `""`) now turns the cache off, as in the other wrappers.
- `--start` given as a bare year (`bpstat observations 88877 --start 2026`) now
  filters by that year. Python Fire passes such values as ints, which pandas
  read as nanoseconds since 1970, so the filter kept every row. `observations`,
  `to-csv` and `to-excel` now hand `--start`/`--end` on as text, and the client
  also converts its bounds with `str()` before parsing.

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

[Unreleased]: https://github.com/hmorao95/bpstat-client/compare/v0.10.1...HEAD
[0.10.1]: https://github.com/hmorao95/bpstat-client/compare/v0.10.0...v0.10.1
[0.10.0]: https://github.com/hmorao95/bpstat-client/compare/v0.9.0...v0.10.0
[0.9.0]: https://github.com/hmorao95/bpstat-client/compare/v0.8.1...v0.9.0
[0.8.1]: https://github.com/hmorao95/bpstat-client/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/hmorao95/bpstat-client/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/hmorao95/bpstat-client/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/hmorao95/bpstat-client/compare/v0.5.2...v0.6.0
[0.5.2]: https://github.com/hmorao95/bpstat-client/compare/v0.5.1...v0.5.2
[0.5.1]: https://github.com/hmorao95/bpstat-client/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/hmorao95/bpstat-client/compare/v0.4.1...v0.5.0
[0.4.1]: https://github.com/hmorao95/bpstat-client/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/hmorao95/bpstat-client/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/hmorao95/bpstat-client/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/hmorao95/bpstat-client/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/hmorao95/bpstat-client/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/hmorao95/bpstat-client/releases/tag/v0.1.0
