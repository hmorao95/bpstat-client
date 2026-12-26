# Usage

## Browse, then fetch

{py:class}`~bpstat.BPStatClient` walks the catalogue with
{py:meth}`~bpstat.BPStatClient.get_domains` and
{py:meth}`~bpstat.BPStatClient.get_datasets`, resolves series metadata with
{py:meth}`~bpstat.BPStatClient.get_series` and
{py:meth}`~bpstat.BPStatClient.get_series_one`, and downloads observations with
{py:meth}`~bpstat.BPStatClient.get_observations`.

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
```

What the options mean:

- `series_ids` accepts a single id (`88877`) or a list, array, Series or set of
  ids (`[88877, 88878]`). A repeated id counts once; an empty list is an error. Ids
  are the numbers BPstat assigns to each series; find them with
  `bpstat domains` / `bpstat series ...` or on the
  [BPstat site](https://bpstat.bportugal.pt/). `bpstat series <ids>` prints the
  description too: the State budget tax series of these examples are totals for
  the year to date, which only the description says.
- `lang` selects the label language, `"EN"` (default) or `"PT"`. It is set once
  on the client and applies to every request. Keep to one language for a stored
  file (see Incremental updates below).
- `start` and `end` limit the date range, for example `start="2000-01"`. They
  accept a year, a quarter (`2000-Q1`), a month (`2000-01`, `200001` or
  `2000-M01`) or a date, and default to no bound. A partial
  `end` covers the whole period, so `end="2025"` includes all of 2025 (BPstat
  stamps observations at period end). A `start` after the `end` is an error.
- `wide=False` (the default) gives one row per observation; `wide=True` gives
  one column per series id.
- `include_dimensions=True` adds one column per non-time dimension, named by
  BPstat's number for it (`70` is the unit of measure, `40` the periodicity). Which
  columns there are depends on the dataset of each series. It cannot be combined
  with `wide=True`.

Each series is fetched in its own request, so a single-series cube collapses
cleanly and values are never mis-attributed between series. The raw cube is
available from {py:meth}`~bpstat.BPStatClient.get_dataset_jsonstat` (ten series
at most, as BPstat gives no more in one answer), and
{py:func}`~bpstat.jsonstat_to_dataframe` parses any JSON-stat 2.0 dataset.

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
unrecognised periodicities keep the date as is. Rows are sorted by `series_id`,
then `date`. `tidy` cannot be combined with `wide` or `include_dimensions`; it
works with `to_csv`, `to_excel`, `to_parquet`, `update_csv`,
`new_observations` and the CLI's `--tidy`.

## Polars

`as_polars=True` returns a `polars.DataFrame` (also with `tidy=True`). Install
the optional extra first (see {doc}`installation`).

## Export

```python
client.to_csv("vat.csv", 88877)
client.to_excel("vat.xlsx", [88877, 88878], start="2010", wide=True)
client.to_parquet("vat.parquet", 88877, tidy=True)  # returns the path written
```

## Incremental updates

{py:meth}`~bpstat.BPStatClient.update_csv` keeps a stored file current: the
first run writes the full history, later runs read what the file holds and, for
each series, re-check the observations from `lookback_days` (730, two years, by
default) before its latest stored date, or before today if that date lies in the
future. New dates are appended and values Banco de Portugal has revised overwrite
the stored ones; older stored history is left as it is. Series not yet in the file
are extracted in full; if nothing is new or revised, the file is not touched. The
update is wrapkit's `update_frame`: the file has the same bytes on every run (`\n`
line endings).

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

{py:meth}`~bpstat.BPStatClient.update_observations` does the strictly-newer
step on in-memory DataFrames (it does not look back for revisions). `existing` accepts a long-format
DataFrame, a path to a CSV written by this library, or `None` for a first run;
the series to refresh are taken from `existing` unless you pass `series_ids`
explicitly.

If you keep your data somewhere other than a CSV,
{py:meth}`~bpstat.BPStatClient.new_observations` returns *only* the rows you
are missing (newer dates for series you track, plus every row of series you
have never extracted):

```python
have = my_store.load()  # any long DataFrame with [series_id, reference_date, value]
missing = client.new_observations(have)
my_store.append(missing)
```

Each stored series is assumed contiguous up to its latest date (gaps below that
maximum are not backfilled). Pass `tidy=True` to `update_csv`,
`new_observations` or `update_observations` to keep a file in the tidy shape
instead (the cutoff then applies to `date`); use the same shape for a given
file.

```{note}
BPstat's dataset endpoint ignores server-side date filters, so the full series
is fetched over the wire and trimmed client-side; the saving is in the rows
returned/appended, not in bandwidth.
```

## Request limits

BPstat publishes no request limit. Its
[API guide](https://bpstat.bportugal.pt/api/media/files/scripts/menu/api.html)
(read 5 December 2026) only asks users to avoid unnecessary requests, and a
firewall sits in front of the API. This client therefore sends at most **one
request per second** (`bpstat.client.RATE_LIMIT`).

Every request waits its turn: series-id chunks, each series of a multi-series
fetch, and retries. Nothing is cached, so every call goes to the API. All
clients in one Python process share the same one-request-per-second budget;
separate processes are not coordinated, and the server may count them together
by IP address.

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

## Errors

Every package error derives from {py:class}`~bpstat.BPStatError`. A
non-success HTTP response raises {py:class}`~bpstat.BPStatHTTPError` (with
`status_code` and `url` attributes), and a series id with no metadata raises
{py:class}`~bpstat.SeriesNotFoundError`.

## Logging

The library logs to the `bpstat` logger and stays silent until you attach a
handler. Each request (path, query, HTTP status and elapsed time) and
each series fetched go out at `DEBUG`; one summary line per
fetch, file export or incremental update goes out at `INFO`. The API needs no
key, so there is nothing secret in the logs.

```python
import logging

logging.basicConfig(format="%(asctime)s %(name)s %(levelname)s %(message)s")
logging.getLogger("bpstat").setLevel(logging.INFO)
```

## Command line

The CLI is generated from the library with python-fire: each method becomes a
subcommand and each parameter a flag. Run `bpstat --help` to see them all
(`python -m bpstat` works too; inside a uv project, prefix with `uv run`).

```bash
# List every statistical domain as {id: label}
bpstat domains

# Show metadata (label + description) for one or more series
bpstat series 88877 88878

# Stream a series to the terminal as CSV (with optional date range / wide pivot)
bpstat observations 88877 --start 2000 --wide

# Extract to a CSV, Excel or Parquet file (path first, then the ids)
bpstat to-csv vat.csv 88877 88878
bpstat to-excel vat.xlsx 88877 --start 2010 --wide
bpstat to-parquet vat.parquet 88877 --tidy

# Incrementally update a CSV, then show only what a CSV is missing
bpstat update-csv tax.csv 88877 88878
bpstat new-observations tax.csv

# Portuguese labels: constructor flags go before the subcommand
bpstat --lang PT domains
```

Two logging flags work with any subcommand (before or after it):

```bash
# Colored log lines on stderr; stdout keeps only the command's output
bpstat observations 88877 --log-level info

# Also append a full DEBUG log with timestamps
bpstat update-csv tax.csv 88877 --log-file bpstat.log
```

`--log-level` takes `debug`, `info`, `warning` (the default, which keeps the
CLI quiet) or `error`. An API failure or invalid argument prints a one-line
`Error: ...` message and exits with status 1; the full traceback goes to the
log (visible with `--log-level debug`, always kept in `--log-file`).
