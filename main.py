"""movie-night: find films that are on several people's Letterboxd watchlists.

    python main.py USER [USER ...] [--min K] [--pick N] [--from YEAR] [--to YEAR] [--seed N]
"""

from __future__ import annotations

import argparse
import asyncio
import random
import sys
from dataclasses import dataclass

from scrape import Film, WatchlistError, fetch_watchlists


@dataclass(frozen=True)
class Match:
    film: Film
    users: tuple[str, ...]  # whose watchlists it's on, in the order they were given


def common_films(watchlists: dict[str, list[Film]], min_users: int | None = None) -> list[Match]:
    """Films on at least `min_users` of the watchlists (default: all of them).

    Films are matched by their Letterboxd link, so remakes and films that
    share a title stay separate. Sorted by how many people want it, then title.
    """
    min_users = len(watchlists) if min_users is None else min_users
    found: dict[str, tuple[Film, list[str]]] = {}
    for user, films in watchlists.items():
        for film in films:
            key = film.url.rstrip("/").lower() or film.title.lower()
            entry = found.setdefault(key, (film, []))
            if user not in entry[1]:
                entry[1].append(user)
    matches = [Match(film, tuple(users)) for film, users in found.values() if len(users) >= min_users]
    return sorted(matches, key=lambda m: (-len(m.users), m.film.title.lower(), m.film.year or 0))


def most_shared(watchlists: dict[str, list[Film]]) -> int:
    """The largest number of watchlists any one film is on."""
    best = common_films(watchlists, 1)
    return len(best[0].users) if best else 0


def in_years(film: Film, year_from: int | None, year_to: int | None) -> bool:
    if year_from is None and year_to is None:
        return True
    return film.year is not None and (year_from is None or film.year >= year_from) and (year_to is None or film.year <= year_to)


def pick(items: list, count: int = 1, rng: random.Random | None = None) -> list:
    """Up to `count` different random items."""
    rng = rng or random.Random()
    return rng.sample(items, min(count, len(items)))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="movie-night",
        description="Find films that are on several people's public Letterboxd watchlists.",
    )
    parser.add_argument("usernames", nargs="+", metavar="USER", help="Letterboxd usernames (two or more to compare)")
    parser.add_argument("--min", dest="min_users", type=int, metavar="K",
                        help="films on at least K of the watchlists (default: all of them)")
    parser.add_argument("-p", "--pick", type=int, metavar="N", help="pick N random films from the matches instead of listing them all")
    parser.add_argument("--from", dest="year_from", type=int, metavar="YEAR", help="only films released in or after YEAR")
    parser.add_argument("--to", dest="year_to", type=int, metavar="YEAR", help="only films released in or before YEAR")
    parser.add_argument("--seed", type=int, help="random seed for --pick, to get the same picks again")
    return parser


def _dedupe(usernames: list[str]) -> list[str]:
    seen, out = set(), []
    for name in (u.strip().strip("/") for u in usernames):
        if name.lower() not in seen:
            seen.add(name.lower())
            out.append(name)
    return out


def _join(names) -> str:
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    users = _dedupe(args.usernames)
    n = len(users)
    min_users = n if args.min_users is None else args.min_users

    # Check everything that doesn't need the network first.
    if not 1 <= min_users <= n:
        print(f"--min must be between 1 and the number of users ({n}).", file=sys.stderr)
        return 2
    if args.pick is not None and args.pick < 1:
        print("--pick must be at least 1.", file=sys.stderr)
        return 2
    if args.year_from is not None and args.year_to is not None and args.year_from > args.year_to:
        print("--from must not be later than --to.", file=sys.stderr)
        return 2

    print(f"Reading {_join(users)}'s watchlist{'s' if n > 1 else ''}…", file=sys.stderr)
    try:
        watchlists = asyncio.run(fetch_watchlists(users))
    except WatchlistError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    counts = ", ".join(f"{u} {len(f)}" for u, f in watchlists.items())
    print(f"Watchlist sizes: {counts}.", file=sys.stderr)

    matches = [m for m in common_films(watchlists, min_users) if in_years(m.film, args.year_from, args.year_to)]
    scope = "the watchlist" if n == 1 else "both watchlists" if n == 2 and min_users == 2 \
        else f"all {n} watchlists" if min_users == n else f"at least {min_users} of {n} watchlists"
    years = "" if args.year_from is None and args.year_to is None else \
        f" from {args.year_from or '…'} to {args.year_to or '…'}"

    if not matches:
        print(f"No films{years} are on {scope}.", file=sys.stderr)
        in_range = {u: [f for f in films if in_years(f, args.year_from, args.year_to)] for u, films in watchlists.items()}
        best = most_shared(in_range)
        if n > 1 and 1 < best < min_users:
            print(f"The most any film is shared is {best} of {n} watchlists; try --min {best}.", file=sys.stderr)
        return 1

    show_users = min_users < n
    if args.pick is not None:
        chosen = pick(matches, args.pick, random.Random(args.seed))
        print(f"{len(matches)} film{'s' if len(matches) != 1 else ''}{years} on {scope}. "
              f"Tonight's pick{'s' if len(chosen) > 1 else ''}:\n")
    else:
        chosen = matches
        print(f"{len(matches)} film{'s' if len(matches) != 1 else ''}{years} on {scope}:\n")

    for m in chosen:
        print(f"  {m.film}")
        if show_users:
            print(f"  on {len(m.users)}: {_join(m.users)}")
        print(f"  {m.film.url}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
