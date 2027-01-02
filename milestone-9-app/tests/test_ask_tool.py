"""The ask tool's queue promise (REVIEW addendum 2, finding 2).

The module says a wait past ASK_TIMEOUT_S is "named, never indefinite"
— and the QUEUE wait has to keep that promise too. Before the fix, a
second concurrent ask waited on `_call_lock` with NO deadline, then got
its own 150s on top: worst case ~300s, the comment's promise broken by
the code that made it. These tests pin the bound itself — one timeout,
then a named 502 — without spawning a child (answer() reads nothing but
`_proc is not None` before it touches the lock).
"""

import time

from milestone_9_app.ask_tool import AskToolClient


def _client(timeout_s: float) -> AskToolClient:
    """A client that LOOKS started (answer() refuses on a None proc
    before it ever touches the lock) — no child, no handshake."""
    client = AskToolClient(twin_base_url="http://twin.internal:8799",
                           llm_url="http://relay.internal:18600",
                           llm_model="test-model",
                           timeout_s=timeout_s)
    client._proc = object()  # the only field answer() reads before locking
    return client


def test_a_queued_ask_waits_at_most_one_timeout_then_gets_a_named_502():
    # GIVEN a client whose queue is held by "another ask":
    client = _client(timeout_s=0.2)
    assert client._call_lock.acquire()

    # WHEN a second ask arrives while the first is in flight:
    started = time.monotonic()
    try:
        status, payload = client.answer("what is running?", None)
    finally:
        client._call_lock.release()
    waited = time.monotonic() - started

    # THEN the wait is BOUNDED — about one timeout, never additive:
    assert 0.1 <= waited < 1.5, (
        f"the queued ask waited {waited:.2f}s — the queue wait must be "
        f"one timeout_s, not an open-ended lock hold")

    # AND the refusal is NAMED — the handler moves on, no guessing:
    assert status == 502
    assert payload["error"] == "bad gateway"
    assert "another ask is in flight" in payload["detail"]


def test_the_queue_release_lets_the_next_ask_through_untouched():
    # The lock is released in a finally — a queued ask that times out
    # must not strand the lock for the ask after it.
    client = _client(timeout_s=0.2)
    assert client._call_lock.acquire()
    try:
        status, _ = client.answer("first refusal", None)
        assert status == 502
    finally:
        client._call_lock.release()

    # The lock is FREE again (a second acquire does not block):
    assert client._call_lock.acquire(blocking=False)
    client._call_lock.release()
