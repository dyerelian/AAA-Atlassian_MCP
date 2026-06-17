"""
Self-hosted, read-only Atlassian (Jira + Confluence) MCP server.

Talks DIRECTLY to your Atlassian Cloud REST APIs over HTTPS using a Personal
API token (HTTP Basic auth). No third-party MCP relay, no app install on the
instance -- the only network calls are between this machine and your site.

Auth (set these environment variables):
    ATLASSIAN_SITE       e.g. autoclub.atlassian.net   (no https://)
    ATLASSIAN_EMAIL      your Atlassian account email
    ATLASSIAN_API_TOKEN  token from https://id.atlassian.com/manage-profile/security/api-tokens

Run:
    py C:\\Users\\E724101\\atlassian-mcp\\server.py        (stdio transport)

Register with Claude Code:
    claude mcp add --transport stdio my-atlassian `
        --env ATLASSIAN_SITE=autoclub.atlassian.net `
        --env ATLASSIAN_EMAIL=you@clublabs.com `
        --env ATLASSIAN_API_TOKEN=xxxx `
        -- py C:\\Users\\E724101\\atlassian-mcp\\server.py
"""

import json
import os
import ssl

import httpx
from mcp.server.fastmcp import FastMCP

# Trust the Windows system certificate store (where corporate TLS-intercepting
# root CAs live). Without this, httpx uses the bundled certifi roots and fails
# with CERTIFICATE_VERIFY_FAILED behind a corporate proxy.
_SSL_CONTEXT = ssl.create_default_context()
_SSL_CONTEXT.load_default_certs()

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
SITE = os.environ.get("ATLASSIAN_SITE", "").strip().replace("https://", "").rstrip("/")
EMAIL = os.environ.get("ATLASSIAN_EMAIL", "").strip()
TOKEN = os.environ.get("ATLASSIAN_API_TOKEN", "").strip()

# Cap how much text any single tool returns so we never blow up the context.
MAX_CHARS = 20_000

mcp = FastMCP("atlassian-readonly")


def _require_config() -> str | None:
    """Return an error message if required env vars are missing, else None."""
    missing = [
        name
        for name, val in (
            ("ATLASSIAN_SITE", SITE),
            ("ATLASSIAN_EMAIL", EMAIL),
            ("ATLASSIAN_API_TOKEN", TOKEN),
        )
        if not val
    ]
    if missing:
        return f"Missing required environment variable(s): {', '.join(missing)}"
    return None


def _client() -> httpx.Client:
    """An HTTPS client pre-configured with Basic auth and JSON headers."""
    return httpx.Client(
        base_url=f"https://{SITE}",
        auth=(EMAIL, TOKEN),
        headers={"Accept": "application/json"},
        timeout=30.0,
        verify=_SSL_CONTEXT,
    )


def _dump(obj) -> str:
    """JSON-encode and truncate to keep responses bounded."""
    text = json.dumps(obj, indent=2, ensure_ascii=False)
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS] + f"\n... [truncated at {MAX_CHARS} chars]"
    return text


def _get(path: str, params: dict) -> dict | str:
    """GET helper with uniform error handling. Returns parsed JSON or error str."""
    cfg_err = _require_config()
    if cfg_err:
        return cfg_err
    try:
        with _client() as c:
            r = c.get(path, params=params)
    except httpx.HTTPError as exc:
        return f"Network error calling {path}: {exc}"
    if r.status_code >= 400:
        return f"HTTP {r.status_code} from {path}: {r.text[:500]}"
    try:
        return r.json()
    except ValueError:
        return f"Non-JSON response from {path}: {r.text[:500]}"


# --------------------------------------------------------------------------- #
# Confluence tools
# --------------------------------------------------------------------------- #
@mcp.tool()
def confluence_search(cql: str, limit: int = 25) -> str:
    """Search Confluence content using a CQL query.

    Args:
        cql: A Confluence Query Language string,
             e.g. 'space = BDERS AND text ~ "battery"'.
        limit: Max number of results (1-100).
    """
    data = _get("/wiki/rest/api/search", {"cql": cql, "limit": max(1, min(limit, 100))})
    if isinstance(data, str):
        return data

    results = []
    for item in data.get("results", []):
        content = item.get("content", {}) or {}
        webui = (content.get("_links", {}) or {}).get("webui", "")
        results.append(
            {
                "id": content.get("id"),
                "type": content.get("type"),
                "title": item.get("title"),
                "excerpt": item.get("excerpt"),
                "lastModified": item.get("friendlyLastModified"),
                "url": f"https://{SITE}/wiki{webui}" if webui else None,
            }
        )
    return _dump({"total": data.get("totalSize", len(results)), "results": results})


@mcp.tool()
def confluence_get_page(page_id: str) -> str:
    """Fetch a single Confluence page (or blog post) by ID, including its body.

    Args:
        page_id: The numeric content ID, e.g. '4573265923'.
    """
    data = _get(
        f"/wiki/rest/api/content/{page_id}",
        {"expand": "body.storage,version,space,history.lastUpdated"},
    )
    if isinstance(data, str):
        return data

    body = (data.get("body", {}).get("storage", {}) or {}).get("value", "")
    return _dump(
        {
            "id": data.get("id"),
            "type": data.get("type"),
            "title": data.get("title"),
            "space": (data.get("space", {}) or {}).get("key"),
            "version": (data.get("version", {}) or {}).get("number"),
            "url": f"https://{SITE}/wiki{(data.get('_links', {}) or {}).get('webui', '')}",
            "body_storage_html": body,
        }
    )


# --------------------------------------------------------------------------- #
# Jira tools
# --------------------------------------------------------------------------- #
@mcp.tool()
def jira_search(jql: str, limit: int = 25) -> str:
    """Search Jira issues using a JQL query (enhanced /search/jql endpoint).

    Args:
        jql: A Jira Query Language string,
             e.g. 'project = BE AND status != Done ORDER BY updated DESC'.
        limit: Max number of results (1-100).
    """
    data = _get(
        "/rest/api/3/search/jql",
        {
            "jql": jql,
            "maxResults": max(1, min(limit, 100)),
            "fields": "summary,status,issuetype,assignee,priority,updated",
        },
    )
    if isinstance(data, str):
        return data

    issues = []
    for issue in data.get("issues", []):
        f = issue.get("fields", {}) or {}
        issues.append(
            {
                "key": issue.get("key"),
                "summary": f.get("summary"),
                "type": (f.get("issuetype", {}) or {}).get("name"),
                "status": (f.get("status", {}) or {}).get("name"),
                "assignee": (f.get("assignee", {}) or {}).get("displayName"),
                "priority": (f.get("priority", {}) or {}).get("name"),
                "updated": f.get("updated"),
                "url": f"https://{SITE}/browse/{issue.get('key')}",
            }
        )
    return _dump({"count": len(issues), "isLast": data.get("isLast"), "issues": issues})


@mcp.tool()
def jira_get_issue(issue_key: str) -> str:
    """Fetch a single Jira issue by key, including description and comments.

    Args:
        issue_key: The issue key, e.g. 'BE-1234'.
    """
    data = _get(
        f"/rest/api/3/issue/{issue_key}",
        {"fields": "*all", "expand": "renderedFields"},
    )
    if isinstance(data, str):
        return data

    f = data.get("fields", {}) or {}
    rendered = data.get("renderedFields", {}) or {}
    comments = (f.get("comment", {}) or {}).get("comments", [])
    return _dump(
        {
            "key": data.get("key"),
            "summary": f.get("summary"),
            "type": (f.get("issuetype", {}) or {}).get("name"),
            "status": (f.get("status", {}) or {}).get("name"),
            "assignee": (f.get("assignee", {}) or {}).get("displayName"),
            "reporter": (f.get("reporter", {}) or {}).get("displayName"),
            "priority": (f.get("priority", {}) or {}).get("name"),
            "created": f.get("created"),
            "updated": f.get("updated"),
            "labels": f.get("labels"),
            "description_html": rendered.get("description"),
            "comments": [
                {
                    "author": (c.get("author", {}) or {}).get("displayName"),
                    "created": c.get("created"),
                    "body": c.get("body"),
                }
                for c in comments[-10:]  # last 10 comments
            ],
            "url": f"https://{SITE}/browse/{data.get('key')}",
        }
    )


if __name__ == "__main__":
    mcp.run()  # stdio transport by default
