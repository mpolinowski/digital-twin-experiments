"""The session layer (m8 T3): login -> per-user token; revoke; the lockout guard.

Mike's framing for T3: *leaving the PoC state, every decision is logged
against a username — accountability at the edge.* The roster (users.json,
folded over the audit sidecar) binds every user to ONE gateway subject;
this registry is the session/authn layer on top of it:

- ``mint``    — login succeeded at the edge (the username resolved
                against the roster AND the password verified against
                the credential sidecar — the edge's job, before mint);
                hand the caller a per-user token carrying the binding
                (username, subject, level) AND a lifespan
                (``SESSION_TTL_SECONDS`` — a session must not outlive
                the shift it was minted for).
- ``resolve`` — bearer token -> the binding, or a NAMED state: a revoked
                token answers ``"revoked"``, a token past its lifespan
                answers ``"expired"`` (never silent "unknown" — the
                denial log says why, same discipline as m6's denials).
- ``revoke``  — logout. The token is tombstoned; every later use is the
                named 401.
- ``revoke_for_user`` — the roster moves, the sessions die with it:
                remove/rename tombstones every live token under the
                affected username (the closed seam, below).
- ``lockout`` — the configure-rung-protection rule (Mike-approved scope
                addition, extended 2027-01-02 when signup made the first
                user a full-rung super admin): removing the LAST
                configure-rung-or-above user (engineer, or full) is
                refused by name. The stack must never lose its only
                configure-rung person — the ladder's inclusion chain
                (roles.ts) says a higher rung carries the lower, so a
                rule that guards the last engineer but lets the last
                full user delete themselves strands the stack just as
                well.

In-memory BY DECISION, and the limit is named: sessions die with the
gateway (every restart re-logs-in). Production session persistence is a
named seam, not built here. The tombstone set IS bounded: a revoked
token that has been dead longer than a full session lifespan stops
answering "revoked" and answers "unknown" like any never-minted string
— the replay-honesty window matches the token's own lifespan (the sweep
rides every mint). An expired ACTIVE token keeps answering "expired"
until the process dies — its name is worth the bytes.

A SECOND seam lived here once, and it is CLOSED (post-review hardening,
recorded in MISSION.md): a user write (remove/rename) used to leave the
removed user's live sessions resolving — the roster moved, the registry
did not know. The registry now keeps a username->token index, and the
write lane calls ``revoke_for_user`` the moment the record lands, under
the same ``_WRITE_LOCK`` as the write itself — there is no window in
which the roster has moved and the old sessions still answer. A removed
person's token answers "revoked"; a renamed person's old token answers
"revoked" too — the new name starts from a fresh login.

The roster lives OUTSIDE this module: ``roster_provider`` is a callable
the stack wires (the store's users table in the m8 shape). The registry
never opens a database — the gateway's AST gate stays clean because
nothing here is imported by gateway.py; the object is INJECTED, duck-
typed, exactly like the live store.

A THIRD seam lived here too, and it is CLOSED as well (post-review
hardening, MISSION.md Open decisions #10, Mike's ruling 2027-01-01):
login used to validate the USERNAME against the roster alone — there
was no password anywhere in this repo's data tier, and anyone who knew
a roster name could hold that name's session. The credential seam is
now built: every user carries a password, hashed (stdlib scrypt, fresh
salt per password) into a SIDECAR beside the live store —
``credentials.json``, written by the user-write lane (add stores,
rename moves, remove drops) under the same ``_WRITE_LOCK`` as the
roster record it follows. The edge verifies the password at login
(constant-time; wrong password and missing record answer the same
named 401 family — no username-existence oracle). The hashes live
NOWHERE else: not in the roster, not in the audit lane (append-only
forever — a hash there could never be removed, not even when the user
leaves), not in the SQL mirror, not in any response. What remains
NAMED, not built: password CHANGE, login rate-limiting, and TLS
transport — follow-up seams, each a scope change of its own.
"""
from __future__ import annotations

import hmac
import secrets
import threading
import time
from datetime import datetime, timezone

# The ladder's configure rung (roles.ts: engineer -> Configure). The
# lockout rule protects this rung by NAME — the roster vocabulary is
# data ("level is recorded as given"), but the protection is the edge's
# own rule, and "engineer" is the name the whole repo uses for it.
ENGINEER_LEVEL = "engineer"

# The protected levels: the configure rung AND ABOVE. "full" joined when
# signup (Mike's 2027-01-02 ruling) made the first user a full-rung
# super admin — the inclusion chain (roles.ts: a higher rung carries the
# rungs below it) says the rule's intent ("the stack keeps at least one
# configure-rung person") covers full exactly as it covers engineer.
PROTECTED_LEVELS = frozenset((ENGINEER_LEVEL, "full"))

# Token prefix: a reader of the audit log or an access log can tell a
# session token from a static config token at a glance. Never carries
# identity — the binding lives in the registry, not the token.
TOKEN_PREFIX = "m9s_"

# A session does not outlive its shift. The lifespan is named HERE —
# the registry owns it, and the gateway never quotes a number it does
# not know. Past it, a token answers "expired" BY NAME (resolve), and
# a revoked tombstone older than a full lifespan stops answering
# "revoked" (the sweep rides every mint — the tombstone set stays
# bounded without a background thread).
SESSION_TTL_SECONDS = 12 * 3600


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

    def __init__(self, roster_provider,
                 ttl_seconds: float = SESSION_TTL_SECONDS):
        """``roster_provider()`` -> list of {username, level, subject}.

        Called fresh at every login and every lockout check — the roster
        moves as user writes land, and a stale answer here is a guard
        that guards nothing. The provider's own failures (a store that
        cannot be read) surface as ``SessionError`` from ``roster`` and
        the guard; callers name them.

        ``ttl_seconds`` is a token's lifespan (``SESSION_TTL_SECONDS``
        by default — a session must not outlive its shift). Expiry is
        stamped at mint on the MONOTONIC clock: a wall-clock jump can
        never resurrect or kill a session early.
        """
        self._roster_provider = roster_provider
        self._ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        # token -> (binding, monotonic expiry deadline). The binding
        # stays a plain {username, subject, level} dict — the deadline
        # is the registry's private fact and never rides a payload.
        self._active: dict[str, tuple[dict, float]] = {}
        self._revoked: dict[str, str] = {}     # token -> revoked-at iso
        # username -> the live tokens minted under it. The roster's
        # answer to "the write lane moved, kill the sessions" (the
        # closed seam): revoke_for_user walks THIS, never a scan.
        self._by_user: dict[str, set[str]] = {}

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
        lookups at resolve), record the binding behind it, and stamp
        the lifespan (monotonic — see ``__init__``). The sweep of old
        tombstones rides every mint: the tombstone set stays bounded
        without a background thread.
        """
        token = TOKEN_PREFIX + secrets.token_urlsafe(24)
        binding = {"username": username, "subject": subject, "level": level}
        with self._lock:
            self._sweep_tombstones()
            self._active[token] = (binding,
                                   time.monotonic() + self._ttl_seconds)
            self._by_user.setdefault(username, set()).add(token)
        return token

    def resolve(self, token: str) -> tuple[str, dict | None, str | None]:
        """(state, binding, revoked-at). state: "active" | "revoked" |
        "expired" | "unknown".

        Revoked is checked FIRST and named: a revoked token is not
        "unknown" — the denial log says what happened to it. Expired is
        named at the active match: the token was live once and its
        lifespan ran out — never silent "unknown" either (the binding
        is withheld: an expired session is not a principal to name).
        Comparison is constant-time over the active set (same
        discipline as the gateway's static-token scan: a dict lookup
        leaks a prefix oracle).
        """
        supplied = token.encode("utf-8")
        now = time.monotonic()
        with self._lock:
            for revoked_token, at in self._revoked.items():
                if hmac.compare_digest(supplied,
                                       revoked_token.encode("utf-8")):
                    return "revoked", None, at
            for active_token, (binding, deadline) in self._active.items():
                if hmac.compare_digest(supplied,
                                       active_token.encode("utf-8")):
                    if now >= deadline:
                        return "expired", None, None
                    return "active", dict(binding), None
        return "unknown", None, None

    def revoke(self, token: str) -> bool:
        """Tombstone one active token. True = it was active; False = it
        was already gone (revoked, or never minted). Idempotent by
        answer, not by error — logout of a dead token says so, loudly
        (the gateway names it), rather than pretending a revoke worked.
        """
        with self._lock:
            entry = self._active.pop(token, None)
            if entry is None:
                return False
            binding, _ = entry
            self._revoked[token] = (
                datetime.now(timezone.utc).isoformat())
            self._unindex(binding["username"], token)
            return True

    def revoke_for_user(self, username: str) -> int:
        """Tombstone EVERY live token under a username. The roster
        moved (a remove or rename landed) and the sessions die with it
        — the write lane calls this the moment the record lands, under
        the same _WRITE_LOCK as the write itself, so there is no window
        in which the roster has moved and the old sessions still
        answer.

        Returns the number of tokens tombstoned (0 = none live:
        already logged out, or the rename target whose tokens died
        earlier). Idempotent by answer, like ``revoke``.
        """
        with self._lock:
            tokens = self._by_user.pop(username, set())
            if not tokens:
                return 0
            at = datetime.now(timezone.utc).isoformat()
            count = 0
            for token in tokens:
                if self._active.pop(token, None) is not None:
                    self._revoked[token] = at
                    count += 1
            return count

    def _unindex(self, username: str, token: str) -> None:
        """Drop one token from the username index (the caller holds
        the lock; the empty set goes too — the index holds no dead
        usernames)."""
        tokens = self._by_user.get(username)
        if tokens is not None:
            tokens.discard(token)
            if not tokens:
                del self._by_user[username]

    def _sweep_tombstones(self) -> None:
        """Drop tombstones older than a full lifespan (the caller holds
        the lock). A revoked token that has been dead longer than a
        session could ever live stops answering "revoked" and answers
        "unknown" like any never-minted string — the replay-honesty
        window matches the token's own lifespan, and the tombstone set
        stays bounded without a background thread. A stamp that does
        not parse is KEPT (conservative — our own writes always parse;
        a stranger's does not get to erase evidence)."""
        now = datetime.now(timezone.utc)
        stale = []
        for token, at in self._revoked.items():
            try:
                revoked_at = datetime.fromisoformat(at)
            except ValueError:
                continue
            if revoked_at.tzinfo is None:
                revoked_at = revoked_at.replace(tzinfo=timezone.utc)
            if (now - revoked_at).total_seconds() > self._ttl_seconds:
                stale.append(token)
        for token in stale:
            del self._revoked[token]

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
          configure-rung-or-above user on the roster.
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
        if self._level_of(target) not in PROTECTED_LEVELS:
            return "allow", None
        others = [u for u in roster
                  if isinstance(u, dict)
                  and u.get("username") != username
                  and self._level_of(u) in PROTECTED_LEVELS]
        if others:
            return "allow", None  # another configure-rung person remains
        return "refused", (
            f"refused: {username!r} is the last configure-rung-or-above "
            "user on the roster — the stack must keep at least one "
            "configure-rung person (the lockout rule). Add another "
            "configure-rung user first, then remove; the edge records "
            "no stranded roster")

    @staticmethod
    def _level_of(user: dict) -> str | None:
        """The user's level, stripped AND CASEFOLDED — the roster stores
        levels as given, and neither a padded " engineer" nor an
        "Engineer" may dodge the guard. The comparison target
        (``ENGINEER_LEVEL``) is lowercase, so casefolding here is the
        whole fix: one vocabulary, one spelling of the comparison."""
        level = user.get("level")
        return level.strip().casefold() if isinstance(level, str) else None
