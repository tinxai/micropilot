"""MCP (FastMCP) server exposing the SAME tool registry the agents use.

Only tools whose implementation exists are exposed (future spectroscopy/AFM tools are listed as unavailable by
/api/tools but are deliberately NOT registered here). Instrument tools create proposals that pass the full
safety gateway; if approval is required the call returns status WAITING_FOR_APPROVAL.

Run:  python -m app.mcp_server            (stdio)
      python -m app.mcp_server --http     (streamable HTTP on :8765)
"""
from __future__ import annotations

import inspect
import os
import sys
import typing

from fastmcp import FastMCP

from .platform import Platform
from .schemas import ExecutionMode
from .tools import registry as tools


def _wrap(plat: Platform, t: tools.Tool):
    sig = inspect.signature(t.fn)
    hints = typing.get_type_hints(t.fn)
    params = [p.replace(annotation=hints.get(p.name, p.annotation)) for n, p in sig.parameters.items() if n != "exp"]

    async def w(**kw):
        return await tools.call(plat.experiment, t.name, **kw)

    w.__name__ = t.name
    w.__doc__ = t.description
    w.__signature__ = inspect.Signature(params, return_annotation=dict)
    w.__annotations__ = {p.name: p.annotation for p in params} | {"return": dict}
    return w


def build_mcp(plat: Platform) -> FastMCP:
    mcp = FastMCP("MicroPilot")
    for t in tools.REGISTRY.values():
        if t.available and t.fn is not None:
            mcp.tool(name=t.name, description=t.description)(_wrap(plat, t))
    return mcp


def main():
    mode = ExecutionMode(os.getenv("MICROPILOT_MODE", ExecutionMode.SUPERVISED.value))
    plat = Platform(mode=mode)
    mcp = build_mcp(plat)
    if "--http" in sys.argv:
        mcp.run(transport="http", host="127.0.0.1", port=8765)
    else:
        mcp.run()


if __name__ == "__main__":
    main()
