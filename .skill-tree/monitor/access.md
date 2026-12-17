# Local monitor boundary

Run the monitor only from a trusted source checkout on a trusted local machine. The [access module](access.py) provides an explicit foreground listener for the desktop shell. Importing the module starts nothing. A caller supplies the complete list of authorized physical project roots at startup. Use the canonical checkout for each project. Linked worktrees, root aliases through symlinks and paths supplied by the browser cannot add a project. No installation or workflow hook is required.

## Local API

```python
from access import Monitor, register

projects = register(authorized_roots)
server = Monitor(projects, assets=public_shell)
server.run()
```

The listener binds only to IPv4 loopback on a fresh operating-system port. A trusted launcher can open `server.origin + "/#" + server.key` or present the link locally. Keep the link private. The key belongs to one process. The fragment stays outside HTTP request paths. The server keeps no access log. Public GET requests can only return the explicitly supplied static assets. Keep credentials and project data out of the public assets.

A browser sends an empty POST with the exact loopback Host, matching Origin and `Authorization: Bearer <key>`. Cross-site fetches, mismatched origins, ambiguous credentials, request bodies and arbitrary paths are refused. No cross-origin access is enabled. Responses forbid caching and framing.

| Endpoint | Scope |
| --- | --- |
| `/projects` | Opaque handles and display names for the startup selection |
| `/snapshot/p1` | One coherent observation for the selected project, including every open run |
| `/stop` | End the monitor process only |

The server handles one request at a time. Ctrl+C or an authenticated stop closes the listener and registered observers. No daemon, periodic network request, background queue read or workflow operation runs while waiting for a request. Closing a browser tab alone can leave a foreground listener idle. Stop the listener to release the port and invalidate the link.

## Display data and limits

One [reader](README.md) per selected project checks the original directory binding on each observation. The application rejects a changed root or Git directory, unsafe links, missing inputs and busy or inconsistent snapshots. A stale response keeps previous display rows from the same project and suppresses active signals. An unavailable response contains no rows. The caller must display freshness and keep project selections separate.

The response contains a status and an opaque generation fingerprint. Task rows contain the ID, bounded title, queue state, numeric priority, claimed run ID and an activity flag. Active work requires a matching claim, current task, run phase and implementation progress. Run rows contain the ID, phase and optional directly evidenced provider from the [identity index](identity.md). Trusted embedding code can supply explicit `HostEvidence` records to `Project`. Run labels never come from the branch, chat, role or a neighboring session.

The API excludes bodies, paths, prompts, transcripts, arbitrary diagnostics, links, event logs and control over Skill Tree. Display labels reject markup delimiters, control characters and common credential and path patterns. A title can still contain private prose. Authorize only projects whose titles and project names are suitable for display. The capability protects a local browser boundary. The reader assumes trusted metadata producers and cooperative filesystem updates. A hostile local account, malicious browser extension or adversary controlling the source checkout is outside the trust model.

Run `python3 -B .skill-tree/tests/test-monitor-access.py` from the repository root. Tests use disposable projects, real loopback requests, simulated host labels and interrupted publication markers. The suite checks response scope, explicit selection, symlink rejection, listener shutdown and unchanged project data.
