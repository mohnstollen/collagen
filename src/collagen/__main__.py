"""Entry point: ``collagen`` starts the GUI, ``collagen render`` the command line."""

from __future__ import annotations

import sys


def main() -> int:
    argv = sys.argv[1:]
    if argv and argv[0] == "render":
        from .cli import main as cli_main

        return cli_main(argv[1:])
    from .gui.app import run

    return run(argv)


if __name__ == "__main__":
    sys.exit(main())
