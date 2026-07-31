# bpstat

[![CI](https://github.com/hmorao95/fetch_bpstat_pt/actions/workflows/ci.yml/badge.svg)](https://github.com/hmorao95/fetch_bpstat_pt/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://img.shields.io/badge/mypy-checked-2a6db2)](https://mypy-lang.org/)

A typed Python wrapper for the [Banco de Portugal **BPstat**](https://bpstat.bportugal.pt/)
statistics API. It resolves series metadata, downloads observations, and parses
the JSON-stat 2.0 payloads into tidy [pandas](https://pandas.pydata.org/)
DataFrames.

Managed with [uv](https://docs.astral.sh/uv/) and linted with
[ruff](https://docs.astral.sh/ruff/).

## Install

```bash
uv sync
```

## Library usage

```python
from bpstat import BPStatClient

with BPStatClient(lang="EN") as client:
    # Discover
    domains = client.get_domains()

    # Metadata
    series = client.get_series_one(88877)
    print(series.label, series.dataset_id, series.domain_ids)

    # Observations -> tidy DataFrame (series_id, series_label, reference_date, value)
    df = client.get_observations([88877, 88878])
    print(df.head())
```

Every method returns typed models (`Domain`, `Dataset`, `Series`) or a
`pandas.DataFrame`. HTTP failures raise `BPStatHTTPError`; unknown series raise
`SeriesNotFoundError`.

## Command line

```bash
uv run bpstat domains
uv run bpstat series 88877 88878
uv run bpstat observations 88877 88878 --output vat.csv
```

## Development

```bash
uv sync                 # install project + dev dependencies
uv run ruff check .     # lint
uv run ruff format .    # format
uv run mypy             # type-check
uv run pytest           # tests (offline; HTTP is mocked)
```

## How it works

BPstat serves observations in [JSON-stat 2.0](https://json-stat.org/): values
live in one flat array whose position encodes the coordinate in an
N-dimensional cube (row-major, last dimension fastest). `get_observations`
resolves each series' domain and dataset, fetches the cube, and unrolls it into
long format via `bpstat.jsonstat.jsonstat_to_dataframe`.
```
