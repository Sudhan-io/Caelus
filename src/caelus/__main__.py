"""Entry point for python -m caelus.

By default, launches the Phase 3 graphical desktop companion.
If --cli or CLI-specific arguments are provided, launches the terminal REPL.
"""

import sys


def main():
    cli_flags = {"--cli", "-c", "--prompt", "-p", "--offline", "--cloud", "--voice", "--help", "-h", "--repl"}
    args_set = set(sys.argv[1:])

    if args_set.intersection(cli_flags) or "--cli" in sys.argv:
        if "--cli" in sys.argv:
            sys.argv.remove("--cli")
        from caelus.cli import main as cli_main
        cli_main()
    else:
        from caelus.desktop.main import main as desktop_main
        sys.exit(desktop_main())


if __name__ == "__main__":
    main()
