"""`phantom app serve`: runs the engine in the foreground. The other subcommands live in the `phantom` script."""

import argparse
import sys


def main() -> None:
    parser = argparse.ArgumentParser(prog="phantom app", description="The Phantom desktop app's engine.")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Run the engine in the foreground.")
    serve.add_argument("--demo", action="store_true", help="Fake projects, numbers and jobs in a temp folder; touches nothing real.")
    serve.add_argument("--port", type=int, help="Port on 127.0.0.1 (default: 8765, or PHANTOM_APP_PORT).")
    args = parser.parse_args()

    from app.server import serve as run
    sys.exit(run(demo=args.demo, port=args.port))


if __name__ == "__main__":
    main()
