# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: Elastic-2.0

"""yuleOSH MCP (Model Context Protocol) server package.

See :mod:`yuleosh.mcp.server` for the stdio JSON-RPC implementation.
"""

from yuleosh.mcp.server import serve, serve_forever  # noqa: F401

__all__ = ["serve", "serve_forever"]
