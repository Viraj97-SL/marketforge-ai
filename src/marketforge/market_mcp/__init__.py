"""The market figures as tools for Claude and other MCP clients (SPEC-008)."""

from marketforge.market_mcp.server import McpEndpoint, build_server
from marketforge.market_mcp.tools import MarketData, MarketTools

__all__ = ["MarketData", "MarketTools", "McpEndpoint", "build_server"]
