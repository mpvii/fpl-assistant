"""FPL Assistant: Fantasy Premier League analysis over live data.

The package is organised as a small, dependency-light core:

* :mod:`fpl_assistant.config`     - where your entry id and cache live
* :mod:`fpl_assistant.http`       - polite, cached HTTP fetching
* :mod:`fpl_assistant.fpl`        - the official FPL API (the backbone)
* :mod:`fpl_assistant.footballdata` - a reliable second source (xG, shots, form)
* :mod:`fpl_assistant.understat`  - an optional xG/xA/xGI source (best-effort)
* :mod:`fpl_assistant.scout`      - scout reports / press-conference text
* :mod:`fpl_assistant.analyze`    - squad, lineup and transfer logic
* :mod:`fpl_assistant.mcp_server` - the MCP surface an agent calls
* :mod:`fpl_assistant.cli`        - the same tools for a human at a shell
"""

__version__ = "0.1.0"
