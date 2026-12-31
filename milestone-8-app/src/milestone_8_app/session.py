"""The session layer (m8 T3): login -> per-user token; revoke; the lockout guard.

Mike's framing for T3: *leaving the PoC state, every decision is logged
against a username — accountability at the edge.* The roster (users.json,
folded over the audit sidecar) binds every user to ONE gateway subject;
this registry is the session/authn layer on top of it:

- ``mint``    — login succeeded at the edge (the username resolved
                against the roster); hand the caller a per-user token
                carrying the binding (username, subject, level).
- ``resolve`` — bearer token -> the binding, or a NAMED state: a revoked
                token answers ``"revoked"`` (never silent "unknown" — the
                denial log says why, same discipline as m6's denials).
- ``revoke``  — logout. The token is tombstoned; every later use is the
                named 401.
- ``lockout`` — the Engineer-protection rule (Mike-approved scope
                addition): removing the LAST engineer-level user is
                refused by name. The stack must never lose its only
                configure-rung person.

In-memory BY DECISION, and the limit is named: sessions die with the
gateway (every restart re-logs-in; a revoked token stays dead for the
process's life). Production session persistence is a named seam, not
built here — the revocation tombstone grows unbounded at PoC scale.

A SECOND named seam, same discipline: a user write (remove/rename) does
NOT invalidate the removed user's live sessions — the roster moves, the
registry does not know. Their token keeps resolving until logout or
process death. The fix is a username->token index minted alongside each
binding (and a revoke-all on the write lane); it is a scope addition to
name before production, not this gate's build step — T3's approved
guard is the lockout rule, not session invalidation.

The roster lives OUTSIDE this module: ``roster_provider`` is a callable
the stack wires (the store's users table in the m8 shape). The registry
never opens a database — the gateway's AST gate stays clean because
nothing here is imported by gateway.py; the object is INJECTED, duck-
typed, exactly like the live store.

THE CREDENTIAL SEAM (named, not hidden): login validates the USERNAME
against the roster — there is no password anywhere in this repo's data
tier (users.json carries username/level/subject, and the users lane's
wire contract is pinned). The roster IS the login gate at PoC scale:
anyone who knows a roster name can hold that name's session. That is
honest for a dev stack behind loopback; it is NOT authentication, and
credentials (a password/credential column on the users lane) are a
scope change to name before production — not this gate's build step.
"""
from __future__ import annotations

import hmac
import secrets
import threading
from datetime import datetime, timezone

# The ladder's configure rung (roles.ts: engineer -> Configure). The
# lockout rule protects this level by NAME — the roster vocabulary is
# data ("level is recorded as given"), but the protection is the edge's
# own rule, and "engineer" is the name the whole repo uses for it.
ENGINEER_LEVEL = "engineer"

# Token prefix: a reader of the audit log or an access log can tell a
# session token from a static config token at a glance. Never carries
# identity — the binding lives in the registry, not the token.
TOKEN_PREFIX = "m8s_"


class SessionError(RuntimeError):
    """The registry could not do its job — the caller answers by name.

    Never a silent fallback: a roster the provider cannot serve is a
    503 at login ("the edge refuses to authenticate blind"), and a
    remove the lockout rule cannot verify is a 503 too — same discipline
    as the write lanes refusing an unverifiable base version.
    """


class SessionRegistry:
    """Per-user tokens + the lockout rule. Thread-safe (the gateway is a
    ThreadingHTTPServer; one lock guards every mutation and every read
    snapshots under the same lock)."""

    def __init__(self, roster_provider):
        """``roster_provider()`` -> list of {username, level, subject}.

        Called fresh at every login and every lockout check — the roster
        moves as user writes land, and a stale answer here is a guard
        that guards nothing. The provider's own failures (a store that
        cannot be read) surface as ``SessionError`` from ``roster`` and
        the guard; callers name them.
        """
        self._roster_provider = roster_provider
        self._lock = threading.Lock()
        self._active: dict[str, dict] = {}     # token -> binding
        self._revoked: dict[str, str] = {}     # token -> revoked-at iso

    # --- the roster ---------------------------------------------------------

    def roster(self) -> tuple[list[dict] | None, str | None]:
        """(roster snapshot, error detail). None roster = the provider
        failed — the caller refuses to decide on a blind roster."""
        try:
            roster = self._roster_provider()
        except Exception as exc:  # the provider's failure is the registry's
            return None, (f"the roster could not be read: {exc} — the "
                          "edge refuses to authenticate against a blind "
                          "roster")
        if not isinstance(roster, list):
            return None, ("the roster provider returned a non-list — "
                          f"got {type(roster).__name__}")
        return roster, None

    # --- the token lifecycle --------------------------------------------------

    def mint(self, username: str, subject: str, level: str | None) -> str:
        """A fresh per-user token for a login the EDGE already validated.

        The registry does not re-validate here: the username's place on
        the roster was decided at the edge (decide() against the roster
        data), and minting is the registry's one job — hand out a token
        no one else can guess (``secrets.token_urlsafe``, constant-time
        lookups at resolve) and record the binding behind it.
        """
        token = TOKEN_PREFIX + secrets.token_urlsafe(24)
        binding = {"username": username, "subject": subject, "level": level}
        with self._lock:
            self._active[token] = binding
        return token

    def resolve(self, token: str) -> tuple[str, dict | None, str | None]:
        """(state, binding, revoked-at). state: "active" | "revoked" |
        "unknown".

        Revoked is checked FIRST and named: a revoked token is not
        "unknown" — the denial log says what happened to it. Comparison
        is constant-time over the active set (same discipline as the
        gateway's static-token scan: a dict lookup leaks a prefix
        oracle).
        """
        supplied = token.encode("utf-8")
        with self._lock:
            for revoked_token, at in self._revoked.items():
                if hmac.compare_digest(supplied,
                                       revoked_token.encode("utf-8")):
                    return "revoked", None, at
            for active_token, binding in self._active.items():
                if hmac.compare_digest(supplied,
                                       active_token.encode("utf-8")):
                    return "active", dict(binding), None
        return "unknown", None, None

    def revoke(self, token: str) -> bool:
        """Tombstone one active token. True = it was active; False = it
        was already gone (revoked, or never minted). Idempotent by
        answer, not by error — logout of a dead token says so, loudly
        (the gateway names it), rather than pretending a revoke worked.
        """
        with self._lock:
            binding = self._active.pop(token, None)
            if binding is None:
                return False
            self._revoked[token] = (
                datetime.now(timezone.utc).isoformat())
            return True

    # --- the lockout rule (Mike-approved scope addition) ---------------------

    def lockout(self, roster: list | None,
                fields: dict) -> tuple[str, str | None]:
        """The Engineer-protection verdict for a user write.

        The ROSTER is passed IN — the caller fetched it (the gateway's
        brain stays file-free; a roster read per user write is one
        indexed query). ``None`` (the provider failed) is UNVERIFIABLE,
        never allowed blind — the same discipline as a write lane that
        refuses to verify a base version it cannot read.

        Returns ``(verdict, detail)``:
        - ``("allow", None)``      — the write cannot strand the stack.
        - ``("refused", detail)``  — named refusal: this is the LAST
          engineer-level user on the roster.
        - ``("unverifiable", detail)`` — no roster to check against;
          the remove is refused like any unverifiable write (503),
          never allowed blind.

        The rule is deliberately narrow — only ``remove`` can strand the
        stack (``add`` grows it; ``rename`` carries the level through),
        so only ``remove`` is consulted. A remove whose target is NOT on
        the roster cannot strand anything: the fold will name it
        unapplied, and the edge records the attempt (O4 discipline —
        the edge records what a human decided; the fold resolves).
        """
        action = fields.get("action")
        if action != "remove":
            return "allow", None
        if roster is None:
            return "unverifiable", ("the roster could not be read — the "
                                    "edge refuses a roster consequence "
                                    "it cannot verify")
        username = fields.get("username")
        target = next((u for u in roster
                       if isinstance(u, dict)
                       and u.get("username") == username), None)
        if target is None:
            return "allow", None  # not on the roster — the fold names it
        if self._level_of(target) != ENGINEER_LEVEL:
            return "allow", None
        others = [u for u in roster
                  if isinstance(u, dict)
                  and u.get("username") != username
                  and self._level_of(u) == ENGINEER_LEVEL]
        if others:
            return "allow", None  # another engineer remains — safe
        return "refused", (
            f"refused: {username!r} is the last engineer-level user on "
            "the roster — the stack must keep at least one "
            "configure-rung person (the lockout rule). Add another "
            "engineer first, then remove; the edge records no stranded "
            "roster")

    @staticmethod
    def _level_of(user: dict) -> str | None:
        """The user's level, stripped — the roster stores levels as
        given, and a padded " engineer" must not dodge the guard."""
        level = user.get("level")
        return level.strip() if isinstance(level, str) else None
