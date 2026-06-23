"""
Self-hosted Atlassian (Jira + Confluence) MCP server with read and write tools.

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

mcp = FastMCP("atlassian")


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


def _write(method: str, path: str, json_body: dict, params: dict | None = None) -> dict | str:
    """POST/PUT helper with uniform error handling, mirroring _get.

    Returns parsed JSON on success, {} for empty (204) bodies, or an error str.
    """
    cfg_err = _require_config()
    if cfg_err:
        return cfg_err
    try:
        with _client() as c:
            r = c.request(
                method,
                path,
                json=json_body,
                params=params,
                headers={"Content-Type": "application/json"},
            )
    except httpx.HTTPError as exc:
        return f"Network error calling {path}: {exc}"
    if r.status_code >= 400:
        return f"HTTP {r.status_code} from {path}: {r.text[:500]}"
    if r.status_code == 204 or not r.content:
        return {}
    try:
        return r.json()
    except ValueError:
        return f"Non-JSON response from {path}: {r.text[:500]}"


def _post(path: str, json_body: dict, params: dict | None = None) -> dict | str:
    """POST helper. Returns parsed JSON (or {} for empty body) or error str."""
    return _write("POST", path, json_body, params)


def _put(path: str, json_body: dict, params: dict | None = None) -> dict | str:
    """PUT helper. Returns parsed JSON (or {} for empty body) or error str."""
    return _write("PUT", path, json_body, params)


def _text_to_adf(text: str) -> dict:
    """Wrap plain text into a minimal Atlassian Document Format (ADF) doc.

    Jira Cloud REST v3 requires comment/description bodies in ADF, not strings.
    Splits on blank lines into separate paragraphs; empty input yields an empty
    paragraph so the body is always valid ADF.
    """
    blocks = [b for b in text.split("\n\n")] if text else [""]
    content = [
        {
            "type": "paragraph",
            "content": ([{"type": "text", "text": block}] if block else []),
        }
        for block in blocks
    ]
    return {"type": "doc", "version": 1, "content": content}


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
# Confluence write tools
# --------------------------------------------------------------------------- #
@mcp.tool()
def confluence_create_page(
    space_key: str,
    title: str,
    body_html: str,
    parent_id: str = "",
) -> str:
    """Create a new Confluence page.

    Args:
        space_key: The space key the page belongs to, e.g. 'BDERS'.
        title: The page title (must be unique within the space).
        body_html: The page body in Confluence storage format (the same HTML
            shape returned as 'body_storage_html' by the read tools).
        parent_id: Optional numeric content ID of the parent page to nest under.
    """
    payload: dict = {
        "type": "page",
        "title": title,
        "space": {"key": space_key},
        "body": {"storage": {"value": body_html, "representation": "storage"}},
    }
    if parent_id:
        payload["ancestors"] = [{"id": parent_id}]
    data = _post("/wiki/rest/api/content", payload)
    if isinstance(data, str):
        return data

    return _dump(
        {
            "id": data.get("id"),
            "title": data.get("title"),
            "space": (data.get("space", {}) or {}).get("key"),
            "version": (data.get("version", {}) or {}).get("number"),
            "url": f"https://{SITE}/wiki{(data.get('_links', {}) or {}).get('webui', '')}",
        }
    )


@mcp.tool()
def confluence_update_page(
    page_id: str,
    title: str,
    body_html: str,
    version: str = "",
) -> str:
    """Update an existing Confluence page's title and/or body.

    Confluence requires the new version number to be exactly current + 1. If
    'version' is omitted, the current version is read automatically and bumped.

    Args:
        page_id: The numeric content ID of the page to update.
        title: The new (or unchanged) page title.
        body_html: The new page body in Confluence storage format.
        version: Optional explicit new version number; normally leave blank.

    Uses the Confluence v2 pages API for the update -- the legacy v1
    content-update endpoint is blocked on this site (returns 404).
    """
    if version:
        new_version = int(version)
    else:
        current = _get(f"/wiki/api/v2/pages/{page_id}", {})
        if isinstance(current, str):
            return current
        new_version = (current.get("version", {}) or {}).get("number", 0) + 1

    payload = {
        "id": page_id,
        "status": "current",
        "title": title,
        "body": {"representation": "storage", "value": body_html},
        "version": {"number": new_version},
    }
    data = _put(f"/wiki/api/v2/pages/{page_id}", payload)
    if isinstance(data, str):
        return data

    webui = ((data.get("_links", {}) or {}).get("webui")) or ""
    url = (
        f"https://{SITE}/wiki{webui}"
        if webui
        else f"https://{SITE}/wiki/pages/viewpage.action?pageId={data.get('id')}"
    )
    return _dump(
        {
            "id": data.get("id"),
            "title": data.get("title"),
            "version": (data.get("version", {}) or {}).get("number"),
            "url": url,
        }
    )


@mcp.tool()
def confluence_add_comment(page_id: str, body_html: str) -> str:
    """Add a comment to a Confluence page.

    Args:
        page_id: The numeric content ID of the page to comment on.
        body_html: The comment body in Confluence storage format, e.g. '<p>Hi</p>'.
    """
    payload = {
        "type": "comment",
        "container": {"id": page_id, "type": "page"},
        "body": {"storage": {"value": body_html, "representation": "storage"}},
    }
    data = _post("/wiki/rest/api/content", payload)
    if isinstance(data, str):
        return data

    return _dump(
        {
            "id": data.get("id"),
            "type": data.get("type"),
            "url": f"https://{SITE}/wiki{(data.get('_links', {}) or {}).get('webui', '')}",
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
# Jira write tools
# --------------------------------------------------------------------------- #
@mcp.tool()
def jira_create_issue(
    project_key: str,
    summary: str,
    issue_type: str = "Task",
    description: str = "",
) -> str:
    """Create a new Jira issue.

    Args:
        project_key: The project key the issue belongs to, e.g. 'BE'.
        summary: The issue summary/title.
        issue_type: The issue type name, e.g. 'Task', 'Bug', 'Story'. Default 'Task'.
        description: Optional plain-text description (converted to ADF).

    Note: projects that require custom fields on creation will reject this with
    an HTTP 400 listing the missing fields. Use jira_list_fields to identify them.
    """
    fields: dict = {
        "project": {"key": project_key},
        "summary": summary,
        "issuetype": {"name": issue_type},
    }
    if description:
        fields["description"] = _text_to_adf(description)
    data = _post("/rest/api/3/issue", {"fields": fields})
    if isinstance(data, str):
        return data

    key = data.get("key")
    return _dump(
        {
            "key": key,
            "id": data.get("id"),
            "url": f"https://{SITE}/browse/{key}" if key else None,
        }
    )


@mcp.tool()
def jira_add_comment(issue_key: str, body: str) -> str:
    """Add a comment to a Jira issue.

    Args:
        issue_key: The issue key, e.g. 'BE-1234'.
        body: The comment text (plain text, converted to ADF).
    """
    data = _post(
        f"/rest/api/3/issue/{issue_key}/comment", {"body": _text_to_adf(body)}
    )
    if isinstance(data, str):
        return data

    return _dump(
        {
            "id": data.get("id"),
            "created": data.get("created"),
            "author": (data.get("author", {}) or {}).get("displayName"),
            "url": f"https://{SITE}/browse/{issue_key}",
        }
    )


@mcp.tool()
def jira_transition_issue(issue_key: str, transition: str, comment: str = "") -> str:
    """Move a Jira issue through its workflow (change its status).

    Args:
        issue_key: The issue key, e.g. 'BE-1234'.
        transition: Either a numeric transition id, or a status/transition name
            (e.g. 'In Progress', 'Done') resolved case-insensitively against the
            transitions currently available for the issue.
        comment: Optional plain-text comment added as part of the transition.
    """
    # Look up the transitions available right now for this issue.
    avail = _get(f"/rest/api/3/issue/{issue_key}/transitions", {})
    if isinstance(avail, str):
        return avail
    transitions = avail.get("transitions", []) or []

    transition_id = None
    if transition.isdigit():
        transition_id = transition
    else:
        want = transition.strip().lower()
        for t in transitions:
            name = (t.get("name") or "").lower()
            to_status = ((t.get("to", {}) or {}).get("name") or "").lower()
            if want in (name, to_status):
                transition_id = t.get("id")
                break

    if not transition_id:
        options = [
            {"id": t.get("id"), "name": t.get("name"), "to": (t.get("to", {}) or {}).get("name")}
            for t in transitions
        ]
        return _dump(
            {
                "error": f"No transition matching '{transition}' for {issue_key}.",
                "available_transitions": options,
            }
        )

    payload: dict = {"transition": {"id": transition_id}}
    if comment:
        payload["update"] = {"comment": [{"add": {"body": _text_to_adf(comment)}}]}
    result = _post(f"/rest/api/3/issue/{issue_key}/transitions", payload)
    if isinstance(result, str):
        return result

    # The transition endpoint returns 204 No Content on success.
    resolved = next((t for t in transitions if t.get("id") == transition_id), {})
    return _dump(
        {
            "issue": issue_key,
            "transition_applied": resolved.get("name"),
            "new_status": (resolved.get("to", {}) or {}).get("name"),
            "url": f"https://{SITE}/browse/{issue_key}",
        }
    )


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
