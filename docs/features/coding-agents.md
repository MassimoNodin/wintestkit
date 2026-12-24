# Coding agents

Give a coding agent the same view of your suite and your application that you have, so it reuses what is there instead of
inventing it.

<img src="../images/mcp-prompt.png" width="450" alt="The prompt that adds the MCP server to a coding agent, with a Copy prompt button">

## Why use it

- **No made-up locators.** The agent looks up real controls in the running application and tries a locator before it
  uses it.
- **Less duplicate code.** It can search your pages and flows for something that already does the job.
- **You decide what it may do.** At first it can only read your project's source. Looking at the application and running
  flows are separate permissions.
- **Works with your agent.** Any agent that supports MCP can use the server. Others can use the same commands with
  `--json`.

## How to connect an agent

1. In VS Code, choose the MCP button in the title of the WinTestKit sidebar.
2. Choose **Copy prompt** and paste it into your agent.
3. Answer its question about what it may do. It adds the server to its own list.

To do it by hand, install the extra in your project's Python environment and add this to the agent's configuration, with
your own paths:

```powershell
pip install --pre "wintestkit[mcp]"
```

```json
{
  "mcpServers": {
    "wintestkit": {
      "command": "C:\\path\\to\\project\\.venv\\Scripts\\python.exe",
      "args": ["-m", "wintestkit", "mcp", "--stdio", "--root", "C:\\path\\to\\project"]
    }
  }
}
```

## How to decide what it may do

| Let it | Start the server with |
|---|---|
| Read pages, flows and tests | Nothing extra |
| Look at the running application too | `--allow-inspect --allow-managed --trust-project` |
| Run your flows as well | The above and `--allow-run-flow` |

`--trust-project` allows it to run your project's Python code, so use it only for projects you trust.

## How to tell the agent about WinTestKit

A project made by [setup](setup.md) or `wtk init` already has instructions for agents, in
`.claude/skills/wintestkit-tests`. If your agent reads `AGENTS.md`, add a note there that points to them:

```powershell
wtk init --agents-md
```

The rest of that file stays as it is. The command also adds starter files that your project doesn't have, and leaves the
ones it has alone.

## What an agent can ask

| Question | Command |
|---|---|
| Is there a flow for this? | `wtk flow list --json` |
| Do we already have this control? | `wtk find --automation-id SaveButton --json` |
| What is on the screen? | `wtk inspect --nodes --json` |
| What would I break? | `wtk usages pages/orders.py::OrdersPage.save --json` |

## Good to know

- WinTestKit never writes your tests. The agent does, and you review the change.
- The prompt contains paths of your PC. Keep that configuration out of Git.
- The server is part of the `wintestkit` package, so both always have the same version. After an upgrade, restart the
  server; until then its tools answer that it needs a restart.
- A flow uses the application for real. Allow it only where changes do no harm.

More: [working with coding agents](../guide/coding-agents.md).
