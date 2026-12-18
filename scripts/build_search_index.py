#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 bioTriage-data 数据仓构建前端可检索的文献索引。

    python scripts/build_search_index.py --data D:/.../bioTriage-data

输出：ai-news/_site/search/data/manifest.json + part-000.json ...
每条记录：{"i": id, "t": title, "y": year, "d": domain, "g": journal, "a": snippet, "s": source}
"""
import argparse
import datetime
import glob
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = os.path.join(ROOT, 'ai-news', '_site')
DEFAULT_OUT = os.path.join(SITE, 'search', 'data')
SHARD = 2000
SNIPPET = 180


def first(*vals):
    for v in vals:
        if v:
            return v
    return ''


def snippet(text, n=SNIPPET):
    s = ' '.join(str(text or '').split())
    return s[:n]


def add(docs, rec):
    if rec['t']:
        docs.append(rec)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--data', default=os.path.join(ROOT, '..', 'bioTriage-data'))
    ap.add_argument('--out', default=DEFAULT_OUT)
    args = ap.parse_args()

    docs = []

    # aella 语料（15 个分片）
    for path in sorted(glob.glob(os.path.join(args.data, 'aella', 'part-*.json'))):
        with open(path, encoding='utf-8') as f:
            rows = json.load(f).get('documents', [])
        for d in rows:
            add(docs, {
                'i': str(d.get('id') or ''),
                't': ' '.join(str(d.get('title') or '').split())[:220],
                'y': d.get('year') or '',
                'd': str(d.get('domain') or 'other'),
                'g': str(d.get('journal') or '')[:60],
                'a': snippet(d.get('abstract')),
                's': 'aella',
            })

    # 站点频道（bioTriage 自产）
    for path in sorted(glob.glob(os.path.join(args.data, 'channels', '*', 'papers.json'))):
        ch = os.path.basename(os.path.dirname(os.path.dirname(path)))
        with open(path, encoding='utf-8') as f:
            rows = json.load(f).get('papers', [])
        for d in rows:
            add(docs, {
                'i': str(d.get('id') or ''),
                't': ' '.join(str(d.get('title') or '').split())[:220],
                'y': str(d.get('pub_date') or '')[:4],
                'd': ch,
                'g': str(d.get('journal') or '')[:60],
                'a': snippet(d.get('summary') or d.get('abstract')),
                's': 'biortriage',
                'u': str(d.get('url') or ''),
            })

    # 证据监测
    ev = os.path.join(args.data, 'evidence', 'news.json')
    if os.path.isfile(ev):
        with open(ev, encoding='utf-8') as f:
            rows = json.load(f).get('papers', [])
        for d in rows:
            add(docs, {
                'i': str(d.get('id') or ''),
                't': ' '.join(str(d.get('title') or '').split())[:220],
                'y': str(d.get('pubDate') or d.get('pub_date') or '')[:4],
                'd': 'evidence',
                'g': str(d.get('journal') or '')[:60],
                'a': snippet(d.get('summary') or d.get('abstract')),
                's': 'evidence',
                'u': str(d.get('url') or ''),
            })

    out_dir = args.out
    os.makedirs(out_dir, exist_ok=True)
    for old in glob.glob(os.path.join(out_dir, '*.json')):
        os.remove(old)

    domains, sources, shards = {}, {}, []
    for i in range(0, len(docs), SHARD):
        chunk = docs[i:i + SHARD]
        name = 'part-%03d.json' % (i // SHARD)
        with open(os.path.join(out_dir, name), 'w', encoding='utf-8') as f:
            json.dump(chunk, f, ensure_ascii=False, separators=(',', ':'))
        shards.append({'name': name, 'count': len(chunk)})

    for d in docs:
        domains[d['d']] = domains.get(d['d'], 0) + 1
        sources[d['s']] = sources.get(d['s'], 0) + 1

    manifest = {
        'built': datetime.date.today().isoformat(),
        'total': len(docs),
        'shards': shards,
        'domains': dict(sorted(domains.items(), key=lambda kv: -kv[1])),
        'sources': sources,
    }
    with open(os.path.join(out_dir, 'manifest.json'), 'w', encoding='utf-8') as f:
        json.dump(manifest, f, ensure_ascii=False, separators=(',', ':'))

    size = sum(os.path.getsize(os.path.join(out_dir, s['name'])) for s in shards)
    print('search index: %d docs, %d shards, %.1f MB -> %s' % (len(docs), len(shards), size / 1024 / 1024, out_dir))


if __name__ == '__main__':
    main()
