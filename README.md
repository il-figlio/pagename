# pagename

Check a name on pages.dev and explore related English and Italian words. pagename is the pages.dev counterpart to [appname](https://github.com/il-figlio/appname).

## Install and use

With Python 3.10 or later, copy the executable `pagename` onto your PATH, or run it directly from the checkout.

```sh
./pagename nome sguardo
./pagename --json nome
./pagename --ideas
./pagename --json --ideas
./pagename -h
```

Every valid query includes up to eight checked one-word alternatives. Suggestions draw on synonyms, English and Italian equivalents, and short forms. Unfamiliar names get curated ideas. Suggestions and the standalone `--ideas` batch list likely available names first, followed by unknown and taken names. The CLI exits with 0 for completed valid queries, 2 for invalid names, and 1 for usage or tool errors.

## Browser

Open `web/index.html` directly or run `python3 -m http.server --directory web` and visit localhost:8000. Enter names separated by commas or whitespace, or select **Try one-word ideas** to check 18 words. Select **Explore** beside a word to search it and see its alternatives.

## How it works

Both interfaces query Cloudflare DNS over HTTPS with Google as a fallback. The system resolver does not determine DNS availability. A usable address or a delegation at the exact hostname indicates a taken name. The CLI also treats a completed HTTPS response as evidence. The browser checks DNS only. NXDOMAIN without positive evidence means likely available. Other inconclusive responses remain unknown.

Only creating the project proves a name is claimable. Cloudflare may assign a suffix even when DNS looks free, for example `design-wiki-26j`. pagename never creates a Pages project.

The CLI caches conclusive results for 120 seconds in `$XDG_CACHE_HOME/pagename/cache.json`, defaulting to `~/.cache/pagename/cache.json`.

## Tests

Run the offline suite with `python3 -B -m unittest -v`.

[Project repository](https://github.com/il-figlio/pagename)
