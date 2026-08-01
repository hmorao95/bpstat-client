"""Command-line interface for the :mod:`bpstat` package.

Examples:
    List domains::

        bpstat domains

    Download observations to CSV::

        bpstat observations 88877 88878 --output out.csv
"""

from __future__ import annotations

import argparse
import sys

from bpstat.client import BPStatClient


def _cmd_domains(client: BPStatClient, _args: argparse.Namespace) -> int:
    """Print every domain as ``id<TAB>label``."""
    # Tab-separated so the output stays easy to pipe into cut/awk.
    for domain in client.get_domains():
        sys.stdout.write(f"{domain.id}\t{domain.label}\n")
    return 0


def _cmd_series(client: BPStatClient, args: argparse.Namespace) -> int:
    """Print metadata for the requested series ids."""
    for series in client.get_series(args.series_ids):
        sys.stdout.write(f"{series.id}\t{series.label}\n\t{series.description}\n")
    return 0


def _cmd_observations(client: BPStatClient, args: argparse.Namespace) -> int:
    """Fetch observations and write them to CSV (file or stdout)."""
    frame = client.get_observations(args.series_ids, include_dimensions=args.dimensions)
    if args.output:
        frame.to_csv(args.output, index=False)
        # Progress goes to stderr so it never pollutes piped CSV on stdout.
        sys.stderr.write(f"Wrote {len(frame)} rows to {args.output}\n")
    else:
        # No path given: stream the CSV to stdout for piping/redirection.
        frame.to_csv(sys.stdout, index=False)
    return 0


def _build_parser() -> argparse.ArgumentParser:
    """Construct the argument parser for the CLI."""
    parser = argparse.ArgumentParser(prog="bpstat", description=__doc__)
    parser.add_argument("--lang", default="EN", help="Label language (EN or PT).")
    # Each subcommand attaches its handler via set_defaults(func=...); main()
    # then dispatches on that, so adding a command needs no central switch.
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("domains", help="List statistical domains.").set_defaults(
        func=_cmd_domains
    )

    series = sub.add_parser("series", help="Show metadata for series ids.")
    series.add_argument("series_ids", type=int, nargs="+")
    series.set_defaults(func=_cmd_series)

    obs = sub.add_parser("observations", help="Download observations as CSV.")
    obs.add_argument("series_ids", type=int, nargs="+")
    obs.add_argument("-o", "--output", help="Output CSV path (default: stdout).")
    obs.add_argument(
        "--dimensions",
        action="store_true",
        help="Include one column per non-time dimension.",
    )
    obs.set_defaults(func=_cmd_observations)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point for the ``bpstat`` console script.

    Args:
        argv: Optional argument list (defaults to ``sys.argv``).

    Returns:
        Process exit code.
    """
    args = _build_parser().parse_args(argv)
    # Context manager guarantees the HTTP session is closed on every exit path.
    with BPStatClient(lang=args.lang) as client:
        # `func` was set by the chosen subparser's set_defaults(func=...).
        func = args.func
        return int(func(client, args))


if __name__ == "__main__":
    raise SystemExit(main())
