"""The twin's surface (3.4): HTTP + stdio MCP, one read-only contract.

Both servers share one read surface (server.py's readers) and one policy
file (policies.json): the twin answers questions about the plant; it
never changes anything. Derived state is a pure fold of the canonical
log — same log in, same answer out, no drift.
"""