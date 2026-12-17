"""``python -m prers_service`` entry point (6.9.1).

Delegates to :func:`prers_service.main.main` so the CLI works both as a
module invocation (systemd units, docs) and via direct import.
"""

from prers_service.main import main

if __name__ == "__main__":
    raise SystemExit(main())
