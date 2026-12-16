# SPDX-License-Identifier: AGPL-3.0-or-later
"""Serve BFD Browser on the LAN with Waitress (Windows-friendly WSGI server).

Environment (normally loaded from .env.lan by scripts/start-lan.ps1):
  DJANGO_SETTINGS_MODULE  default SBtools.settings.docker
  BSB_LAN_HOST            default 0.0.0.0
  BSB_LAN_PORT            default 8001
  BSB_LAN_THREADS         default 8
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def main() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))

    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'SBtools.settings.docker')

    from waitress import serve

    from SBtools.wsgi import application

    host = os.environ.get('BSB_LAN_HOST', '0.0.0.0')
    try:
        port = int(os.environ.get('BSB_LAN_PORT', '8001'))
    except ValueError as exc:
        raise SystemExit('BSB_LAN_PORT must be an integer') from exc
    try:
        threads = max(1, int(os.environ.get('BSB_LAN_THREADS', '8')))
    except ValueError as exc:
        raise SystemExit('BSB_LAN_THREADS must be an integer') from exc

    print(
        f'BFD Browser LAN server: http://{host}:{port}/ (Waitress, threads={threads})',
        flush=True,
    )
    serve(application, host=host, port=port, threads=threads, ident='BFDBrowser')


if __name__ == '__main__':
    main()
