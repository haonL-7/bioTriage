# bioTriage-Open MCP server

A stdio [Model Context Protocol](https://modelcontextprotocol.io) server that lets any MCP-capable
assistant (Claude Desktop, Cursor, Windsurf, Cline, ...) search bioTriage-Open's 30,501-paper
library.

## Tools

| Tool | What it does |
|---|---|
| `search_papers(query, limit=10, domain="", source="")` | calls `GET /api/search` on the bioTriage-Open backend; returns title, year, journal, domain, source, snippet, link |
| `get_manifest()` | reads `/search/data/manifest.json` (total, domains, sources) |

## Register it

Claude Desktop (`claude_desktop_config.json`) or any MCP client:

```json
{
  "mcpServers": {
    "biotriage": {
      "command": "python",
      "args": ["C:/Users/Administrator/Desktop/bioTriage/mcp/biotriage_mcp.py"]
    }
  }
}
```

Optional environment variables: `BIOTRIAGE_API` (backend base URL), `BIOTRIAGE_SITE` (site base URL).

Requires Python 3.8+ and only the standard library. The server sends requests to
`https://1477715351-0lu4gk6z6i.ap-chengdu.tencentscf.com/api/search` (read-only; no account, no LLM call).
