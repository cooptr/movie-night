"""movie-night: pick something to watch from a Letterboxd watchlist.

    python main.py <username> [--count N] [--from YEAR] [--to YEAR] [--seed N]
"""

from __future__ import annotations

import argparse
import asyncio
import random
import sys

from scrape import Film, WatchlistError, fetch_watchlist


def pick(films: list[Film], count: int = 1, year_from: int | None = None, year_to: int | None = None,
         rng: random.Random | None = None) -> list[Film]:
    """Up to `count` different random films, optionally within a year range."""
    rng = rng or random.Random()
    pool = [
        f for f in films
        if (year_from is None or (f.year is not None and f.year >= year_from))
        and (year_to is None or (f.year is not None and f.year <= year_to))
    ]
    return rng.sample(pool, min(count, len(pool)))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="movie-night",
        description="Pick something to watch from a public Letterboxd watchlist.",
    )
    parser.add_argument("username", help="Letterboxd username whose watchlist to pick from")
    parser.add_argument("-n", "--count", type=int, default=1, help="how many films to suggest (default: 1)")
    parser.add_argument("--from", dest="year_from", type=int, metavar="YEAR", help="only films released in or after YEAR")
    parser.add_argument("--to", dest="year_to", type=int, metavar="YEAR", help="only films released in or before YEAR")
    parser.add_argument("--seed", type=int, help="random seed, to get the same picks again")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.count < 1:
        print("--count must be at least 1.", file=sys.stderr)
        return 2
    if args.year_from is not None and args.year_to is not None and args.year_from > args.year_to:
        print("--from must not be later than --to.", file=sys.stderr)
        return 2

    print(f"Reading {args.username}'s watchlist…", file=sys.stderr)
    try:
        films = asyncio.run(fetch_watchlist(args.username))
    except WatchlistError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    picks = pick(films, args.count, args.year_from, args.year_to, random.Random(args.seed))
    if not picks:
        print(f"None of the {len(films)} films on the watchlist match those years.", file=sys.stderr)
        return 1

    print(f"{len(films)} films on the watchlist. Tonight's pick{'s' if len(picks) > 1 else ''}:\n")
    for film in picks:
        print(f"  {film}\n  {film.url}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
