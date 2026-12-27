"""The sim lane — separate log, own id space, the physical log untouched.

``engine.py``  discrete-event engine; writes ``sim-run/events.jsonl``
with ``source: "sim"`` and SIM- event ids (S1).
``whatif.py``  forward simulation from scenarios: seed a scenario,
simulate a full shift, same backend different source (S2).
"""