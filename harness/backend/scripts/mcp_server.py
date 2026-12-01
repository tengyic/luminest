#!/usr/bin/env python
"""Run the restricted Luminest MCP server over stdio.

This bridge never opens the harness database. It proxies a small allowlist to the
public HTTP API, and reads local materials only from an explicit root for an
admin/teacher token. If the backend is down, ordinary learning is unaffected: this
process simply reports a named API error to the calling agent.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.mcp_server import DEFAULT_BASE, MCPServer  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--base', default=os.getenv('LUMINEST_MCP_BASE', DEFAULT_BASE))
    parser.add_argument('--token', default=os.getenv('LUMINEST_MCP_TOKEN', ''))
    parser.add_argument('--material-root', default=os.getenv('LUMINEST_MCP_MATERIAL_ROOT', ''))
    args = parser.parse_args()
    return MCPServer(args.base, token=args.token, material_root=args.material_root).serve()


if __name__ == '__main__':
    sys.exit(main())
