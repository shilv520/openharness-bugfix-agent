"""
OpenHarness BugFix MCP Server

Multi-Agent Bug Fix system exposed as MCP tools (Model Context Protocol).
Provides 13 tools for code analysis, patch generation, validation,
Defects4J querying, and Skill lifecycle management.

Usage:
    python -m mcp_server.mcp_server --stdio     # MCP stdio mode
    openharness-bugfix-mcp --stdio              # after pip install
"""

from .mcp_server import BugFixMcpServer, main

__all__ = ["BugFixMcpServer", "main"]
