# keishinomura.com

Source for [keishinomura.com](https://www.keishinomura.com/), the personal website of Keishi Nomura.

A static site in Japanese and English. Publication lists are generated at build time from the public [researchmap](https://researchmap.jp/knomura) API; everything else comes from `content/site.json`. The build script uses only the Python standard library, and the output contains no JavaScript.

## Build

```sh
python3 scripts/build.py            # fetch from researchmap, write to public/
python3 scripts/build.py --offline  # build from the cached JSON in data/
```

Requires Python 3.10 or later.

## Layout

| Path | Contents |
|---|---|
| `content/site.json` | Profile, research summary, teaching, news, featured works (`en` holds the English text) |
| `scripts/build.py` | Fetches researchmap data and renders the pages |
| `assets/` | Stylesheet and portrait |
| `data/` | Cached API responses for offline builds |
| `.github/workflows/deploy.yml` | Daily build and deployment to GitHub Pages |

## Output

| Path | Page |
|---|---|
| `/`, `/publications.html` | Japanese |
| `/en/`, `/en/publications.html` | English |

English pages use the English fields registered on researchmap and fall back to Japanese where none exist.

## Deployment

GitHub Actions rebuilds and deploys the site on every push to `main` and once a day. If the fetch fails, the build exits with an error and the previously deployed version stays live.

Scheduled runs are suspended by GitHub after 60 days without repository activity and can be re-enabled from the Actions tab.
