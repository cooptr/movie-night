"""Offline tests: a local aiohttp server stands in for Letterboxd."""

import asyncio
import contextlib
import io
import random
import unittest
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestServer

import main
from scrape import (
    EmptyWatchlist, Film, NetworkError, RateLimited, UserNotFound, WatchlistUnavailable,
    fetch_watchlist, parse_films, parse_page_count,
)


def poster(name: str, slug: str) -> str:
    # Shaped like a real Letterboxd LazyPoster element.
    return (f'<div class="react-component" data-component-class="LazyPoster" data-item-name="{name}" '
            f'data-item-slug="{slug}" data-item-link="/film/{slug}/" data-item-full-display-name="{name}"></div>')


def page(films: list[tuple[str, str]], total: int, pages: int) -> str:
    links = "".join(f'<li class="paginate-page"><a href="/u/watchlist/page/{n}/">{n}</a></li>' for n in range(1, pages + 1))
    items = "".join(f'<li class="griditem">{poster(n, s)}</li>' for n, s in films)
    return (f'<span class="js-watchlist-count">{total:,}&nbsp;titles</span>'
            f'<ul class="grid -p125 -scaled128">{items}</ul><div class="pagination">{links}</div>')


PAGES = {
    1: page([("Alien (1979)", "alien"), ("Heat (1995)", "heat")], 5, 3),
    2: page([("Ran (1985)", "ran"), ("Up (2009)", "up")], 5, 3),
    3: page([("Untitled Project", "untitled")], 5, 3),
}


class ServerTest(unittest.IsolatedAsyncioTestCase):
    """Each test gets a local server; `self.routes` maps path -> (status, body)."""

    async def asyncSetUp(self):
        self.routes = {f"/u/watchlist/page/{n}/": (200, html) for n, html in PAGES.items()}

        async def handler(request):
            status, body = self.routes.get(request.path, (404, "not found"))
            if status == "hang":
                await asyncio.sleep(5)
                status = 200
            return web.Response(status=status, text=body, content_type="text/html")

        app = web.Application()
        app.router.add_get("/{tail:.*}", handler)
        self.server = TestServer(app)
        await self.server.start_server()
        self.base = str(self.server.make_url("")).rstrip("/")

    async def asyncTearDown(self):
        await self.server.close()

    def fetch(self, user="u", **kw):
        return fetch_watchlist(user, base_url=self.base, delay=(0, 0), **kw)

    async def test_reads_every_page_in_order(self):
        films = await self.fetch()
        self.assertEqual([f.title for f in films], ["Alien", "Heat", "Ran", "Up", "Untitled Project"])
        self.assertEqual(films[0].year, 1979)
        self.assertIsNone(films[-1].year)
        self.assertEqual(films[0].url, f"{self.base}/film/alien/")

    async def test_unknown_user(self):
        with self.assertRaises(UserNotFound):
            await self.fetch("nobody")

    async def test_invalid_username(self):
        with self.assertRaises(UserNotFound):
            await self.fetch("../etc")

    async def test_private_or_blocked(self):
        self.routes["/u/watchlist/page/1/"] = (403, "forbidden")
        with self.assertRaises(WatchlistUnavailable):
            await self.fetch()

    async def test_not_a_watchlist_page(self):
        self.routes["/u/watchlist/page/1/"] = (200, "<html><body>Sign in</body></html>")
        with self.assertRaises(WatchlistUnavailable):
            await self.fetch()

    async def test_rate_limited_on_a_later_page(self):
        self.routes["/u/watchlist/page/2/"] = (429, "slow down")
        with self.assertRaises(RateLimited):
            await self.fetch()

    async def test_later_page_is_not_a_watchlist(self):
        self.routes["/u/watchlist/page/2/"] = (200, "<html><body>Sign in</body></html>")
        with self.assertRaises(WatchlistUnavailable):
            await self.fetch()

    async def test_films_counted_but_none_parsed(self):
        self.routes["/u/watchlist/page/1/"] = (200, '<span class="js-watchlist-count">12&nbsp;titles</span>')
        with self.assertRaises(WatchlistUnavailable):
            await self.fetch()

    async def test_empty_watchlist(self):
        self.routes["/u/watchlist/page/1/"] = (200, page([], 0, 0))
        with self.assertRaises(EmptyWatchlist):
            await self.fetch()

    async def test_timeout(self):
        self.routes["/u/watchlist/page/1/"] = ("hang", "")
        with self.assertRaises(NetworkError):
            await self.fetch(timeout=0.5)

    async def test_network_failure(self):
        await self.server.close()
        with self.assertRaises(NetworkError):
            await self.fetch()


class ParsingTest(unittest.TestCase):
    def test_page_count_from_pagination(self):
        self.assertEqual(parse_page_count(page([], 2380, 85)), 85)

    def test_page_count_from_title_count(self):
        html = '<span class="js-watchlist-count">2,380&nbsp;titles</span>'
        self.assertEqual(parse_page_count(html), 85)  # ceil(2380 / 28)

    def test_single_page(self):
        self.assertEqual(parse_page_count(page([("Up (2009)", "up")], 1, 0)), 1)

    def test_film_with_parentheses_in_title(self):
        [film] = parse_films(poster("Birdman or (The Unexpected Virtue of Ignorance) (2014)", "birdman"))
        self.assertEqual(film.title, "Birdman or (The Unexpected Virtue of Ignorance)")
        self.assertEqual(film.year, 2014)


FILMS = [Film("Alien", 1979, "a"), Film("Heat", 1995, "h"), Film("Up", 2009, "u"), Film("Untitled", None, "x")]


class PickTest(unittest.TestCase):
    def test_picks_distinct_films(self):
        picks = main.pick(FILMS, 3, rng=random.Random(1))
        self.assertEqual(len(set(picks)), 3)

    def test_count_larger_than_watchlist(self):
        self.assertEqual(len(main.pick(FILMS, 10)), 4)

    def test_year_range(self):
        picks = main.pick(FILMS, 10, year_from=1990, year_to=2000)
        self.assertEqual(picks, [FILMS[1]])

    def test_seed_is_repeatable(self):
        self.assertEqual(main.pick(FILMS, 2, rng=random.Random(7)), main.pick(FILMS, 2, rng=random.Random(7)))


class CliTest(unittest.TestCase):
    def run_cli(self, argv, films=None, error=None):
        async def fake_fetch(username):
            if error:
                raise error
            return films

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(main, "fetch_watchlist", fake_fetch), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_prints_a_pick(self):
        code, out, _ = self.run_cli(["u", "--seed", "1"], films=FILMS)
        self.assertEqual(code, 0)
        self.assertIn("4 films on the watchlist", out)

    def test_error_goes_to_stderr_with_nonzero_exit(self):
        code, out, err = self.run_cli(["nobody"], error=UserNotFound("No Letterboxd watchlist."))
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("Error: No Letterboxd watchlist.", err)

    def test_no_films_in_year_range(self):
        code, _, err = self.run_cli(["u", "--from", "2050"], films=FILMS)
        self.assertEqual(code, 1)
        self.assertIn("match those years", err)

    def test_inverted_year_range_fails_before_fetching(self):
        code, _, err = self.run_cli(["u", "--from", "2010", "--to", "2000"], error=AssertionError("fetched"))
        self.assertEqual(code, 2)
        self.assertIn("--from must not be later than --to", err)

    def test_bad_count(self):
        code, _, _ = self.run_cli(["u", "--count", "0"], films=FILMS)
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
