# bioTriage-data

Literature snapshots are stored in a separate repository:

  https://github.com/haonL-7/bioTriage-data

It mirrors the site's `gh-pages` branch daily (19:30 UTC / 03:30 Beijing) with its own
workflow: channels' `data/papers.json`, `evidence/data/news.json` and `corpus/`, plus a
dated copy under `snapshots/<YYYY-MM-DD>/`. Snapshots older than 90 days are pruned.

The site repository itself no longer tracks build output (`ai-news/_site`, `corpus`)
or crawl output under `ai-news/data`; only the curated `knowledge_base.json` stays.
