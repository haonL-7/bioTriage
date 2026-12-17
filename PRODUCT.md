# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Static hand-written HTML/CSS/JS per page, deployed to GitHub Pages by GitHub Actions; a FastAPI backend (`api.py`) serves the account, evaluation and RAG endpoints; literature data is gathered by Python crawlers under `lightweight/` and `ai-news/scripts/`.

## Users

Researchers, students and clinicians who need to follow the life-sciences literature without reading everything: they come to see what is new in a field, how strong the evidence is, and what is worth reading today. A secondary audience is the maintainer's own record of a reproducible grading method.

## Product Purpose

bioTriage-Open grades life-sciences literature with an explicit, public methodology. Six open sources (Europe PMC, PubMed, bioRxiv, OpenAlex, Semantic Scholar, arXiv) are crawled per channel, each paper is summarised and rated by an LLM against a published rubric, and the result is published as a static site that is free, ad-free and tracker-free. Success means a reader can see both *what* is new and *why* it was rated that way.

## Positioning

The grading rules are written down and public (MS1 four-dimensional matrix, MS2 six-tier framework, MS3 Bayesian synthesis), and the same data is re-published as raw JSON on a separate archival repository. A generic aggregator lists papers; this site shows the evidence tier and the reasoning behind it, and its methodology is auditable.

## Operating Context

- Nine live channels: eight bioinformatics/computational channels plus the gut microbiome co-metabolism evidence monitor.
- Daily automated pipeline: crawl → AI evaluation → build → daily/weekly digest → sitemap/IndexNow ping, run by GitHub Actions.
- Readers browse the homepage, daily and weekly digests, channel pages, methodology pages (MS1/MS2/MS3), starred papers, account (ORCID sign-in) and the academic assistant (retrieval over a local corpus).
- Data snapshots are mirrored daily to `haonL-7/bioTriage-data`; the published site is the `gh-pages` branch.

## Capabilities and Constraints

- Bilingual interface (Chinese / English) with a three-state theme toggle (light / dark / system) and persisted preferences.
- Lightweight retrieval: a bilingual lexicon plus inverted index over ~426 local documents, no vector database.
- Static-first by constraint: no server rendering, no user tracking; the FastAPI backend is optional for local/self-hosted use.
- LLM calls are server-side and rate-limited; keys live in environment variables, never in the repository.
- Data quality is bounded by crawl coverage and by the published rubric; dates are normalised to ISO before grading.

## Brand Commitments

- Name: **bioTriage-Open**; tagline “Cut through the noise. Anchor in evidence.”
- Voice: restrained, evidence-first, no hype, no marketing copy.
- Visual language already established: white ground, deep navy accent, serif display headings, frosted-glass cards, a thin DNA double helix in the dark footer, restrained motion.
- No ads, no analytics, no third-party trackers.

## Evidence on Hand

- Methodology pages: `ms1/index.html`, `ms2/index.html`, `ms3/index.html`.
- Channel data: `ai-news/_site/<channel>/data/papers.json` (and the archival copy in `haonL-7/bioTriage-data`).
- Corpus: `corpus/*.json`; backend: `api.py`, `rag/`, `accounts/`.
- About page with the maintainer's ORCID and the two published work DOIs: `about/index.html`.
- No user counts, testimonials, press or logos have been collected — do not invent them.

## Product Principles

1. Write the rule down: any judgement the site makes must be traceable to a public methodology page.
2. Separate the tier from the direction of the effect; separate the evidence map from the model that ranks experiments.
3. Show the date and the source of every claim; never hide uncertainty.
4. Keep the site cheap to run: static by default, no trackers, no server dependency for reading.
5. Restraint over decoration; every visual device earns its place.

## Accessibility & Inclusion

- Text contrast targets WCAG AA (4.5:1 for body text); muted ink is set to #667085 to reach it on white and #f5f5f5.
- Functional text stays at 11px or above; body copy at 12px or above.
- Heading levels are nested without skipping (h1 → h2 → h3).
- Motion respects `prefers-reduced-motion` except for a small set of deliberate decorative effects.
