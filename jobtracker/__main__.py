"""CLI over the action registry.

  python -m jobtracker serve [--port 8000] [--host 127.0.0.1]
  python -m jobtracker monitor [--port 8100] [--host 127.0.0.1]   # chat telemetry dashboard (owner only)
  python -m jobtracker eval <command>               # the fixing process: flagged turns → eval cases (eval --help)
  python -m jobtracker distill <command>            # distilling drafting into a local model (distill/README.md)
  python -m jobtracker mcp                    # MCP server over stdio (for Cursor, Claude…)
  python -m jobtracker mcp-config                   # print the MCP configuration for this machine
  python -m jobtracker actions                      # list actions + schemas
  python -m jobtracker <action> '<json payload>'    # run one action
  python -m jobtracker <action> @payload.json
  echo '{...}' | python -m jobtracker <action> -

Output is always JSON on stdout, so agents can parse it.
"""
from __future__ import annotations

import json
import sys

from . import (
    actions,  # noqa: F401  (registers the actions)
    registry,
)


def main(argv: list[str]) -> int:
    if not argv or argv[0] in {"-h", "--help", "help"}:
        print(__doc__)
        print("Actions:\n" + "\n".join(f"  {a.name:28} {a.description.splitlines()[0]}" for a in registry.ACTIONS.values()))
        return 0
    if argv[0] == "serve":
        import uvicorn

        from . import config
        port = int(argv[argv.index("--port") + 1]) if "--port" in argv else config.PORT
        host = argv[argv.index("--host") + 1] if "--host" in argv else config.HOST
        uvicorn.run("jobtracker.api:app", host=host, port=port, proxy_headers=True, forwarded_allow_ips="*",
                    access_log=False)  # requests are logged by jobtracker.logs
        return 0
    if argv[0] == "monitor":
        import uvicorn

        from . import config
        port = int(argv[argv.index("--port") + 1]) if "--port" in argv else config.MONITOR_PORT
        host = argv[argv.index("--host") + 1] if "--host" in argv else config.HOST
        uvicorn.run("monitor.app:app", host=host, port=port, proxy_headers=True, forwarded_allow_ips="*")
        return 0
    if argv[:2] == ["eval", "matching"]:
        from .evals.matching import main as run_matching
        return run_matching(argv[2:])
    if argv[:2] == ["eval", "suite"]:
        from .evals.suite import main as run_suite
        return run_suite(argv[2:])
    if argv[:2] == ["eval", "cards"]:
        from .evals.cards import main as run_cards
        return run_cards(argv[2:])
    if argv[:2] == ["eval", "drafting"]:
        from .evals.drafting import main as run_drafting
        return run_drafting(argv[2:])
    if argv[0] == "distill":
        from .distill.cli import main as run_distill
        return run_distill(argv[1:])
    if argv[0] == "eval":
        from .evals.runner import main as run_eval
        return run_eval(argv[1:])
    if argv[0] == "mcp":
        from .mcp_server import main as serve_mcp
        serve_mcp()
        return 0
    if argv[0] == "mcp-config":
        print(mcp_config())
        return 0
    if argv[0] == "actions":
        print(json.dumps(registry.manifest(), indent=2))
        return 0

    name, raw = argv[0], (argv[1] if len(argv) > 1 else "{}")
    if raw == "-":
        raw = sys.stdin.read()
    elif raw.startswith("@"):
        with open(raw[1:], encoding="utf-8") as f:
            raw = f.read()
    try:
        result = registry.run(name, json.loads(raw))
    except Exception as e:  # report every failure as JSON for agents
        print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"}, indent=2))
        return 1
    print(json.dumps({"ok": True, "result": result}, indent=2, ensure_ascii=False))
    return 0


def mcp_config() -> str:
    """Ready-to-paste MCP client configuration, with this machine's absolute paths."""
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    python, script = sys.executable, str(root / "mcp_server.py")
    entry = {"mcpServers": {"job-search-tracker": {"command": python, "args": [script]}}}
    return (
        "Cursor: Settings > MCP > Add new MCP server, or paste into ~/.cursor/mcp.json\n"
        "Claude Desktop: paste into claude_desktop_config.json (Settings > Developer > Edit Config)\n\n"
        + json.dumps(entry, indent=2)
        + "\n\nClaude Code (all projects):\n"
        + f'  claude mcp add --scope user job-search-tracker -- "{python}" "{script}"\n'
        + "\nCodex (ChatGPT app or CLI, uses your ChatGPT plan):\n"
        + f'  codex mcp add job-search-tracker -- "{python}" "{script}"\n'
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
