"""Fetches and parses public Letterboxd watchlists.

Pages are fetched concurrently over one shared aiohttp session, a few at a
time and with a short random pause between requests, to stay polite to
Letterboxd.
"""

from __future__ import annotations

import asyncio
import math
import random
import re
from dataclasses import dataclass

import aiohttp
from bs4 import BeautifulSoup

BASE_URL = "https://letterboxd.com"
FILMS_PER_PAGE = 28

HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept-Language": "en-US,en;q=0.5",
}


@dataclass(frozen=True)
class Film:
    title: str
    year: int | None
    url: str

    def __str__(self) -> str:
        return f"{self.title} ({self.year})" if self.year else self.title


class WatchlistError(Exception):
    """Base class for everything that can go wrong fetching a watchlist."""


class UserNotFound(WatchlistError):
    pass


class WatchlistUnavailable(WatchlistError):
    """The watchlist is private, blocked, or not a watchlist page."""


class RateLimited(WatchlistError):
    pass


class NetworkError(WatchlistError):
    pass


class EmptyWatchlist(WatchlistError):
    pass


# ---- parsing ---------------------------------------------------------------

_NAME_WITH_YEAR = re.compile(r"^(.*) \((\d{4})\)$")


def parse_films(html: str, base_url: str = BASE_URL) -> list[Film]:
    """Every film on one watchlist page."""
    soup = BeautifulSoup(html, "html.parser")
    films = []
    for poster in soup.select("[data-item-full-display-name]"):
        name = poster.get("data-item-name") or poster["data-item-full-display-name"]
        match = _NAME_WITH_YEAR.match(name)
        title, year = (match.group(1), int(match.group(2))) if match else (name, None)
        link = poster.get("data-item-link") or poster.get("data-target-link") or ""
        films.append(Film(title=title, year=year, url=base_url + link if link.startswith("/") else link))
    return films


def parse_page_count(html: str) -> int:
    """How many pages the watchlist has, from page 1.

    Uses the highest page number in the pagination links, falling back to
    the "N titles" count at 28 films per page.
    """
    soup = BeautifulSoup(html, "html.parser")
    pages = [int(a.get_text(strip=True)) for a in soup.select(".paginate-page a") if a.get_text(strip=True).isdigit()]
    if pages:
        return max(pages)
    return max(1, math.ceil(watchlist_count(html) / FILMS_PER_PAGE))


def watchlist_count(html: str) -> int:
    """The "N titles" number on a watchlist page, or 0 if it isn't shown."""
    count = BeautifulSoup(html, "html.parser").select_one(".js-watchlist-count")
    digits = re.sub(r"\D", "", count.get_text()) if count else ""
    return int(digits) if digits else 0


def is_watchlist_page(html: str) -> bool:
    soup = BeautifulSoup(html, "html.parser")
    return soup.select_one(".js-watchlist-count") is not None or soup.select_one("[data-item-full-display-name]") is not None


# ---- fetching --------------------------------------------------------------


async def fetch_page(
    session: aiohttp.ClientSession,
    url: str,
    sem: asyncio.Semaphore,
    delay: tuple[float, float] = (0.5, 1.5),
) -> str:
    """One page's HTML. Raises a WatchlistError subclass on failure."""
    async with sem:
        if delay[1] > 0:
            await asyncio.sleep(random.uniform(*delay))
        try:
            async with session.get(url, headers=HEADERS) as response:
                if response.status == 200:
                    return await response.text()
                if response.status == 404:
                    raise UserNotFound(f"No Letterboxd watchlist at {url} (check the username).")
                if response.status == 429:
                    raise RateLimited("Letterboxd is rate limiting requests; try again in a few minutes.")
                if response.status in (401, 403):
                    raise WatchlistUnavailable(f"Letterboxd refused access to {url} (status {response.status}).")
                raise NetworkError(f"Letterboxd returned status {response.status} for {url}.")
        except asyncio.TimeoutError as e:
            raise NetworkError(f"Timed out fetching {url}.") from e
        except aiohttp.ClientError as e:
            raise NetworkError(f"Network error fetching {url}: {e}") from e


async def fetch_watchlist(
    username: str,
    *,
    base_url: str = BASE_URL,
    concurrency: int = 5,
    timeout: float = 20.0,
    delay: tuple[float, float] = (0.5, 1.5),
) -> list[Film]:
    """Every film on a user's public watchlist, in watchlist order."""
    return (await fetch_watchlists([username], base_url=base_url, concurrency=concurrency,
                                   timeout=timeout, delay=delay))[_clean(username)]


async def fetch_watchlists(
    usernames: list[str],
    *,
    base_url: str = BASE_URL,
    concurrency: int = 5,
    timeout: float = 20.0,
    delay: tuple[float, float] = (0.5, 1.5),
) -> dict[str, list[Film]]:
    """Several users' watchlists, keyed by username.

    All users share one session and one concurrency limit, so asking for
    more people doesn't mean more simultaneous requests to Letterboxd.
    If any watchlist fails, its error is raised.
    """
    names = [_clean(u) for u in usernames]
    for name in names:
        if not re.fullmatch(r"[A-Za-z0-9_]+", name):
            raise UserNotFound(f"'{name}' isn't a valid Letterboxd username.")

    sem = asyncio.Semaphore(concurrency)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:
        results = await asyncio.gather(*(_fetch_one(session, sem, n, base_url, delay) for n in names))
    return dict(zip(names, results))


def _clean(username: str) -> str:
    return username.strip().strip("/")


async def _fetch_one(
    session: aiohttp.ClientSession,
    sem: asyncio.Semaphore,
    username: str,
    base_url: str,
    delay: tuple[float, float],
) -> list[Film]:
    page_url = f"{base_url}/{username}/watchlist/page/{{}}/"
    first = await fetch_page(session, page_url.format(1), sem, delay=(0, 0))
    if not is_watchlist_page(first):
        raise WatchlistUnavailable(f"{username}'s watchlist isn't public or couldn't be read.")

    pages = parse_page_count(first)
    rest = await asyncio.gather(*(fetch_page(session, page_url.format(n), sem, delay) for n in range(2, pages + 1)))

    # A later page that isn't a watchlist (sign-in wall, bot check) would silently drop films.
    for n, html in enumerate(rest, start=2):
        if not is_watchlist_page(html):
            raise WatchlistUnavailable(f"Page {n} of {username}'s watchlist couldn't be read; try again later.")

    films = [film for html in (first, *rest) for film in parse_films(html, base_url)]
    if not films:
        if pages > 1 or watchlist_count(first):
            # Letterboxd says there are films but none parsed: the page layout probably changed.
            raise WatchlistUnavailable(f"Couldn't read the films on {username}'s watchlist (the page layout may have changed).")
        raise EmptyWatchlist(f"{username}'s watchlist is empty.")
    return films
