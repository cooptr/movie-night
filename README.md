# movie-night

Can't agree on what to watch? movie-night reads the public [Letterboxd](https://letterboxd.com) watchlists of everyone in the room and shows the films they all want to see. It can also pick one at random.

Example (your films will differ):

```
$ python main.py alice bob
Reading alice and bob's watchlists…
Watchlist sizes: alice 412, bob 268.
3 films on both watchlists:

  Paris, Texas (1984)
  https://letterboxd.com/film/paris-texas/

  Perfect Days (2023)
  https://letterboxd.com/film/perfect-days/

  Ran (1985)
  https://letterboxd.com/film/ran/
```

With a bigger group, a film everyone wants may not exist. `--min` loosens it to films on at least K of the lists, and shows whose list each one is on:

```
$ python main.py alice bob cara --min 2 --pick 1
Reading alice, bob and cara's watchlists…
Watchlist sizes: alice 412, bob 268, cara 95.
11 films on at least 2 of 3 watchlists. Tonight's pick:

  Perfect Days (2023)
  on 2: alice and cara
  https://letterboxd.com/film/perfect-days/
```

## How it works

- Everyone's watchlists are fetched concurrently with `aiohttp` over one shared session. All users share one limit of 5 requests at a time, with a short random pause before each request, so adding people doesn't mean hitting Letterboxd harder.
- For each user, page 1 gives the number of pages (from the pagination links, or the "N titles" count at 28 films per page), then the remaining pages are fetched.
- Each page is parsed with BeautifulSoup. Every film poster carries its name, year and link as `data-` attributes.
- Films are matched by their Letterboxd link, not their title, so a remake and the original (or two films that share a name) are never mixed up.
- Matches are sorted by how many people want them, then by title. `--pick` takes a `random.sample` of them.

If any watchlist can't be read (missing user, private or blocked watchlist, rate limiting, timeout, empty watchlist), you get a clear error naming the user and a non-zero exit code.

## Setup

Python 3.10 or newer.

```
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

## Usage

```
python main.py USER [USER ...] [--min K] [--pick N] [--from YEAR] [--to YEAR] [--seed N]
```

| Option | Meaning |
|---|---|
| `USER ...` | Letterboxd usernames. Watchlists must be public. With one user, it works on that user's whole watchlist. |
| `--min K` | Films on at least `K` of the watchlists (default: all of them) |
| `-p`, `--pick N` | Pick `N` random films from the matches instead of listing them all |
| `--from YEAR` | Only films released in or after `YEAR` |
| `--to YEAR` | Only films released in or before `YEAR` |
| `--seed N` | Random seed for `--pick`, to get the same picks again |

Exit codes: `0` films found, `1` nothing in common or a watchlist couldn't be read, `2` bad options (checked before anything is downloaded).

## Project layout

```
main.py     command line, matching and picking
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
