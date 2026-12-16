"""The MCP server behind ``wtk mcp --stdio``: the tools of WinTestKit for a long-running agent.

The package is imported only by ``wtk mcp`` (never by ``import wintestkit``), and only the modules
named in :mod:`wintestkit.mcp_server.server` import the optional ``mcp`` SDK. Everything else is
plain Python so it can be tested, and reasoned about, without the SDK:

``permissions``
    What the server was started to allow (``--allow-inspect`` and friends) and which flag a tool
    needs. Enforced when tools are listed and again on every call; no tool argument grants any.
``sanitize``
    One pass over every result: absolute paths outside the project, secret-looking values and
    exception output.
``session``
    The bounded table of control references one connection hands out, with a generation counter
    so a reference never silently points at a different control after navigation, a source change
    or an application restart.
``runner``, ``desktop``
    Where work runs: static read-only tools in parallel, everything that touches the desktop or
    imports project code on one worker thread, each call with a deadline and a cancel flag.
``registry``, ``tools/``
    The tool definitions: one small module each, a schema, a permission requirement and a handler.
"""
