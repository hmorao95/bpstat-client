# bpstat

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
