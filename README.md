# movie-night

Can't decide what to watch? movie-night reads a public [Letterboxd](https://letterboxd.com) watchlist and picks something at random.

Example (your films will differ):

```
$ python main.py some_user --count 2 --from 1970 --to 1989
Reading some_user's watchlist…
2380 films on the watchlist. Tonight's picks:

  Ogroff (1983)
  https://letterboxd.com/film/ogroff/

  Ran (1985)
  https://letterboxd.com/film/ran/
```

## How it works

- Page 1 of the watchlist gives the number of pages (from the pagination links, or the "N titles" count at 28 films per page).
- The remaining pages are fetched concurrently with `aiohttp` over one shared session: at most 5 at a time, with a short random pause before each request so Letterboxd isn't hammered.
- Each page is parsed with BeautifulSoup. Every film poster carries its name, year and link as `data-` attributes.
- The pick is a `random.sample` from the films, optionally filtered by release year.

Missing users, private or blocked watchlists, rate limiting, timeouts and empty watchlists each give a clear error message and a non-zero exit code.

## Setup

Python 3.10 or newer.

```
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

## Usage

```
python main.py USERNAME [--count N] [--from YEAR] [--to YEAR] [--seed N]
```

| Option | Meaning |
|---|---|
| `USERNAME` | Letterboxd username. The watchlist must be public. |
| `-n`, `--count N` | How many different films to suggest (default 1) |
| `--from YEAR` | Only films released in or after `YEAR` |
| `--to YEAR` | Only films released in or before `YEAR` |
| `--seed N` | Random seed, to get the same picks again |

## Project layout

```
main.py     command line and picking
scrape.py   fetching and parsing watchlist pages
tests/      offline tests (a local server stands in for Letterboxd)
```

## Tests

```
python -m unittest -v
```

The tests never contact Letterboxd. They start a local `aiohttp` server that serves small pages shaped like real watchlist pages, including 404, 403, 429, timeout and empty-watchlist cases.

## License

MIT. See [LICENSE](LICENSE).
