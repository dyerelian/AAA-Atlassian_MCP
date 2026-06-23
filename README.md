# atlassian-mcp (self-hosted)

A small MCP server you own and run yourself. It talks **directly** to our
Atlassian Cloud REST APIs (`autoclub.atlassian.net`) over HTTPS using *your own*
Personal API token. No third-party MCP relay; no app installed on the Atlassian
instance. Each person runs their own copy with their own token, so all access is
scoped to your individual Jira/Confluence permissions.

It exposes both **read** tools (HTTP GET) and **write** tools (POST/PUT). All
writes act as you, within your own permissions, and Claude Code prompts for
approval before each write call.

## Tools

### Jira
| Tool | Access | What it does |
|------|--------|--------------|
| `jira_search` | read | Search Jira issues by JQL |
| `jira_get_issue` | read | Get one issue by key (with description + comments) |
| `jira_myself` | read | Current authenticated user (accountId/name/email) — for `currentUser()` JQL |
| `jira_list_fields` | read | List all fields, mapping `customfield_xxxxx` → human names |
| `jira_list_projects` | read | List/search projects visible to you |
| `jira_get_transitions` | read | Workflow transitions currently available for an issue |
| `jira_get_changelog` | read | Change history (who changed what, when) for an issue |
| `jira_create_issue` | **write** | Create an issue (project key, summary, type, description) |
| `jira_add_comment` | **write** | Add a comment to an issue |
| `jira_transition_issue` | **write** | Move an issue through its workflow (by id or status name), optional comment |

### Jira Agile (boards & sprints)
| Tool | Access | What it does |
|------|--------|--------------|
| `jira_get_boards` | read | List Agile boards (Scrum/Kanban) |
| `jira_get_sprints` | read | List sprints for a board (Scrum boards only) |
| `jira_sprint_issues` | read | List the issues in a sprint |

### Confluence
| Tool | Access | What it does |
|------|--------|--------------|
| `confluence_search` | read | Search Confluence by CQL |
| `confluence_get_page` | read | Get one page/blog by ID (with body) |
| `confluence_get_page_by_title` | read | Get a page by space key + exact title (with body) |
| `confluence_list_spaces` | read | List spaces visible to you |
| `confluence_get_page_children` | read | List immediate child pages of a page |
| `confluence_get_comments` | read | List comments on a page (with bodies) |
| `confluence_create_page` | **write** | Create a page (space key, title, storage-format HTML, optional parent) |
| `confluence_update_page` | **write** | Update a page's title/body (auto-increments version) |
| `confluence_add_comment` | **write** | Add a comment to a page |

> **Body formats for writes:** Jira `description`/`comment` take plain text (the
> server wraps it in Atlassian Document Format for you). Confluence `body_html`
> takes Confluence **storage format** — the same HTML shape the read tools return
> as `body_storage_html`.

## Prerequisites
- **Python 3.12+** with the Windows `py` launcher.
- Python packages: **`mcp`** and **`httpx`**.
  ```powershell
  py -m pip install --user mcp httpx
  ```
  > **Behind the corporate proxy?** `pip` may fail with
  > `CERTIFICATE_VERIFY_FAILED` because it doesn't trust the company's
  > TLS-intercepting root CA. If so, install with trusted hosts:
  > ```powershell
  > py -m pip install --user mcp httpx `
  >     --trusted-host pypi.org --trusted-host files.pythonhosted.org
  > ```
  > (The running server itself does **not** need this workaround — see
  > [Corporate TLS / certificates](#corporate-tls--certificates) below.)

## Install

1. **Get the files.** Copy this `atlassian-mcp` folder anywhere on your machine,
   e.g. `C:\Users\<you>\atlassian-mcp`. Note the full path to `server.py` — you
   need it for the registration step. (Examples below use `<INSTALL_DIR>` as a
   stand-in for wherever you put it.)

2. **Create your API token.**
   1. Go to https://id.atlassian.com/manage-profile/security/api-tokens
   2. **Create API token**, label it (e.g. `claude-code-mcp`), copy the value.
   3. Treat this token like a password — it grants your full Jira/Confluence access.

3. **Register with Claude Code** (use *your* email and *your* token):
   ```powershell
   claude mcp add --transport stdio my-atlassian `
       --env ATLASSIAN_SITE=autoclub.atlassian.net `
       --env ATLASSIAN_EMAIL=you@clublabs.com `
       --env ATLASSIAN_API_TOKEN=PASTE_YOUR_TOKEN_HERE `
       -- py <INSTALL_DIR>\server.py
   ```

4. **Restart Claude Code** (or run `/mcp` and reconnect `my-atlassian` to check
   health). Optionally remove the official server if you want this to be the only
   Atlassian one: `claude mcp remove atlassian`.

## Quick manual test (optional)
Confirms your token + network work before wiring into Claude Code:
```powershell
$env:ATLASSIAN_SITE="autoclub.atlassian.net"
$env:ATLASSIAN_EMAIL="you@clublabs.com"
$env:ATLASSIAN_API_TOKEN="PASTE_YOUR_TOKEN_HERE"
py <INSTALL_DIR>\server.py   # Ctrl+C to stop (it waits on stdio)
```

## Corporate TLS / certificates
On the corporate network, all HTTPS is intercepted by a proxy that re-signs
traffic with an internal root CA. Python's default trust bundle (`certifi`)
doesn't include that CA, which previously caused every request to fail with:

```
[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed:
unable to get local issuer certificate
```

`server.py` handles this by trusting the **Windows system certificate store**
(where the corporate root CA already lives), instead of the bundled `certifi`
roots:

```python
_SSL_CONTEXT = ssl.create_default_context()
_SSL_CONTEXT.load_default_certs()        # pulls in the Windows trust store
# ... passed to httpx.Client(verify=_SSL_CONTEXT)
```

This requires no extra packages and works for anyone on a managed Windows
machine where the corporate CA is installed (it is, by default). If you're on a
network **without** TLS interception, it still works — the standard public roots
are in the Windows store too.

## Security notes
- The API token grants your full Jira/Confluence access — treat it like a password.
  Prefer passing it via the `--env` registration above rather than hard-coding.
  Note: `claude mcp add` stores the value in plaintext in your `.claude.json`,
  so don't sync/commit that file anywhere shared, and rotate the token if it leaks.
- This server can **write** (create issues/pages, add comments, transition issues).
  Writes act as you and are scoped to your own Jira/Confluence permissions, and
  Claude Code prompts for approval before each write call — but there is no
  built-in undo, so review what a tool is about to do before approving it.
- All traffic is your machine -> `https://autoclub.atlassian.net` only.
