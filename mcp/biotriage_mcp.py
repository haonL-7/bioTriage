#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bioTriage-Open MCP server — stdio, JSON-RPC 2.0, newline-delimited.

Tools:
  search_papers(query, limit=10, domain="", source="")  -> GET /api/search
  get_manifest()                                        -> GET /search/data/manifest.json

Usage (Claude Desktop / Cursor / Windsurf ...):
  { "mcpServers": { "biotriage": { "command": "python", "args": ["<this file>"] } } }

Environment: BIOTRIAGE_API overrides the backend base URL.
"""
import json
import os
import sys
import urllib.parse
import urllib.request

API_BASE = os.environ.get("BIOTRIAGE_API", "https://1477715351-0lu4gk6z6i.ap-chengdu.tencentscf.com").rstrip("/")
SITE_BASE = os.environ.get("BIOTRIAGE_SITE", "https://haonl-7.github.io/bioTriage").rstrip("/")
TIMEOUT = 20

TOOLS = [
    {
        "name": "search_papers",
        "description": "Search bioTriage-Open's 30,501-paper life-sciences library (title + abstract snippet). Returns title, year, journal, domain, source, snippet and link.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "keywords; all terms must match"},
                "limit": {"type": "integer", "description": "1-50, default 10", "default": 10},
                "domain": {"type": "string", "description": "optional domain filter, e.g. computational-genomics"},
                "source": {"type": "string", "description": "optional: aella | biortriage | evidence"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_manifest",
        "description": "Search index manifest: total papers, shards, per-domain and per-source counts.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "biotriage-mcp/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.loads(r.read().decode("utf-8"))


def search_papers(query, limit=10, domain="", source=""):
    limit = max(1, min(50, int(limit or 10)))
    params = {"q": query, "limit": limit}
    if domain:
        params["domain"] = domain
    if source:
        params["source"] = source
    return _get(API_BASE + "/api/search?" + urllib.parse.urlencode(params))


def call_tool(name, args):
    args = args or {}
    if name == "search_papers":
        q = str(args.get("query") or "").strip()
        if not q:
            return {"isError": True, "content": [{"type": "text", "text": "query is required"}]}
        data = search_papers(q, args.get("limit", 10), args.get("domain", ""), args.get("source", ""))
        lines = ["%s matches (showing %s)" % (data.get("total", 0), data.get("returned", 0))]
        for r in data.get("results", []):
            lines.append("- %s — %s %s [%s · %s] %s" % (
                r.get("title", ""), r.get("journal", ""), r.get("year", ""),
                r.get("domain", ""), r.get("source", ""), r.get("url", "")))
        return {"content": [{"type": "text", "text": "\n".join(lines)}], "structuredContent": data}
    if name == "get_manifest":
        data = _get(SITE_BASE + "/search/data/manifest.json")
        brief = {k: data.get(k) for k in ("built", "total", "domains", "sources")}
        return {"content": [{"type": "text", "text": json.dumps(brief, ensure_ascii=False)}]}
    return {"isError": True, "content": [{"type": "text", "text": "unknown tool: %s" % name}]}


def handle(msg):
    method = msg.get("method")
    mid = msg.get("id")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": (msg.get("params") or {}).get("protocolVersion") or "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "biotriage-open", "version": "1.0.0"},
        }}
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = msg.get("params") or {}
        try:
            result = call_tool(params.get("name"), params.get("arguments"))
        except Exception as exc:
            result = {"isError": True, "content": [{"type": "text", "text": "error: %s: %s" % (type(exc).__name__, exc)}]}
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    if mid is None:
        return None
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found: %s" % method}}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        resp = handle(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
