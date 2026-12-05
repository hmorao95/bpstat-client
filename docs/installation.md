# Installation

Requires Python 3.12 or newer.

The package is not on PyPI yet, so install it from GitHub:

```bash
pip install git+https://github.com/hmorao95/bpstat-pt-api.git
```

Or, in a [uv](https://docs.astral.sh/uv/) project:

```bash
uv add git+https://github.com/hmorao95/bpstat-pt-api.git
```

To work on the package itself, clone it and let uv create the environment:

```bash
git clone https://github.com/hmorao95/bpstat-pt-api.git
cd bpstat-pt-api
uv sync
uv run bpstat domains
```

## Optional extras

`as_polars=True` needs [polars](https://pola.rs/), an optional extra:

```bash
uv add "bpstat-pt-api[polars] @ git+https://github.com/hmorao95/bpstat-pt-api.git"
```

`pyarrow` (Parquet export) and `openpyxl` (Excel export) are regular
dependencies.

## No API key

The BPstat API is public: no key or other secret is needed, for live use or for
the test suite.

## Building these docs

```bash
uv run --group docs sphinx-build docs docs/_build/html
```

Then open `docs/_build/html/index.html`. CI builds the site on every push and
pull request (with warnings as errors) and keeps the HTML as a downloadable
`docs-html` artifact of the run; it is not deployed.
