# bpstat-pt-api

A typed Python wrapper around the Banco de Portugal **BPstat**
([Statistics](https://bpstat.bportugal.pt/)) data API.

BPstat publishes thousands of economic and financial time series (budget
outturn, national accounts, prices, interest rates, external statistics, and
more) through a REST API that returns observations in the
[JSON-stat 2.0](https://json-stat.org/) format: a compact N-dimensional cube
that is awkward to consume directly. This wrapper browses domains and datasets,
resolves series metadata, and parses the cubes into tidy
[pandas](https://pandas.pydata.org/) DataFrames, with date filtering, a wide
pivot, CSV/Excel/Parquet export, incremental updates, an optional on-disk cache
and a [python-fire](https://github.com/google/python-fire) command-line
interface. Labels come in English or Portuguese. No API key is required; the
data is public.

```python
from bpstat import BPStatClient

with BPStatClient(lang="EN") as client:
    client.get_domains()  # the statistical domains
    client.get_observations(88877, start="2000")  # VAT, State budget outturn
```

The import name is `bpstat`; the distribution is `bpstat-pt-api`.

```{toctree}
:maxdepth: 2
:caption: Guide

installation
usage
```

```{toctree}
:maxdepth: 2
:caption: Reference

api
glossary
changelog
```
