# bioTriage-data

Literature snapshots produced by [bioTriage-Open](https://haonl-7.github.io/bioTriage/).
Written by the site's GitHub Actions workflow; do not edit by hand.

## Layout

```
channels/<channel>/papers.json     latest snapshot per channel (<= 60 papers)
evidence/news.json                 evidence-monitor snapshot
corpus/<domain>.json               retrieval corpus built from the snapshots
snapshots/<YYYY-MM-DD>/<channel>.json   daily snapshot kept for history
```

Each sheet carries `title`, `abstract`, `journal`, `doi`, `pub_date`, `source`,
`summary`, `significance` and `tags`. Grading follows the methodology pages
MS1 / MS2 / MS3 on the site.

## Retention

Daily snapshots accumulate. To bound the repository, prune or squash
`snapshots/` older than the window you want to keep.
