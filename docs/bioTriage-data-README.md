# bioTriage-data

The literature snapshots live in a separate repository:

  https://github.com/haonL-7/bioTriage-data

That repository mirrors the data published by this one daily through its own
workflow (`.github/workflows/sync.yml`): it clones the public site repository,
copies `ai-news/_site/*/data/papers.json`, `evidence/data/news.json` and `corpus/`,
and keeps a dated copy under `snapshots/<YYYY-MM-DD>/`.

No secret is required, because this repository is public and the data repository
only writes to itself. The sync runs at 19:30 UTC (03:30 Beijing), after the site
build.
