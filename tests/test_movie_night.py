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
    fetch_watchlist, fetch_watchlists, parse_films, parse_page_count,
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

    async def test_several_users(self):
        self.routes["/v/watchlist/page/1/"] = (200, page([("Heat (1995)", "heat"), ("Ran (1985)", "ran")], 2, 1))
        lists = await fetch_watchlists(["u", " v/"], base_url=self.base, delay=(0, 0))
        self.assertEqual(list(lists), ["u", "v"])
        self.assertEqual(len(lists["u"]), 5)
        self.assertEqual([f.title for f in lists["v"]], ["Heat", "Ran"])

    async def test_one_bad_user_fails_the_whole_run(self):
        with self.assertRaisesRegex(UserNotFound, "nobody"):
            await fetch_watchlists(["u", "nobody"], base_url=self.base, delay=(0, 0))

    async def test_invalid_username_checked_before_fetching(self):
        self.routes = {}  # any request would 404 as UserNotFound with a URL; this must fail on the name instead
        with self.assertRaisesRegex(UserNotFound, "isn't a valid"):
            await fetch_watchlists(["u", "bad name"], base_url=self.base, delay=(0, 0))

    async def test_shared_concurrency_limit(self):
        active = peak = 0
        for user in ("a", "b", "c"):
            for n in (1, 2, 3):
                self.routes[f"/{user}/watchlist/page/{n}/"] = (200, page([(f"F{user}{n} (2000)", f"f{user}{n}")], 9, 3))
        async def slow(request):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.05)
            active -= 1
            status, body = self.routes.get(request.path, (404, "not found"))
            return web.Response(status=status, text=body, content_type="text/html")
        await self.server.close()
        app = web.Application()
        app.router.add_get("/{tail:.*}", slow)
        self.server = TestServer(app)
        await self.server.start_server()
        base = str(self.server.make_url("")).rstrip("/")
        lists = await fetch_watchlists(["a", "b", "c"], base_url=base, delay=(0, 0), concurrency=2)
        self.assertEqual(sum(len(f) for f in lists.values()), 9)
        self.assertLessEqual(peak, 2)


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


def F(slug, year=2000, title=None):
    return Film(title or slug.title(), year, f"https://letterboxd.com/film/{slug}/")


ALICE = [F("alien", 1979), F("heat", 1995), F("ran", 1985), F("up", 2009)]
BOB = [F("heat", 1995), F("ran", 1985), F("jaws", 1975)]
CARA = [F("ran", 1985), F("jaws", 1975), F("up", 2009)]


class CommonTest(unittest.TestCase):
    def titles(self, matches):
        return [m.film.title for m in matches]

    def test_two_users(self):
        self.assertEqual(self.titles(main.common_films({"alice": ALICE, "bob": BOB})), ["Heat", "Ran"])

    def test_three_users_all(self):
        matches = main.common_films({"alice": ALICE, "bob": BOB, "cara": CARA})
        self.assertEqual(self.titles(matches), ["Ran"])
        self.assertEqual(matches[0].users, ("alice", "bob", "cara"))

    def test_at_least_k_sorted_by_how_many_want_it(self):
        matches = main.common_films({"alice": ALICE, "bob": BOB, "cara": CARA}, min_users=2)
        self.assertEqual(self.titles(matches), ["Ran", "Heat", "Jaws", "Up"])
        self.assertEqual(matches[2].users, ("bob", "cara"))

    def test_same_title_different_film_is_not_a_match(self):
        a = [Film("Dune", 1984, "https://letterboxd.com/film/dune/")]
        b = [Film("Dune", 2021, "https://letterboxd.com/film/dune-2021/")]
        self.assertEqual(main.common_films({"a": a, "b": b}), [])

    def test_duplicates_on_one_list_count_once(self):
        matches = main.common_films({"a": [F("up"), F("up")], "b": [F("jaws")]}, min_users=2)
        self.assertEqual(matches, [])

    def test_most_shared(self):
        self.assertEqual(main.most_shared({"a": [F("up")], "b": [F("up")], "c": [F("jaws")]}), 2)

    def test_year_filter_drops_unknown_years(self):
        self.assertTrue(main.in_years(F("up", 2009), 2000, None))
        self.assertFalse(main.in_years(F("x", None), 2000, None))
        self.assertTrue(main.in_years(F("x", None), None, None))


class PickTest(unittest.TestCase):
    def test_picks_distinct_items(self):
        picks = main.pick(ALICE, 3, rng=random.Random(1))
        self.assertEqual(len(set(picks)), 3)

    def test_count_larger_than_pool(self):
        self.assertEqual(len(main.pick(ALICE, 10)), 4)

    def test_seed_is_repeatable(self):
        self.assertEqual(main.pick(ALICE, 2, rng=random.Random(7)), main.pick(ALICE, 2, rng=random.Random(7)))


class CliTest(unittest.TestCase):
    LISTS = {"alice": ALICE, "bob": BOB, "cara": CARA}

    def run_cli(self, argv, error=None):
        calls = []

        async def fake_fetch(usernames):
            calls.append(list(usernames))
            if error:
                raise error
            return {u: self.LISTS[u.lower()] for u in usernames}

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(main, "fetch_watchlists", fake_fetch), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main.main(argv)
        self.calls = calls
        return code, out.getvalue(), err.getvalue()

    def test_lists_films_in_common(self):
        code, out, err = self.run_cli(["alice", "bob"])
        self.assertEqual(code, 0)
        self.assertIn("2 films on both watchlists", out)
        self.assertIn("Heat (1995)", out)
        self.assertIn("Ran (1985)", out)
        self.assertNotIn("Alien", out)
        self.assertIn("alice 4, bob 3", err)

    def test_min_shows_whose_list_each_film_is_on(self):
        code, out, _ = self.run_cli(["alice", "bob", "cara", "--min", "2"])
        self.assertEqual(code, 0)
        self.assertIn("4 films on at least 2 of 3 watchlists", out)
        self.assertIn("on 2: bob and cara", out)

    def test_pick_from_common(self):
        code, out, _ = self.run_cli(["alice", "bob", "--pick", "1", "--seed", "3"])
        self.assertEqual(code, 0)
        self.assertIn("Tonight's pick:", out)
        self.assertEqual(sum(t in out for t in ("Heat (1995)", "Ran (1985)")), 1)

    def test_single_user_still_picks(self):
        code, out, _ = self.run_cli(["alice", "--pick", "2", "--seed", "1"])
        self.assertEqual(code, 0)
        self.assertIn("4 films on the watchlist. Tonight's picks:", out)

    def test_year_range(self):
        code, out, _ = self.run_cli(["alice", "bob", "--from", "1990"])
        self.assertEqual(code, 0)
        self.assertIn("1 film from 1990 to … on both watchlists", out)
        self.assertNotIn("Ran", out)

    def test_nothing_in_common_suggests_min(self):
        self.LISTS = {"alice": [F("up")], "bob": [F("up")], "cara": [F("jaws")]}
        code, out, err = self.run_cli(["alice", "bob", "cara"])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("No films are on all 3 watchlists", err)
        self.assertIn("try --min 2", err)

    def test_duplicate_usernames_are_merged(self):
        self.run_cli(["alice", "Alice", "bob"])
        self.assertEqual(self.calls, [["alice", "bob"]])

    def test_error_goes_to_stderr_with_nonzero_exit(self):
        code, out, err = self.run_cli(["alice", "nobody"], error=UserNotFound("No Letterboxd watchlist."))
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("Error: No Letterboxd watchlist.", err)

    def test_bad_options_fail_before_fetching(self):
        for argv, message in [
            (["alice", "bob", "--min", "3"], "--min must be between 1 and the number of users (2)"),
            (["alice", "bob", "--min", "0"], "--min must be between"),
            (["alice", "bob", "--pick", "0"], "--pick must be at least 1"),
            (["alice", "bob", "--from", "2010", "--to", "2000"], "--from must not be later than --to"),
        ]:
            with self.subTest(argv=argv):
                code, _, err = self.run_cli(argv, error=AssertionError("fetched"))
                self.assertEqual(code, 2)
                self.assertIn(message, err)
                self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
