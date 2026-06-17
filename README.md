# atlassian-mcp (self-hosted, read-only)

A small MCP server you own and run yourself. It talks **directly** to our
Atlassian Cloud REST APIs (`autoclub.atlassian.net`) over HTTPS using *your own*
Personal API token. No third-party MCP relay; no app installed on the Atlassian
instance. Each person runs their own copy with their own token, so all access is
scoped to your individual Jira/Confluence permissions.

## Tools
All tools are **read-only** (HTTP GET).

### Jira
| Tool | What it does |
|------|--------------|
| `jira_search` | Search Jira issues by JQL |
| `jira_get_issue` | Get one issue by key (with description + comments) |
| `jira_myself` | Current authenticated user (accountId/name/email) — for `currentUser()` JQL |
| `jira_list_fields` | List all fields, mapping `customfield_xxxxx` → human names |
| `jira_list_projects` | List/search projects visible to you |
| `jira_get_transitions` | Workflow transitions currently available for an issue |
| `jira_get_changelog` | Change history (who changed what, when) for an issue |

### Jira Agile (boards & sprints)
| Tool | What it does |
|------|--------------|
| `jira_get_boards` | List Agile boards (Scrum/Kanban) |
| `jira_get_sprints` | List sprints for a board (Scrum boards only) |
| `jira_sprint_issues` | List the issues in a sprint |

### Confluence
| Tool | What it does |
|------|--------------|
| `confluence_search` | Search Confluence by CQL |
| `confluence_get_page` | Get one page/blog by ID (with body) |
| `confluence_get_page_by_title` | Get a page by space key + exact title (with body) |
| `confluence_list_spaces` | List spaces visible to you |
| `confluence_get_page_children` | List immediate child pages of a page |
| `confluence_get_comments` | List comments on a page (with bodies) |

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
- This server is **read-only**: it exposes no create/update/delete tools.
- All traffic is your machine -> `https://autoclub.atlassian.net` only.

## Adding write tools later
Add new `@mcp.tool()` functions that issue `POST`/`PUT` (e.g. via a `_post` helper
mirroring `_get`). Keep them in a separate, clearly-named server if you want to
preserve a read-only build.
