"""Entry point for python -m caelus.

By default, launches the Tauri desktop shell via caelus.app.
If CLI arguments or the daemon subcommand are provided, dispatches to caelus.cli.
"""

import sys


def main():
    cli_flags = {
        "--cli", "-c", "--prompt", "-p", "--offline", "--cloud",
        "--allow-cloud-fallback", "--model", "--fallback", "--voice",
        "--help", "-h", "--repl", "--version", "-V", "--standalone", "-s",
    }
    subcommands = {
        "daemon", "chat", "ask", "repl", "cli", "backup",
        "voice", "proactive", "mcp", "kg", "skills", "memory", "browser", "diagnostics",
    }
    args_set = set(sys.argv[1:])

    if (
        args_set.intersection(cli_flags)
        or "--cli" in sys.argv
        or (len(sys.argv) > 1 and sys.argv[1] in subcommands)
    ):
        if "--cli" in sys.argv:
            sys.argv.remove("--cli")
        from caelus.cli import main as cli_main
        cli_main()
    else:
        from caelus.app import main as app_main
        sys.exit(app_main())


if __name__ == "__main__":
    main()
