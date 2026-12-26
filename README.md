# bpstat-client
*This project is independent and not affiliated with or endorsed by Banco de Portugal.*
*It was built to make research data extraction from Banco de Portugal less burdensome and more reproducible: every request is rate-limited, logged and recorded with its provenance.*

[![Tests](https://github.com/hmorao95/bpstat-client/actions/workflows/ci.yml/badge.svg)](https://github.com/hmorao95/bpstat-client/actions/workflows/ci.yml)
[![Docs](https://github.com/hmorao95/bpstat-client/actions/workflows/docs.yml/badge.svg)](https://github.com/hmorao95/bpstat-client/actions/workflows/docs.yml)
[![PyPI](https://img.shields.io/pypi/v/bpstat-client.svg)](https://pypi.org/project/bpstat-client/)
[![Downloads](https://static.pepy.tech/badge/bpstat-client/month)](https://pepy.tech/projects/bpstat-client)
[![GitHub release](https://img.shields.io/github/v/release/hmorao95/bpstat-client)](https://github.com/hmorao95/bpstat-client/releases)
[![Python](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://img.shields.io/badge/mypy-checked-2a6db2.svg)](https://mypy-lang.org/)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit)](https://github.com/pre-commit/pre-commit)
[![zizmor](https://img.shields.io/badge/%F0%9F%8C%88-zizmor-white?labelColor=white)](https://zizmor.sh/)
![Keep a Changelog](https://img.shields.io/badge/changelog-Keep%20a%20Changelog-orange.svg)
![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)

A typed Python wrapper around the Banco de Portugal **BPstat**
([Statistics](https://bpstat.bportugal.pt/)) data API.

BPstat publishes thousands of economic and financial time series (budget
outturn, national accounts, prices, interest rates, external statistics, and
more) through a REST API that returns observations in the
[JSON-stat 2.0](https://json-stat.org/) format: a compact N-dimensional cube
that is awkward to consume directly. This wrapper handles that for you:

- Wraps the BPstat REST API: browse domains and datasets, resolve series
  metadata, and download observations.
- Parses the JSON-stat cube into tidy `pandas` DataFrames (`reference_date`,
  `value`), with optional date-range filtering, a wide pivot (one column per
  series), or extra columns per non-time dimension.
- Fetches each series in its own request, so a single-series cube collapses
  cleanly and values are never mis-attributed between series.
- Exports to CSV or Excel in one call, and updates a stored file incrementally:
  pull only new observations, plus recent ones that have been revised.
- Exposes typed models (`Domain`, `Dataset`, `Series`) and a fully typed
  client (strict `mypy` and `ty`, PEP 561 `py.typed`).
- Bilingual labels (`EN`/`PT`).

No API key required; the data is public.

## Installation

Python 3.12 or newer is required.

```bash
uv add bpstat-client
# or
pip install bpstat-client
```

Try it: list the statistical domains, then save a series (VAT, State budget
outturn) to a CSV you can open in Excel.

```bash
bpstat domains
bpstat to-csv vat.csv 88877
```

`vat.csv` now holds one row per `series_id, series_label, reference_date,
value`.

## Usage

Once installed you can call the library from your own scripts. Run these with
`uv run python your_script.py` (or `uv run python` for an interactive session).

`get_observations()` returns a [pandas](https://pandas.pydata.org/) DataFrame,
the standard table type for data work in Python.

```python
from bpstat import BPStatClient

# Use as a context manager so the HTTP session is closed for you.
with BPStatClient(lang="EN") as client:
    # Browse the catalogue: 75 domains, each grouping many series.
    client.get_domains()

    # Metadata for a single series (label, dataset, domains, last update).
    series = client.get_series_one(88877)

    # Tidy long DataFrame: series_id, series_label, reference_date, value.
    # 88877 is value added tax, 88878 the tax on oil products.
    client.get_observations([88877, 88878])

    # Just VAT since 2000, wide (one column per series id, indexed by date).
    client.get_observations(88877, start="2000", wide=True)

    # Keep the non-time dimensions as extra columns (unit, sector, ...).
    client.get_observations(88877, include_dimensions=True)

    # One-liner to CSV or Excel.
    client.to_csv("vat.csv", 88877)
    client.to_excel("vat.xlsx", [88877, 88878], start="2010", wide=True)
```

What the options mean:

- `series_ids` accepts a single id (`88877`) or a list, array, Series or set of
  ids (`[88877, 88878]`). A repeated id counts once; an empty list is an error.
  Ids are the numbers BPstat assigns to each series; find them with
  `bpstat domains` / `bpstat series ...` or on the
  [BPstat site](https://bpstat.bportugal.pt/).
- `lang` selects the label language, `"EN"` (default) or `"PT"`. It is set once
  on the client and applies to every request. Keep to one language for a stored
  file (see [Incremental updates](#incremental-updates)).
- `start` and `end` limit the date range, for example `start="2000-01"`. They
  accept a year, a quarter (`2000-Q1`), a month (`2000-01`, `200001` or
  `2000-M01`) or a date, and default to no bound. A partial
  `end` covers the whole period, so `end="2025"` includes all of 2025 (BPstat
  stamps observations at period end). A `start` after the `end` is an error.
- `wide=False` (the default) gives one row per observation, easy to filter and
  plot. `wide=True` gives one column per series id, handy for a side-by-side
  spreadsheet.
- `include_dimensions=False` (the default) keeps only `reference_date` and
  `value`. `include_dimensions=True` adds one column per non-time dimension, named
  by BPstat's number for it (`70` is the unit of measure, `40` the periodicity).
  Which columns there are depends on the dataset of each series.
  It cannot be combined with `wide=True`.
- Nothing is cached: every call goes to the API, and nothing is written to
  disk unless you export it.

## Request limits

BPstat publishes no request limit. Its
[API guide](https://bpstat.bportugal.pt/api/media/files/scripts/menu/api.html)
(read 5 December 2026) only asks users to avoid unnecessary requests, and a
firewall sits in front of the API. This client therefore sends at most **one
request per second** (`bpstat.client.RATE_LIMIT`).

Every request waits its turn: series-id chunks, each series of a multi-series
fetch, and retries. All clients in one Python process
share the same one-request-per-second budget; separate processes are not
coordinated, and the server may count them together by IP address.

Failed requests (HTTP 429 and 5xx, dropped connections) are retried up to four
times with a growing pause. A numeric `Retry-After` from the server is waited
out in full, up to two minutes; a longer one ends the retries.

To go slower, pass a lower rate; asking for more than one per second raises
`wrapkit.http.RateLimitError` (a `ValueError`), and `None` or `0` means the
default, not "no limit":

```python
BPStatClient(requests_per_second=0.5)  # one request every 2 s
BPStatClient(requests_per_second=2)  # RateLimitError
```

```bash
bpstat --requests-per-second 0.5 observations 88877
```

The limit has no daily quota, so `QuotaExhausted` is never raised.

## Command line

The CLI is generated from the library with
[python-fire](https://github.com/google/python-fire): each method becomes a
subcommand and each parameter becomes a flag, so there is no separate set of
options to learn. Run `bpstat --help` to see them all.

Inside a uv project the console script lives in `.venv`, so call it with
`uv run` (or activate the venv first). `python -m bpstat` works too:

```bash
uv run bpstat domains
```

To make the command available everywhere (outside this project, on your PATH),
install it as a uv tool once:

```bash
uv tool install .
bpstat domains
```

The examples below use the bare command; prefix them with `uv run` if you have
not installed the tool globally.

```bash
# List every statistical domain as {id: label}
bpstat domains

# Show metadata (label + description) for one or more series
bpstat series 88877 88878

# Stream a series to the terminal as CSV (with optional date range / wide pivot)
bpstat observations 88877 --start 2000 --wide

# Extract to a CSV or Excel file (path first, then the ids)
bpstat to-csv vat.csv 88877 88878
bpstat to-excel vat.xlsx 88877 --start 2010 --wide
bpstat to-parquet vat.parquet 88877 --tidy

# The tidy shape shared with the other wrappers (date, series_id, value, unit)
bpstat observations 88877 --tidy

# Incrementally update a CSV, then show only what a CSV is missing
bpstat update-csv tax.csv 88877 88878
bpstat new-observations tax.csv

# Portuguese labels: constructor flags go before the subcommand
bpstat --lang PT domains

# Progress on stderr, plus a full debug log (see Logging below)
bpstat to-csv vat.csv 88877 --log-level info --log-file bpstat.log
```

An API failure or invalid argument prints a one-line `Error: ...` message and
exits with status 1.

## Tidy output

`tidy=True` (opt-in; the default output is unchanged) returns the long shape
shared by the author's other API wrappers, so BPstat series stack with other
sources:

```python
client.get_observations([88877, 88878], tidy=True)
```

| Column | Content |
|---|---|
| `date` | Period **start**, `datetime64[ns]` (month → 1st, quarter → first month, year → 1 Jan) |
| `series_id` | BPstat series id, as a string |
| `value` | `float64` |
| `unit` | The series' "Unit of measure" dimension (`<NA>` when the cube has none) |

BPstat stamps observations at period end, so `date` is derived from
`reference_date` and the series' "Periodicity" dimension; daily, weekly or
unrecognised periodicities keep the date as is. A series whose early history
has a coarser frequency than its periodicity label (for example quarterly
observations in a "Monthly" series) gets the start of the labelled period.
Rows are sorted by `series_id`, then `date`. `tidy` cannot be combined with
`wide` or `include_dimensions`; it works with `to_csv`, `to_excel`,
`to_parquet`, `update_csv`, `new_observations` and the CLI's `--tidy`.

## Polars

`as_polars=True` returns a `polars.DataFrame` (also with `tidy=True`). polars
is an optional extra:

```bash
uv add "bpstat-client[polars]"
# or
pip install "bpstat-client[polars]"
```

## Parquet

```python
client.to_parquet("vat.parquet", 88877, tidy=True)  # returns the path written
```

`pyarrow` is a runtime dependency.

## Incremental updates

`update_observations()` keeps a stored dataset current without re-downloading
everything into your result each run:

- First run (no existing data) extracts the full history.
- Later runs read what you already have, compute the latest `reference_date`
  per series, and keep only the rows **newer** than that. Series that are not
  in the existing data yet are extracted in full.
- If nothing is newer, no rows are added.

`update_csv()` does this against a file for you: first run writes the full
history, later runs append the new month(s) and also pick up Banco de Portugal
revisions. For each series it re-checks the observations from `lookback_days`
(730, two years, by default) before the last stored date, or before today if that
date lies in the future, and overwrites stored values that have changed; older
stored history is left as it is. The update is wrapkit's `update_frame`: the file
has the same bytes on every run (`\n` line endings).

A series keeps to one label and one unit. If you run the update with another
`lang`, or Banco de Portugal renames or converts a series, its whole history is
compared with the file, and a warning in the log names the series (the command line
prints it; in Python, see Logging). A new unit (tidy shape) then replaces the old one
in every row, which count as revised. A new label alone is not a revision: it is
written to every row the next time the file changes. Series that are not refreshed in
that run keep their labels, and so do stored dates that BPstat no longer gives. The
long shape has no unit, so a conversion is noticed there only if the label changes
too.

With `include_dimensions=True` you can add a series of another dataset, with other
dimensions: the file gets its columns, empty in the other rows. A file made with
`include_dimensions` switched the other way, or a stored series whose own dimensions
have changed, raises `wrapkit.incremental.SchemaChangeError` instead of mixing rows.

```python
from bpstat import BPStatClient

client = BPStatClient()

# First run writes everything; later runs add what's new or revised.
client.update_csv("tax.csv", [88877, 88878])
changed = client.update_csv("tax.csv")  # returns the rows added or revised
```

`update_observations()` does the strictly-newer step on in-memory DataFrames
(it does not look back for revisions). `existing` accepts a long-format DataFrame, a path to a CSV written
by this library, or `None` for a first run; the series to refresh are taken
from `existing` unless you pass `series_ids` explicitly.

> BPstat's dataset endpoint ignores server-side date filters, so the full
> series is fetched over the wire and trimmed client-side; the saving is in the
> rows returned/appended, not in bandwidth.

### Just the new rows

If you keep your data somewhere other than a CSV, `new_observations()` is the
file-free building block: give it what you already have and it returns *only*
the rows you are missing (newer dates for series you track, plus every row of
series you have never extracted).

```python
have = my_store.load()  # any long DataFrame with [series_id, reference_date, value]
missing = client.new_observations(have)
my_store.append(missing)
```

This works on the long format; each stored series is assumed contiguous up
to its latest date (gaps below that maximum are not backfilled). Pass
`tidy=True` to `update_csv`, `new_observations` or `update_observations` to keep
a file in the tidy shape instead (the cutoff then applies to `date`); use the
same shape for a given file.

See `examples/quickstart.py` for a runnable,
commented walkthrough (`uv run python examples/quickstart.py`).

## What's available

The full BPstat catalogue: **75 statistical domains** (December 2026) covering
thousands of series, updated on the Bank's schedule. A few examples to get started:

| Domain | Examples |
|---|---|
| Budget Outturn | Value added tax (`88877`), Personal income tax (`88899`), Corporate income tax (`88900`), Tax on oil products (`88878`) |
| Prices | Consumer price index, Harmonised index of consumer prices |
| National accounts | GDP and main expenditure components |
| Monetary & financial | Interest rates, deposits, loans |
| External statistics | Balance of payments, international investment position |

Run `bpstat domains` for the full list of domains, then use the
[BPstat site](https://bpstat.bportugal.pt/) or `bpstat series <ids>` to find the
numeric ids of the series you want.

`bpstat series <ids>` prints the label and description of each series: check them
before you use a number, as the tidy and wide shapes hold the id only. The four tax
series above are totals for the **year to date**: each month holds the revenue since
January, so take differences within the year to get monthly revenue. Only the
description says so, not the label or the unit.

## Logging

The library logs to the `bpstat` logger and stays silent until you attach a
handler. Each request (path, query, HTTP status and elapsed time) and
each series fetched go out at `DEBUG`; one summary line per fetch,
file export or incremental update goes out at `INFO`. The API needs no key, so
there is nothing secret in the logs.

```python
import logging

logging.basicConfig(format="%(asctime)s %(name)s %(levelname)s %(message)s")
logging.getLogger("bpstat").setLevel(logging.INFO)
```

On the command line, two flags work with any subcommand (before or after it):

```bash
# Colored log lines on stderr; stdout keeps only the command's output
bpstat observations 88877 --log-level info

# Also append a full DEBUG log with timestamps
bpstat update-csv tax.csv 88877 --log-file bpstat.log
```

`--log-level` takes `debug`, `info`, `warning` (the default, which keeps the
CLI quiet) or `error`. When a command fails, the short error is printed as before
and the full traceback goes to the log (visible with `--log-level debug`, always
kept in `--log-file`).

## Documentation

A Sphinx site (installation, usage guide, API reference generated from the
docstrings, glossary and changelog) lives in `docs/`. Documentation: build
locally with `uv run --group docs sphinx-build docs docs/_build/html`, then open
`docs/_build/html/index.html`. CI (`.github/workflows/docs.yml`) builds it on
every push and pull request, with warnings treated as errors, and publishes it
to <https://hmorao95.github.io/bpstat-client/> from `main`.

## Layout

<!-- docs-layout-start -->

The package follows the [layout shared by every wrapkit-based
wrapper](https://github.com/hmorao95/wrapkit#wrapper-layout): `client.py` is
the only module that makes HTTP requests and `cli.py` holds the command line
and its entry point `bpstat.cli:cli`.

```text
src/bpstat/
  __init__.py         A typed Python wrapper for the Banco de Portugal BPstat
                      statistics API.
  __main__.py         Run the `bpstat` command line with `python -m bpstat`.
  cli.py              Command-line interface for the `bpstat` package, powered
                      by python-fire.
  client.py           HTTP client for the Banco de Portugal BPstat data API.
  exceptions.py       Exception types raised by the `bpstat` package.
  jsonstat.py         Parsing helpers for the JSON-stat 2.0 payloads returned
                      by BPstat.
  models.py           Typed data models for BPstat API resources.
tests/
  __init__.py         Test suite for the bpstat package.
  conftest.py         Shared pytest fixtures and sample payloads for the bpstat
                      test-suite.
  test_cli.py         Tests for the fire-powered `bpstat` CLI in `bpstat.cli`.
  test_client.py      Tests for `bpstat.BPStatClient` using mocked HTTP
                      responses.
  test_exceptions.py  Tests for the exception types in `bpstat.exceptions`.
  test_features.py    Tests for date filtering, wide pivot, exports, and
                      response caching.
  test_jsonstat.py    Tests for the JSON-stat 2.0 parser in `bpstat.jsonstat`.
  test_logging.py     Tests for the library's logging and the CLI's
                      `--log-level` / `--log-file`.
  test_metadata.py    Packaging metadata checks: versions agree and the package
                      ships typed.
  test_models.py      Tests for the typed data models in `bpstat.models`.
  test_rate_limit.py  Tests for the request limit: one shared throttle gates
                      every request.
  test_tidy_io.py     Tests for the tidy shape, polars output, Parquet export
                      and tidy updates.
  test_update.py      Tests for incremental extraction via
                      `BPStatClient.update_observations`.
docs/                 Sphinx site.
```

<!-- docs-layout-end -->

## Development

See AGENTS.md for the conventions and the full quality gate, which
CI (`.github/workflows/ci.yml`) runs on every push and pull request:

```bash
uv sync                                                 # .venv with the dev + typing groups
uv run ruff check .                                     # lint
uv run ruff format --check .                            # formatting
uv run codespell src tests docs README.md CHANGELOG.md  # spelling
uv run deptry src                                       # dependency hygiene
uv run interrogate -c pyproject.toml src tests          # docstring coverage >= 95%
uv run mypy                                             # strict type checking
uv run ty check                                         # second type checker
uv run pytest                                           # tests + coverage
uv run --group docs sphinx-build -W -b html docs docs/_build/html  # docs site
```

The tests stub every HTTP call with [`responses`](https://github.com/getsentry/responses)
and never touch the BPstat API.

[pre-commit](https://pre-commit.com/) runs ruff, codespell, mypy, ty and the
standard file hygiene checks on every commit:

```bash
uvx pre-commit install       # one-time, enables the git hook
uvx pre-commit run --all-files
```

Build the sdist and wheel with `uv build`. Release notes are kept in
CHANGELOG.md (Keep a Changelog format).

In a clone, `uv sync` uses Python 3.12, set in `.python-version` (uv downloads
it if needed). Python 3.12 is the minimum supported version.

## Citation

If you use this package, please cite it (see CITATION.cff):

> Morão, H. (2026). *bpstat-client* (version 0.10.1). https://pypi.org/project/bpstat-client/

Please also credit the underlying data source, BPstat (Banco de Portugal).

## Data and terms

The MIT License covers this code only, not the data. The data come from Banco
de Portugal through BPstat (<https://bpstat.bportugal.pt>). BPstat's legal
notice (<https://bpstat.bportugal.pt/avisos-legais>, copyright section, read
5 December 2026) states that use of information obtained directly from BPstat
is free, subject to two conditions:

- distribute or reproduce it accurately and name Banco de Portugal as the
  source;
- if you modify it, say so explicitly.

For example: "Source: Banco de Portugal, BPstat". This repository ships no data.
Not affiliated with or endorsed by Banco de Portugal.
