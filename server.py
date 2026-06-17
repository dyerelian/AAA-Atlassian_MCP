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


@mcp.tool()
def confluence_list_spaces(limit: int = 25) -> str:
    """List Confluence spaces visible to you.

    Args:
        limit: Max number of results (1-100).
    """
    data = _get("/wiki/rest/api/space", {"limit": max(1, min(limit, 100))})
    if isinstance(data, str):
        return data

    spaces = [
        {
            "key": s.get("key"),
            "name": s.get("name"),
            "type": s.get("type"),
            "url": f"https://{SITE}/wiki{(s.get('_links', {}) or {}).get('webui', '')}",
        }
        for s in data.get("results", [])
    ]
    return _dump({"count": len(spaces), "spaces": spaces})


@mcp.tool()
def confluence_get_page_by_title(space_key: str, title: str) -> str:
    """Fetch a Confluence page by its space key and exact title, including body.

    Args:
        space_key: The space key, e.g. 'BDERS'.
        title: The exact page title.
    """
    data = _get(
        "/wiki/rest/api/content",
        {
            "spaceKey": space_key,
            "title": title,
            "expand": "body.storage,version,space",
        },
    )
    if isinstance(data, str):
        return data

    results = data.get("results", [])
    if not results:
        return f"No page found in space '{space_key}' with title '{title}'."

    page = results[0]
    body = (page.get("body", {}).get("storage", {}) or {}).get("value", "")
    return _dump(
        {
            "id": page.get("id"),
            "type": page.get("type"),
            "title": page.get("title"),
            "space": (page.get("space", {}) or {}).get("key"),
            "version": (page.get("version", {}) or {}).get("number"),
            "url": f"https://{SITE}/wiki{(page.get('_links', {}) or {}).get('webui', '')}",
            "body_storage_html": body,
        }
    )


@mcp.tool()
def confluence_get_page_children(page_id: str, limit: int = 25) -> str:
    """List the immediate child pages of a Confluence page.

    Args:
        page_id: The numeric content ID of the parent page.
        limit: Max number of results (1-100).
    """
    data = _get(
        f"/wiki/rest/api/content/{page_id}/child/page",
        {"limit": max(1, min(limit, 100))},
    )
    if isinstance(data, str):
        return data

    children = [
        {
            "id": c.get("id"),
            "title": c.get("title"),
            "type": c.get("type"),
            "url": f"https://{SITE}/wiki{(c.get('_links', {}) or {}).get('webui', '')}",
        }
        for c in data.get("results", [])
    ]
    return _dump({"count": len(children), "children": children})


@mcp.tool()
def confluence_get_comments(page_id: str, limit: int = 25) -> str:
    """List comments on a Confluence page, including their bodies.

    Args:
        page_id: The numeric content ID of the page.
        limit: Max number of results (1-100).
    """
    data = _get(
        f"/wiki/rest/api/content/{page_id}/child/comment",
        {"limit": max(1, min(limit, 100)), "expand": "body.storage,version"},
    )
    if isinstance(data, str):
        return data

    comments = [
        {
            "id": c.get("id"),
            "title": c.get("title"),
            "version": (c.get("version", {}) or {}).get("number"),
            "body_storage_html": (c.get("body", {}).get("storage", {}) or {}).get(
                "value", ""
            ),
        }
        for c in data.get("results", [])
    ]
    return _dump({"count": len(comments), "comments": comments})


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


@mcp.tool()
def jira_myself() -> str:
    """Return the current authenticated Jira user (accountId, name, email).

    Useful for building JQL such as 'assignee = currentUser()'.
    """
    data = _get("/rest/api/3/myself", {})
    if isinstance(data, str):
        return data

    return _dump(
        {
            "accountId": data.get("accountId"),
            "displayName": data.get("displayName"),
            "email": data.get("emailAddress"),
            "active": data.get("active"),
            "timeZone": data.get("timeZone"),
        }
    )


@mcp.tool()
def jira_list_fields() -> str:
    """List all Jira fields, mapping custom field IDs to human-readable names.

    Helps interpret 'customfield_xxxxx' values returned by jira_get_issue.
    """
    data = _get("/rest/api/3/field", {})
    if isinstance(data, str):
        return data

    fields = [
        {
            "id": fld.get("id"),
            "name": fld.get("name"),
            "custom": fld.get("custom"),
            "type": (fld.get("schema", {}) or {}).get("type"),
        }
        for fld in (data if isinstance(data, list) else [])
    ]
    return _dump({"count": len(fields), "fields": fields})


@mcp.tool()
def jira_list_projects(query: str = "", limit: int = 25) -> str:
    """List/search Jira projects visible to you.

    Args:
        query: Optional text to filter by project name or key.
        limit: Max number of results (1-100).
    """
    params = {"maxResults": max(1, min(limit, 100))}
    if query:
        params["query"] = query
    data = _get("/rest/api/3/project/search", params)
    if isinstance(data, str):
        return data

    projects = [
        {
            "key": p.get("key"),
            "name": p.get("name"),
            "id": p.get("id"),
            "type": p.get("projectTypeKey"),
            "lead": (p.get("lead", {}) or {}).get("displayName"),
        }
        for p in data.get("values", [])
    ]
    return _dump({"total": data.get("total", len(projects)), "projects": projects})


@mcp.tool()
def jira_get_transitions(issue_key: str) -> str:
    """List the workflow transitions currently available for a Jira issue.

    Args:
        issue_key: The issue key, e.g. 'BE-1234'.
    """
    data = _get(f"/rest/api/3/issue/{issue_key}/transitions", {})
    if isinstance(data, str):
        return data

    transitions = [
        {
            "id": t.get("id"),
            "name": t.get("name"),
            "to_status": (t.get("to", {}) or {}).get("name"),
        }
        for t in data.get("transitions", [])
    ]
    return _dump({"count": len(transitions), "transitions": transitions})


@mcp.tool()
def jira_get_changelog(issue_key: str, limit: int = 25) -> str:
    """Fetch the change history (who changed what, when) for a Jira issue.

    Args:
        issue_key: The issue key, e.g. 'BE-1234'.
        limit: Max number of history entries (1-100).
    """
    data = _get(
        f"/rest/api/3/issue/{issue_key}/changelog",
        {"maxResults": max(1, min(limit, 100))},
    )
    if isinstance(data, str):
        return data

    history = [
        {
            "author": (entry.get("author", {}) or {}).get("displayName"),
            "created": entry.get("created"),
            "changes": [
                {
                    "field": it.get("field"),
                    "from": it.get("fromString"),
                    "to": it.get("toString"),
                }
                for it in entry.get("items", [])
            ],
        }
        for entry in data.get("values", [])
    ]
    return _dump({"total": data.get("total", len(history)), "history": history})


# --------------------------------------------------------------------------- #
# Jira Agile (boards & sprints) tools
# --------------------------------------------------------------------------- #
@mcp.tool()
def jira_get_boards(query: str = "", limit: int = 25) -> str:
    """List Agile boards (Scrum/Kanban) visible to you.

    Args:
        query: Optional text to filter by board name.
        limit: Max number of results (1-100).
    """
    params = {"maxResults": max(1, min(limit, 100))}
    if query:
        params["name"] = query
    data = _get("/rest/agile/1.0/board", params)
    if isinstance(data, str):
        return data

    boards = [
        {
            "id": b.get("id"),
            "name": b.get("name"),
            "type": b.get("type"),
            "project": (b.get("location", {}) or {}).get("projectKey"),
        }
        for b in data.get("values", [])
    ]
    return _dump({"total": data.get("total", len(boards)), "boards": boards})


@mcp.tool()
def jira_get_sprints(board_id: int, state: str = "active", limit: int = 25) -> str:
    """List sprints for an Agile board.

    Args:
        board_id: The numeric board ID (see jira_get_boards).
        state: Sprint state filter: 'active', 'future', 'closed', or '' for all.
        limit: Max number of results (1-100).
    """
    params = {"maxResults": max(1, min(limit, 100))}
    if state:
        params["state"] = state
    data = _get(f"/rest/agile/1.0/board/{board_id}/sprint", params)
    if isinstance(data, str):
        return data

    sprints = [
        {
            "id": s.get("id"),
            "name": s.get("name"),
            "state": s.get("state"),
            "startDate": s.get("startDate"),
            "endDate": s.get("endDate"),
        }
        for s in data.get("values", [])
    ]
    return _dump({"count": len(sprints), "sprints": sprints})


@mcp.tool()
def jira_sprint_issues(sprint_id: int, limit: int = 25) -> str:
    """List the issues in a sprint.

    Args:
        sprint_id: The numeric sprint ID (see jira_get_sprints).
        limit: Max number of results (1-100).
    """
    data = _get(
        f"/rest/agile/1.0/sprint/{sprint_id}/issue",
        {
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
                "updated": f.get("updated"),
                "url": f"https://{SITE}/browse/{issue.get('key')}",
            }
        )
    return _dump({"count": len(issues), "issues": issues})


if __name__ == "__main__":
    mcp.run()  # stdio transport by default
