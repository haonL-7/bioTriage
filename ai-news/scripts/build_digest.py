# -*- coding: utf-8 -*-
"""跨频道文献日报/周报：聚合 8 个 lightweight 频道的产出，生成静态页。

    python scripts/build_digest.py --dry-run
    python scripts/build_digest.py

与 evidence 管线无关：本脚本只读 _site/<channel>/data/papers.json，
不涉及 SCFA 主题，也不调用任何模型。
"""
import argparse
import datetime
import glob
import html
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_REPO = os.path.dirname(ROOT)
sys.path.insert(0, os.path.join(_REPO, 'lightweight'))
from design_tier import classify_design
SITE = os.path.join(ROOT, '_site')
CHANNELS = [
    ('computational-genomics', 'Computational Genomics & Epigenomics'),
    ('metagenomics-informatics', 'Metagenomics & Microbiome Informatics'),
    ('structural-bioinformatics', 'Structural Bioinformatics & Protein Science'),
    ('systems-biology', 'Systems Biology & Network Analysis'),
    ('ml-biology', 'Machine Learning for Biological Data'),
    ('single-cell-omics', 'Single-Cell & Spatial Omics'),
    ('databases-knowledge-graphs', 'Biological Databases & Knowledge Graphs'),
    ('ai-drug-discovery', 'AI-Driven Drug Discovery'),
    ('molecular-cellular-biology', "Molecular & Cellular Biology"),
    ('immunology-host-microbe', "Immunology & Host–Microbe Interactions"),
    ('neuroscience-circuits', "Neuroscience & Neural Circuits"),
    ('cancer-biology', "Cancer Biology & Tumor Microenvironment"),
    ('developmental-stem-cells', "Developmental & Stem Cell Biology"),
    ('microbiology-infectious-disease', "Microbiology & Infectious Disease"),
    ('physiology-metabolism', "Physiology & Systemic Metabolism"),
    ('pharmacology-chemical-biology', "Pharmacology & Chemical Biology"),

]
SIGN_RANK = {'High': 3, 'Medium': 2, 'Low': 1}
MON = {m: i + 1 for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}

CSS = """:root { --bg:#fff; --bg-alt:#f7f8fa; --ink:#16181c; --ink-md:#4a5058; --ink-xlt:#8a9199;
  --border:#e3e6ea; --accent:#1a4d80; --max:820px; --serif: Georgia,'Times New Roman',serif;
  --sans: -apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif; }
:root[data-theme="dark"] { color-scheme: dark; --bg:#14161a; --bg-alt:#191c21; --ink:#e9e7e2;
  --ink-md:#b8b5ae; --ink-xlt:#6e6b66; --border:#2a2e35; --accent:#9cc6ea; }
* { box-sizing:border-box; margin:0; padding:0; }
html.theme-anim, html.theme-anim * { transition: background-color .45s cubic-bezier(.4,0,.2,1),
  color .45s cubic-bezier(.4,0,.2,1), border-color .45s cubic-bezier(.4,0,.2,1) !important; }
body { font-family:var(--sans); background:var(--bg); color:var(--ink); line-height:1.65; font-size:15px; }
a { color:var(--accent); text-decoration:none; }
.top-bar { display:flex; justify-content:space-between; align-items:center; gap:12px;
  padding:10px 20px; border-bottom:1px solid var(--border); font-size:13px; }
.tb-brand { display:flex; align-items:center; gap:10px; color:var(--ink-md); }
.mini-logo { font-family:var(--serif); font-size:15px; color:var(--ink); }
.mini-logo em { font-style:normal; color:var(--accent); }
.wrap { max-width:var(--max); margin:0 auto; padding:32px 20px 60px; }
h1 { font-family:var(--serif); font-size:26px; font-weight:400; margin-bottom:6px; }
.lede { color:var(--ink-md); font-size:14px; margin-bottom:4px; }
.meta { color:var(--ink-xlt); font-size:12px; margin-bottom:28px; }
.ch { font-family:var(--sans); font-size:12px; letter-spacing:.6px; text-transform:uppercase;
  color:var(--ink-xlt); border-top:1px solid var(--border); padding-top:14px; margin:28px 0 12px; }
.item { padding:14px 0; border-bottom:1px solid var(--border); }
.item h3 { font-family:var(--serif); font-size:15px; font-weight:400; line-height:1.45; margin-bottom:4px; }
.item h3 a { color:var(--ink); }
.item h3 a:hover { color:var(--accent); }
.row { display:flex; gap:10px; align-items:center; font-size:11.5px; color:var(--ink-xlt); margin-bottom:4px; }
.conf { padding:1px 7px; border-radius:999px; font-size:10.5px; font-weight:600; background:#eef2f7; color:#35506b; letter-spacing:.02em; }
.sig { padding:1px 7px; border-radius:2px; font-size:10px; text-transform:uppercase; letter-spacing:.4px; }
.sig-high { background:#e8f5e9; color:#1a6b3c; } .sig-medium { background:#f2f3f5; color:#4a5058; }
.sig-low { background:#faf1f1; color:#a09090; }
.sum { font-size:13px; color:var(--ink-md); }
.theme-btn, .nav-link { font-family:var(--sans); font-size:12px; color:var(--ink-xlt);
  background:transparent; border:1px solid var(--border); border-radius:999px; padding:4px 10px; cursor:pointer; }
footer { border-top:1px solid var(--border); color:var(--ink-xlt); font-size:11.5px; text-align:center;
  padding:22px 20px; }
.empty { color:var(--ink-xlt); font-size:13px; padding:20px 0; }
.layout { display: flex; align-items: flex-start; max-width: 1100px; margin: 0 auto; }
.sidebar { position: sticky; top: 60px; width: 200px; flex: 0 0 200px; padding: 28px 12px 28px 20px; }
.side-nav { display: flex; flex-direction: column; gap: 2px; }
.side-label { font-size: 10.5px; letter-spacing: 1.2px; text-transform: uppercase; color: var(--ink-xlt); padding: 0 10px 8px; }
.side-item { display: block; padding: 8px 10px; border-radius: 4px; font-size: 13px; color: var(--ink-md); }
.side-item:hover { background: var(--bg-alt); color: var(--ink); }
.side-item.is-active { background: var(--accent); color: #fff; }
.page { flex: 1; min-width: 0; }
@media (max-width: 900px) {
  .layout { display: block; }
  .sidebar { position: static; width: 100%; flex: none; padding: 16px 20px 0; }
}

.brand-mark {
    width: 24px; height: 24px; border-radius: 6px;
    object-fit: cover; display: inline-block; vertical-align: -6px;
    margin-right: 8px; box-shadow: 0 1px 3px rgba(0,0,0,.18);
}
.item { position: relative; padding-right: 36px; }
.star-btn {
  position: absolute; top: 12px; right: 0; width: 28px; height: 28px;
  display: flex; align-items: center; justify-content: center;
  font-size: 16px; line-height: 1; cursor: pointer;
  color: var(--ink-xlt); background: transparent;
  border: 1px solid var(--border); border-radius: 50%;
  transition: color .2s, border-color .2s, background-color .2s;
}
.star-btn:hover { color: #b08d2f; border-color: #b08d2f; }
.star-btn.is-on { color: #b08d2f; border-color: #b08d2f; background: rgba(176,141,47,.08); }
.csv-btn { margin-left: 10px; font: inherit; font-size: 12px; padding: 3px 10px;
  border: 1px solid var(--border); border-radius: 999px; background: transparent;
  color: var(--ink-xlt); cursor: pointer; }
.csv-btn:hover { color: var(--accent); border-color: var(--accent); }
@media (max-width:640px) { h1 { font-size:21px; } }
.digest-ctl { display:flex; flex-wrap:wrap; align-items:center; gap:12px; margin:20px 0 10px;
  padding:14px 16px; border:1px solid var(--border); border-radius:10px; background:var(--bg-alt); }
.digest-ctl label { font-size:12.5px; color:var(--ink-md); }
#dayRange { flex:1 1 220px; accent-color:var(--accent); cursor:pointer; }
#dayOut { font-variant-numeric:tabular-nums; font-size:13px; color:var(--ink); min-width:70px; }
.digest-count { font-size:12px; color:var(--ink-xlt); margin-left:auto; }
"""

HEAD_JS = """<script>(function(){try{var s=localStorage.getItem('bt-theme');var sys=window.matchMedia&&window.matchMedia('(prefers-color-scheme: dark)').matches;document.documentElement.dataset.theme=(s==='dark'||s==='light')?s:(sys?'dark':'light');}catch(e){}})();</script>"""

TOGGLE_JS = """<script>
(function () {
  var btn = document.getElementById('theme-toggle');
  if (!btn) { return; }
  var mq = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;
  var ICONS = { light: '\\u2600', dark: '\\u263e', auto: '\\u25d0' };
  function stored() { try { var v = localStorage.getItem('bt-theme'); return (v === 'dark' || v === 'light') ? v : 'auto'; } catch (e) { return 'auto'; } }
  function resolve(m) { return (m === 'dark' || m === 'light') ? m : ((mq && mq.matches) ? 'dark' : 'light'); }
  function paint(mode, soft) {
    var root = document.documentElement;
    if (soft) { root.classList.add('theme-anim'); window.setTimeout(function () { root.classList.remove('theme-anim'); }, 620); }
    root.dataset.theme = resolve(mode);
    btn.textContent = ICONS[mode] || ICONS.auto;
  }
  btn.addEventListener('click', function () {
    var order = ['light', 'dark', 'auto'];
    var next = order[(order.indexOf(stored()) + 1) % order.length];
    try { if (next === 'auto') { localStorage.removeItem('bt-theme'); } else { localStorage.setItem('bt-theme', next); } } catch (e) {}
    paint(next, true);
  });
  if (mq && mq.addEventListener) { mq.addEventListener('change', function () { if (stored() === 'auto') { paint('auto', true); } }); }
  paint(stored());
})();
</script>"""


def parse_date(value):
    s = str(value or '')[:11]
    m = re.match(r'^(\d{4})-(\w{3})-(\d{1,2})', s)
    if m and m.group(2).lower() in MON:
        try:
            return datetime.date(int(m.group(1)), MON[m.group(2).lower()], int(m.group(3)))
        except ValueError:
            return None
    m = re.match(r'^(\d{4})-(\d{2})-(\d{2})', s)
    if m:
        try:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def load(window_days, today, per_channel=6, fallback_per_channel=2):
    """按窗口取每频道论文；窗口内没有的频道退化为其最新几条，避免整页空白。"""
    cutoff = today - datetime.timedelta(days=window_days)
    by_channel, newest = {}, None
    fallback_used = False
    for key, label in CHANNELS:
        path = os.path.join(SITE, key, 'data', 'papers.json')
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding='utf-8') as f:
                rows = json.load(f).get('papers', [])
        except (ValueError, OSError):
            continue
        dated = []
        for row in rows:
            d = parse_date(row.get('pub_date'))
            if d is not None:
                dated.append((d, row))
                if d <= today and (newest is None or d > newest):
                    newest = d
        dated.sort(key=lambda x: x[0], reverse=True)
        picked = [r for d, r in dated if cutoff <= d <= today][:per_channel]
        if not picked:
            picked = [r for _, r in dated[:fallback_per_channel]]
            fallback_used = True
        if picked:
            by_channel[label] = picked
    return by_channel, newest, fallback_used


def sidebar_html(root, active):
    items = [
        ('Home', root, 'home'),
        ('Literature Digest', root + 'digest/', 'digest'),
        ('Search', root + 'search/', 'search'),
        ('Methodology', root + 'ms1/', 'method'),
        ('My Stars', root + 'account/', 'stars'),
        ('About', root + 'about/', 'about'),
    ]
    out = ['<aside class="sidebar"><nav class="side-nav">',
           '<span class="side-label">Navigate</span>']
    for label, href, key in items:
        cls = 'side-item is-active' if key == active else 'side-item'
        out.append('<a class="%s" href="%s">%s</a>' % (cls, href, html.escape(label)))
    out.append('<a class="side-item" href="mailto:haon.liu@outlook.com">Contact</a>')
    out.append('</nav></aside>')
    return '\n'.join(out)


def render(title, lede, meta, by_channel, today, nav, active):
    total = sum(len(v) for v in by_channel.values())
    blocks = []
    for label, rows in by_channel.items():
        items = []
        for r in rows:
            sig = str(r.get('significance') or 'Medium')
            star = ('<button class="star-btn" type="button" aria-pressed="false" '
                    'data-key="%s" data-doi="%s" data-title="%s" data-url="%s" data-channel="%s" '
                    'title="Star">&#9734;</button>' % (
                        html.escape(str(r.get('doi') or r.get('title') or ''), quote=True),
                        html.escape(str(r.get('doi') or ''), quote=True),
                        html.escape(str(r.get('title') or ''), quote=True),
                        html.escape(str(r.get('url') or ''), quote=True),
                        html.escape(label, quote=True)))
            items.append(
                '<article class="item">'
                '<div class="row"><span class="sig sig-%s">%s</span><span>%s</span><span>%s</span></div>'
                '<h3><a href="%s" target="_blank" rel="noopener">%s</a></h3>'
                '<p class="sum">%s</p>%s</article>' % (
                    sig.lower(), html.escape(sig), html.escape(str(r.get('journal') or '')),
                    html.escape(str(r.get('pub_date') or '')),
                    html.escape(str(r.get('url') or '#'), quote=True), html.escape(str(r.get('title') or '')),
                    html.escape(str(r.get('summary') or '')[:320]), star))
        blocks.append('<div class="ch">%s</div>%s' % (html.escape(label), ''.join(items)))
    body = ''.join(blocks) or '<p class="empty">No papers in this window.</p>'
    return """<!DOCTYPE html>
<html lang="en" data-theme="light">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>%(title)s — bioTriage-Open</title>
<link rel="icon" type="image/png" href="%(root)sassets/logo-mark.png">
<link rel="stylesheet" href="%(root)sassets/nav.css">
%(head_js)s
<style>%(css)s</style>
<link rel="stylesheet" href="%(root)sassets/page-transition.css">
<link rel="stylesheet" href="%(root)sassets/press.css">
</head>
<body>
<nav class="top-bar">
  <span class="tb-brand"><a href="%(root)s"><img class="brand-mark" src="%(root)sassets/logo-mark.png" alt="bioTriage" width="24" height="24"><span class="mini-logo">bioTriage<em>-Open</em></span></a><span>Cut through the noise. Anchor in evidence.</span></span>
  <span style="display:flex;gap:8px;align-items:center">
    <button id="theme-toggle" class="theme-btn" type="button" aria-label="Theme">&#9680;</button>
    <a class="nav-link" href="%(root)s">Home</a>
    <a class="nav-link" href="%(root)sdigest/">Digest</a>
    <a class="nav-link" href="mailto:haon.liu@outlook.com">Contact</a>
  </span>
</nav>
<div class="layout">
%(sidebar)s
<div class="page">
<div class="wrap">
  <h1>%(title)s</h1>
  <p class="lede">%(lede)s</p>
  <p class="meta">%(meta)s <button id="csvBtn" class="csv-btn" type="button">Export CSV</button></p>
  %(body)s
</div>
</div>
</div>
<footer>&copy; 2026 bioTriage-Open &middot; Independent project &middot; AI-curated summaries; verify before citing.</footer>
<script>
(function () {
  var API_BASE = 'https://1477715351-0lu4gk6z6i.ap-chengdu.tencentscf.com';
  var TOKEN_KEY = 'bt_token';
  var ids = {};

  function token() { try { return window.localStorage.getItem(TOKEN_KEY) || ''; } catch (e) { return ''; } }
  function norm(v) { return String(v == null ? '' : v).trim().toLowerCase(); }
  function paint(btn, on) {
    btn.textContent = on ? '\u2605' : '\u2606';
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    btn.classList.toggle('is-on', on);
  }
  function buttonKey(btn) { return norm(btn.getAttribute('data-key')); }

  function loadStars() {
    var t = token();
    if (!t) { return; }
    fetch(API_BASE + '/api/me/stars', { headers: { 'Authorization': 'Bearer ' + t, 'Accept': 'application/json' } })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        var items = (data && data.items) || [];
        items.forEach(function (it) { ids[norm(it.doi || it.title)] = it.id; });
        Array.prototype.forEach.call(document.querySelectorAll('.star-btn'), function (b) {
          if (ids[buttonKey(b)]) { paint(b, true); }
        });
      })
      .catch(function () {});
  }

  document.addEventListener('click', function (e) {
    var btn = e.target && e.target.closest ? e.target.closest('.star-btn') : null;
    if (!btn) { return; }
    var t = token();
    if (!t) { window.location.href = '../account/'; return; }
    var key = buttonKey(btn);
    var headers = { 'Authorization': 'Bearer ' + t, 'Accept': 'application/json' };

    if (ids[key]) {
      fetch(API_BASE + '/api/me/stars/' + ids[key], { method: 'DELETE', headers: headers })
        .then(function (r) {
          if (r.ok || r.status === 204) { delete ids[key]; paint(btn, false); }
        })
        .catch(function () {});
      return;
    }
    var body = {
      kind: 'paper',
      doi: btn.getAttribute('data-doi') || null,
      title: btn.getAttribute('data-title') || null,
      payload: { url: btn.getAttribute('data-url') || '', channel: btn.getAttribute('data-channel') || '' }
    };
    fetch(API_BASE + '/api/me/stars', {
      method: 'POST',
      headers: { 'Authorization': 'Bearer ' + t, 'Accept': 'application/json', 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        var item = d && d.item;
        if (item && item.id) { ids[key] = item.id; paint(btn, true); }
      })
      .catch(function () {});
  });

  loadStars();
})();
</script>
<script>
(function () {
  var btn = document.getElementById('csvBtn');
  if (!btn) { return; }
  function cell(v) { return '"' + String(v == null ? '' : v).replace(/"/g, '""') + '"'; }
  btn.addEventListener('click', function () {
    var rows = [['title', 'journal', 'date', 'significance', 'channel', 'url']];
    var nodes = document.querySelectorAll('.item');
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      var a = n.querySelector('h3 a');
      var summary = n.querySelector('.sum');
      var ch = n.previousElementSibling && n.previousElementSibling.className === 'ch'
        ? n.previousElementSibling.textContent : '';
      var meta = n.querySelector('.row');
      var spans = meta ? meta.querySelectorAll('span') : [];
      rows.push([
        a ? a.textContent : '',
        spans[1] ? spans[1].textContent : '',
        spans[2] ? spans[2].textContent : '',
        spans[0] ? spans[0].textContent : '',
        ch,
        a ? a.href : ''
      ]);
    }
    var csv = rows.map(function (r) { return r.map(cell).join(','); }).join('\r\n');
    var blob = new Blob(['\ufeff' + csv], { type: 'text/csv;charset=utf-8' });
    var url = URL.createObjectURL(blob);
    var link = document.createElement('a');
    link.href = url;
    link.download = document.title.replace(/[\\/:*?"<>|]/g, '-') + '.csv';
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  });
})();
</script>
%(toggle_js)s
<script src="%(root)sassets/theme-wipe.js" defer></script>
<script src="%(root)sassets/shared-transition.js" defer></script>
<script src="%(root)sassets/press.js" defer></script>
</body>
</html>""" % dict(title=title, lede=lede, total=total, nch=len(by_channel), today=today.isoformat(), meta=meta,
                   body=body, css=CSS, head_js=HEAD_JS, toggle_js=TOGGLE_JS, root=nav,
                   sidebar=sidebar_html(nav, active))


def load_digest(today, days=7):
    """取最近 days 天（含今天）的论文，可当作 1–7 天时间窗的数据源。"""
    cutoff = today - datetime.timedelta(days=days - 1)
    rows, newest = [], None
    for key, label in CHANNELS:
        path = os.path.join(SITE, key, 'data', 'papers.json')
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding='utf-8') as f:
                papers = json.load(f).get('papers', [])
        except (ValueError, OSError):
            continue
        for r in papers:
            d = parse_date(r.get('pub_date'))
            if d is None or d > today:
                continue
            if newest is None or d > newest:
                newest = d
            if d < cutoff:
                continue
            rows.append({
                'c': label, 'd': d.isoformat(), 's': str(r.get('significance') or 'Medium'),
                'f': str(r.get('confidence') or classify_design(str(r.get('title') or ''), str(r.get('abstract') or r.get('summary') or ''))[0]),
                'j': str(r.get('journal') or ''), 't': str(r.get('title') or ''),
                'u': str(r.get('url') or '#'), 'm': str(r.get('summary') or '')[:320],
                'k': str(r.get('doi') or r.get('title') or ''), 'doi': str(r.get('doi') or ''),
            })
    # 证据监测（肠道共代谢频道）
    ev_path = os.path.join(SITE, 'evidence', 'data', 'news.json')
    if os.path.isfile(ev_path):
        try:
            with open(ev_path, encoding='utf-8') as f:
                ev_rows = json.load(f).get('papers', [])
        except (ValueError, OSError):
            ev_rows = []
        for r in ev_rows:
            d = parse_date(r.get('pubDate') or r.get('pub_date'))
            if d is None or d > today:
                continue
            if newest is None or d > newest:
                newest = d
            if d < cutoff:
                continue
            rows.append({
                'c': 'Gut Microbiome Co-Metabolism', 'd': d.isoformat(),
                's': str(r.get('significance') or 'Medium'),
                'f': str(r.get('confidence') or classify_design(str(r.get('title') or ''), str(r.get('abstract') or '') or '')[0]),
                'j': str(r.get('journal') or ''), 't': str(r.get('title') or ''),
                'u': str(r.get('url') or '#'),
                'm': str(r.get('summary') or r.get('abstract') or '')[:320],
                'k': str(r.get('doi') or r.get('title') or ''), 'doi': str(r.get('doi') or ''),
            })
    rows.sort(key=lambda x: (x['d'], SIGN_RANK.get(x['s'], 0)), reverse=True)
    return rows, newest


def render_digest(today, rows, newest, nav='../'):
    """一个页面 + 顶部 1–7 天滑条。数据内嵌，前端按 pub_date 过滤。"""
    payload = json.dumps({'today': today.isoformat(), 'papers': rows}, ensure_ascii=False).replace('</', '<\\/')
    fresh = ('newest paper: %s' % newest.isoformat()) if newest else 'no dated papers found'
    meta = 'window: 1&ndash;7 days &middot; %s &middot; generated %s' % (fresh, today.isoformat())

    body = """  <h1>Literature Digest</h1>
  <p class="lede">Every channel in one list. Slide the window from 1 to 7 days.</p>
  <div class="digest-ctl">
    <label for="dayRange">Window</label>
    <input id="dayRange" type="range" min="1" max="7" step="1" value="7">
    <output id="dayOut">7 days</output>
    <span class="digest-count" id="digestCount"></span>
  </div>
  <p class="meta">__META__ <button id="csvBtn" class="csv-btn" type="button">Export CSV</button></p>
  <div id="digestBody"><p class="empty">Loading&hellip;</p></div>
"""

    script = """<script>
(function () {
  var DATA = __PAYLOAD__;
  var range = document.getElementById('dayRange');
  var out = document.getElementById('dayOut');
  var count = document.getElementById('digestCount');
  var host = document.getElementById('digestBody');

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function cutoff(days) {
    var d = new Date(DATA.today + 'T00:00:00Z');
    d.setUTCDate(d.getUTCDate() - (days - 1));
    return d.toISOString().slice(0, 10);
  }
  function itemHtml(p) {
    var sig = String(p.s || 'Medium');
    return '<article class="item" data-channel="' + esc(p.c) + '" data-date="' + esc(p.d) + '">' +
      '<div class="row"><span class="sig sig-' + sig.toLowerCase() + '">' + esc(sig) + '</span>' +
      (p.f ? '<span class="conf">' + esc(p.f) + '</span>' : '') +
      '<span>' + esc(p.j) + '</span><span>' + esc(p.d) + '</span></div>' +
      '<h3><a href="' + esc(p.u) + '" target="_blank" rel="noopener">' + esc(p.t) + '</a></h3>' +
      '<p class="sum">' + esc(p.m) + '</p>' +
      '<button class="star-btn" type="button" aria-pressed="false" data-key="' + esc(p.k) +
      '" data-doi="' + esc(p.doi) + '" data-title="' + esc(p.t) + '" data-url="' + esc(p.u) +
      '" data-channel="' + esc(p.c) + '" title="Star">&#9734;</button></article>';
  }
  function render() {
    var days = parseInt(range.value, 10) || 7;
    var from = cutoff(days);
    out.textContent = days + (days === 1 ? ' day' : ' days');
    var sel = DATA.papers.filter(function (p) { return p.d >= from && p.d <= DATA.today; });
    if (!sel.length) {
      host.innerHTML = '<p class="empty">No papers in this window.</p>';
      count.textContent = '0 papers';
      return;
    }
    var groups = [], idx = {};
    for (var i = 0; i < sel.length; i++) {
      var p = sel[i];
      if (idx[p.c] === undefined) { idx[p.c] = groups.length; groups.push({ c: p.c, items: [] }); }
      groups[idx[p.c]].items.push(p);
    }
    var html = '';
    for (var g = 0; g < groups.length; g++) {
      html += '<div class="ch">' + esc(groups[g].c) + '</div>';
      for (var k = 0; k < groups[g].items.length; k++) html += itemHtml(groups[g].items[k]);
    }
    host.innerHTML = html;
    count.textContent = sel.length + ' papers · ' + groups.length + ' channels';
  }
  range.addEventListener('input', render);
  render();
})();
</script>"""

    page = """<!DOCTYPE html>
<html lang="en" data-theme="light">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Literature Digest — bioTriage-Open</title>
<link rel="icon" type="image/png" href="__ROOT__assets/logo-mark.png">
<link rel="stylesheet" href="__ROOT__assets/nav.css">
__HEAD_JS__
<style>__CSS__</style>
<link rel="stylesheet" href="__ROOT__assets/page-transition.css">
<link rel="stylesheet" href="__ROOT__assets/press.css">
</head>
<body>
<nav class="top-bar">
  <span class="tb-brand"><a href="__ROOT__"><img class="brand-mark" src="__ROOT__assets/logo-mark.png" alt="bioTriage" width="24" height="24"><span class="mini-logo">bioTriage<em>-Open</em></span></a><span>Cut through the noise. Anchor in evidence.</span></span>
  <span style="display:flex;gap:8px;align-items:center">
    <button id="theme-toggle" class="theme-btn" type="button" aria-label="Theme">&#9680;</button>
    <a class="nav-link" href="__ROOT__">Home</a>
    <a class="nav-link" href="__ROOT__digest/">Digest</a>
    <a class="nav-link" href="mailto:haon.liu@outlook.com">Contact</a>
  </span>
</nav>
<div class="layout">
__SIDEBAR__
<div class="page">
<div class="wrap">
__BODY__
</div>
</div>
</div>
<footer>&copy; 2026 bioTriage-Open &middot; Independent project &middot; AI-curated summaries; verify before citing.</footer>
__SCRIPT__
<script>
(function () {
  var API_BASE = 'https://1477715351-0lu4gk6z6i.ap-chengdu.tencentscf.com';
  var TOKEN_KEY = 'bt_token';
  var ids = {};
  function token() { try { return window.localStorage.getItem(TOKEN_KEY) || ''; } catch (e) { return ''; } }
  function norm(v) { return String(v == null ? '' : v).trim().toLowerCase(); }
  function paint(btn, on) { btn.textContent = on ? '\u2605' : '\u2606'; btn.setAttribute('aria-pressed', on ? 'true' : 'false'); btn.classList.toggle('is-on', on); }
  function buttonKey(btn) { return norm(btn.getAttribute('data-key')); }
  function loadStars() {
    var t = token(); if (!t) { return; }
    fetch(API_BASE + '/api/me/stars', { headers: { 'Authorization': 'Bearer ' + t, 'Accept': 'application/json' } })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        var items = (data && data.items) || [];
        items.forEach(function (it) { ids[norm(it.doi || it.title)] = it.id; });
        Array.prototype.forEach.call(document.querySelectorAll('.star-btn'), function (b) { if (ids[buttonKey(b)]) { paint(b, true); } });
      }).catch(function () {});
  }
  document.addEventListener('click', function (e) {
    var btn = e.target && e.target.closest ? e.target.closest('.star-btn') : null;
    if (!btn) { return; }
    var t = token(); if (!t) { window.location.href = '../account/'; return; }
    var key = buttonKey(btn);
    var headers = { 'Authorization': 'Bearer ' + t, 'Accept': 'application/json' };
    if (ids[key]) {
      fetch(API_BASE + '/api/me/stars/' + ids[key], { method: 'DELETE', headers: headers })
        .then(function (r) { if (r.ok || r.status === 204) { delete ids[key]; paint(btn, false); } }).catch(function () {});
      return;
    }
    var body = { kind: 'paper', doi: btn.getAttribute('data-doi') || null, title: btn.getAttribute('data-title') || null,
      payload: { url: btn.getAttribute('data-url') || '', channel: btn.getAttribute('data-channel') || '' } };
    fetch(API_BASE + '/api/me/stars', { method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json' }, headers), body: JSON.stringify(body) })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { var item = d && d.item; if (item && item.id) { ids[key] = item.id; paint(btn, true); } }).catch(function () {});
  });
  loadStars();
})();
</script>
<script>
(function () {
  var btn = document.getElementById('csvBtn');
  if (!btn) { return; }
  function cell(v) { return '"' + String(v == null ? '' : v).replace(/"/g, '""') + '"'; }
  btn.addEventListener('click', function () {
    var rows = [['title', 'journal', 'date', 'significance', 'channel', 'url']];
    var nodes = document.querySelectorAll('.item');
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i], a = n.querySelector('h3 a'), meta = n.querySelector('.row');
      var spans = meta ? meta.querySelectorAll('span') : [];
      var ch = n.getAttribute('data-channel') || '';
      rows.push([a ? a.textContent : '', spans[1] ? spans[1].textContent : '', spans[2] ? spans[2].textContent : '',
                 spans[0] ? spans[0].textContent : '', ch, a ? a.href : '']);
    }
    var csv = rows.map(function (r) { return r.map(cell).join(','); }).join('\r\n');
    var blob = new Blob(['\ufeff' + csv], { type: 'text/csv;charset=utf-8' });
    var url = URL.createObjectURL(blob), link = document.createElement('a');
    link.href = url; link.download = document.title.replace(/[\\/:*?"<>|]/g, '-') + '.csv';
    document.body.appendChild(link); link.click(); document.body.removeChild(link); URL.revokeObjectURL(url);
  });
})();
</script>
__TOGGLE_JS__
<script src="__ROOT__assets/theme-wipe.js" defer></script>
<script src="__ROOT__assets/shared-transition.js" defer></script>
<script src="__ROOT__assets/press.js" defer></script>
</body>
</html>"""

    return (page
            .replace('__ROOT__', nav)
            .replace('__HEAD_JS__', HEAD_JS)
            .replace('__CSS__', CSS)
            .replace('__SIDEBAR__', sidebar_html(nav, 'digest'))
            .replace('__BODY__', body.replace('__META__', meta))
            .replace('__SCRIPT__', script.replace('__PAYLOAD__', payload))
            .replace('__TOGGLE_JS__', TOGGLE_JS))


def redirect_stub(target):
    return ('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            '<meta http-equiv="refresh" content="0; url=%s">'
            '<link rel="canonical" href="%s">'
            '<title>Moved — bioTriage-Open</title></head>'
            '<body><p>This page has moved to <a href="%s">%s</a>.</p></body></html>'
            % (target, target, target, target))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()
    today = datetime.date.today()

    rows, newest = load_digest(today, 7)
    page = render_digest(today, rows, newest, '../')
    print('  digest  papers=%d channels=%d bytes=%d' % (
        len(rows), len({r['c'] for r in rows}), len(page.encode('utf-8'))))
    if not args.dry_run:
        d = os.path.join(SITE, 'digest')
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, 'index.html'), 'w', encoding='utf-8') as f:
            f.write(page)
        for name in ('daily', 'weekly'):
            d2 = os.path.join(SITE, name)
            os.makedirs(d2, exist_ok=True)
            with open(os.path.join(d2, 'index.html'), 'w', encoding='utf-8') as f:
                f.write(redirect_stub('../digest/'))
    print('DRY-RUN' if args.dry_run else 'WRITTEN -> _site/digest, redirects _site/daily, _site/weekly')


if __name__ == '__main__':
    main()
