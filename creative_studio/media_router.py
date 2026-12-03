"""Zero-spend media generation router.

Rules enforced here, once, for every adapter:

* one generation claim per calendar day in Europe/Moscow, shared by all providers;
* failover happens only on an explicit pre-admission rejection (auth, model,
  quota, contract) and only before any generation could have started;
* a timeout, a 5xx, a 429 or a crash after the claim becomes ``submitting``
  is ambiguous: the task is never resubmitted and no other provider is tried;
* the claim and the provider task id are persisted before the network call, so a
  runner restart resumes polling instead of generating again;
* paid and trial-credit providers are never selected while the budget is $0.
"""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Moscow")


def date_today() -> str:
    return datetime.now(TZ).date().isoformat()

BUDGET = {
    "MAX_DAILY_VIDEO": 1,
    "MAX_DAILY_PHOTO": 1,
    "MAX_SPEND_USD": 0.0,
    "ALLOW_PAID_FALLBACK": False,
    "AUTO_PUBLISH": False,
}

CIRCUIT_FAILURE_LIMIT = 3
CIRCUIT_COOLDOWN = timedelta(minutes=30)

DONE = "generated"
PENDING = "pending"


class Rejected(RuntimeError):
    """Provider refused before generation started; trying the next one is safe."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


class Ambiguous(RuntimeError):
    """The generation request may have been accepted; never retry or fail over."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass
class Health:
    ok: bool
    code: str
    detail: str = ""
    quota: int | None = None
    cost_usd: float = 0.0


class Adapter(Protocol):
    id: str
    kind: str
    cost_tier: str

    def preflight(self, day: str) -> Health: ...
    def submit(self, brief: dict) -> dict: ...
    def poll(self, task: dict) -> dict: ...


def now() -> datetime:
    return datetime.now(TZ)


def _stamp() -> str:
    return now().isoformat(timespec="seconds")


class Router:
    def __init__(self, db, adapters, max_spend: float = 0.0, allow_paid: bool = False):
        self.db = db
        self.adapters = list(adapters)
        self.max_spend = float(max_spend)
        self.allow_paid = bool(allow_paid)

    # ---------------------------------------------------------------- state
    def key(self, day: str, kind: str) -> str:
        return f"media_claim:{day}:{kind}"

    def load(self, day: str, kind: str) -> dict | None:
        raw = self.db.get_meta(self.key(day, kind))
        if not raw:
            return None
        try:
            state = json.loads(raw)
        except ValueError:
            return None
        return state if isinstance(state, dict) else None

    def save(self, day: str, kind: str, state: dict, push: bool = True) -> None:
        state["updated"] = _stamp()
        self.db.set_meta(self.key(day, kind), json.dumps(state, ensure_ascii=False, sort_keys=True))
        if not push:
            return
        # The claim must reach main before a generation request leaves the
        # runner; a lost push would allow a duplicate tomorrow.
        for attempt in range(2):
            try:
                self.db.persist_cloud_state("main")
                return
            except Exception:
                if attempt:
                    raise
                subprocess.run(
                    ["git", "pull", "--rebase", "--autostash", "origin", "main"],
                    check=False,
                    capture_output=True,
                )

    # -------------------------------------------------------------- circuit
    def circuit(self, provider_id: str) -> dict:
        raw = self.db.get_meta("media_circuit:" + provider_id)
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            data = {}
        return data if isinstance(data, dict) else {}

    def circuit_open(self, provider_id: str) -> bool:
        data = self.circuit(provider_id)
        until = data.get("open_until")
        if not isinstance(until, str):
            return False
        try:
            return now() < datetime.fromisoformat(until)
        except ValueError:
            return False

    def circuit_failure(self, provider_id: str, code: str) -> None:
        data = self.circuit(provider_id)
        data["failures"] = int(data.get("failures", 0)) + 1
        data["last_code"] = code
        data["last_failure"] = _stamp()
        if data["failures"] >= CIRCUIT_FAILURE_LIMIT:
            data["open_until"] = (now() + CIRCUIT_COOLDOWN).isoformat(timespec="seconds")
        self.db.set_meta("media_circuit:" + provider_id, json.dumps(data, sort_keys=True))

    def circuit_success(self, provider_id: str) -> None:
        self.db.set_meta(
            "media_circuit:" + provider_id,
            json.dumps({"failures": 0, "last_success": _stamp()}, sort_keys=True),
        )

    # ------------------------------------------------------------- preflight
    def permitted(self, adapter: Adapter) -> Health:
        if adapter.cost_tier != "free" and not self.allow_paid:
            return Health(False, "PAID_PROVIDER_DISABLED")
        if self.circuit_open(adapter.id):
            return Health(False, "CIRCUIT_OPEN")
        try:
            health = adapter.preflight(now().date().isoformat())
        except Exception as exc:  # noqa: BLE001 - adapter must never break selection
            return Health(False, "PREFLIGHT_" + type(exc).__name__)
        if not isinstance(health, Health):
            return Health(False, "PREFLIGHT_INVALID")
        if health.ok and health.cost_usd > self.max_spend:
            return Health(False, "BUDGET_EXCEEDED", detail=str(health.cost_usd))
        return health

    def diagnostics(self, kind: str) -> list[dict]:
        rows = []
        for adapter in self.adapters:
            if adapter.kind != kind:
                continue
            health = self.permitted(adapter) if adapter.cost_tier == "free" else Health(
                False, "PAID_PROVIDER_DISABLED"
            )
            rows.append(
                {
                    "id": adapter.id,
                    "cost_tier": adapter.cost_tier,
                    "ok": bool(health.ok),
                    "code": health.code,
                    "detail": health.detail,
                    "quota": health.quota,
                    "circuit_open": self.circuit_open(adapter.id),
                }
            )
        return rows

    # ----------------------------------------------------------------- claim
    def start(self, day: str, kind: str, item: str, brief: dict) -> dict:
        """Reserve exactly one provider and submit once. Returns the durable state."""
        state = self.load(day, kind)
        if state is not None:
            return self._resume(state, item)

        attempted: set[str] = set()
        attempts: list[dict] = []
        state = {
            "day": day,
            "kind": kind,
            "item": item,
            "status": "choosing",
            "attempts": attempts,
            "created": _stamp(),
        }

        while True:
            candidate = self._select(kind, day, attempted, attempts)
            if candidate is None:
                state["status"] = "blocked"
                state["last_code"] = self._blocked_code(attempts)
                self.save(day, kind, state)
                raise LookupError(state["last_code"])

            adapter, health = candidate
            state.update(
                status="submitting",
                provider=adapter.id,
                provider_quota=health.quota,
            )
            # Persist before the network call: a crash from here on is ambiguous.
            self.save(day, kind, state)

            try:
                submission = adapter.submit(brief)
            except Rejected as exc:
                self.circuit_failure(adapter.id, exc.code)
                attempts.append({"provider": adapter.id, "code": exc.code, "at": _stamp()})
                attempted.add(adapter.id)
                state.update(status="rejected", last_code=exc.code)
                self.save(day, kind, state)
                # A documented pre-admission rejection is not a generation
                # attempt, so the next candidate may still be tried.
                continue
            except Ambiguous as exc:
                state.update(status="ambiguous", last_code=exc.code)
                self.save(day, kind, state)
                raise
            except Exception as exc:  # noqa: BLE001 - unknown outcome is ambiguous
                state.update(status="ambiguous", last_code="SUBMIT_" + type(exc).__name__)
                self.save(day, kind, state)
                raise Ambiguous("SUBMIT_" + type(exc).__name__) from None

            return self._accept(day, kind, state, adapter, submission)

    def _accept(self, day: str, kind: str, state: dict, adapter: Adapter, submission: dict) -> dict:
        self.circuit_success(adapter.id)
        state["task"] = submission.get("task") or {}
        state["generated"] = submission.get("state") == DONE
        state["result"] = submission.get("path") or submission.get("url")
        state["status"] = DONE if state["generated"] else "submitted"
        self.save(day, kind, state)
        return state

    def _resume(self, state: dict, item: str) -> dict:
        if state.get("item") != item:
            raise LookupError("DAILY_CLAIM_OTHER_ITEM")
        status = state.get("status")
        if status in ("submitting", "ambiguous"):
            # The request left the process; policy forbids a second one.
            if status == "submitting":
                state["status"] = "ambiguous"
                state["last_code"] = "INTERRUPTED_AFTER_SUBMIT"
                self.save(state["day"], state["kind"], state)
            raise Ambiguous(state.get("last_code") or "INTERRUPTED_AFTER_SUBMIT")
        if status == "delivered":
            raise LookupError("ALREADY_DELIVERED")
        if status in ("delivery_claimed", "delivery_ambiguous"):
            raise LookupError("DELIVERY_NOT_CONFIRMED_CHECK_PRIVATE_CHAT")
        if status == "failed":
            raise LookupError(state.get("last_code") or "GENERATION_FAILED")
        if status == "rejected":
            state["status"] = "blocked"
            self.save(state["day"], state["kind"], state)
            raise LookupError(state.get("last_code") or "ALL_PROVIDERS_REJECTED")
        if status == "blocked":
            raise LookupError(state.get("last_code") or "DAILY_CLAIM_BLOCKED")
        return state

    def _select(self, kind: str, day: str, attempted: set[str], attempts: list[dict]):
        for adapter in self.adapters:
            if adapter.kind != kind or adapter.id in attempted:
                continue
            health = self.permitted(adapter)
            if health.ok:
                return adapter, health
            attempts.append({"provider": adapter.id, "code": health.code, "at": _stamp()})
        return None

    @staticmethod
    def _blocked_code(attempts: list[dict]) -> str:
        codes = [a.get("code", "") for a in attempts]
        return "NO_PROVIDER:" + (",".join(codes[-6:]) if codes else "NONE")

    # ------------------------------------------------------------------ poll
    def poll(self, state: dict, brief: dict | None = None) -> dict:
        if state.get("status") == DONE:
            return state
        if state.get("status") != "submitted":
            raise LookupError("MEDIA_TASK_NOT_POLLABLE")
        adapter = next((a for a in self.adapters if a.id == state.get("provider")), None)
        if adapter is None:
            raise LookupError("PROVIDER_ADAPTER_MISSING")
        result = adapter.poll(state.get("task") or {})
        status = result.get("state")
        if status == PENDING:
            return state
        if status == DONE:
            state["status"] = DONE
            state["result"] = result.get("path") or result.get("url")
            if result.get("task"):
                state["task"] = result["task"]
            self.save(state["day"], state["kind"], state)
            return state
        state["status"] = "failed"
        state["last_code"] = result.get("code") or "PROVIDER_FAILED"
        self.save(state["day"], state["kind"], state)
        return state

    # ------------------------------------------------------------- lifecycle
    def mark(self, state: dict, status: str, **fields) -> dict:
        state.update(fields)
        state["status"] = status
        self.save(state["day"], state["kind"], state)
        return state


def self_test() -> None:
    """Offline regression: claim, pre-admission failover, ambiguous lock."""
    class Fake:
        kind = "video"
        cost_tier = "free"

        def __init__(self, pid, ready=True, outcome="ok"):
            self.id, self.ready, self.outcome = pid, ready, outcome
            self.submits = 0

        def preflight(self, day):
            return Health(self.ready, "READY" if self.ready else "NOT_READY")

        def submit(self, brief):
            self.submits += 1
            if self.outcome == "rejected":
                raise Rejected("HTTP_403")
            if self.outcome == "ambiguous":
                raise Ambiguous("TIMEOUT")
            return {"state": DONE, "path": "/tmp/x.mp4", "task": {"id": "t1"}}

        def poll(self, task):
            return {"state": DONE, "path": "/tmp/x.mp4"}

    class FakeDB:
        def __init__(self):
            self.data = {}
            self.pushes = 0

        def get_meta(self, key):
            return self.data.get(key)

        def set_meta(self, key, value):
            self.data[key] = value

        def persist_cloud_state(self, ref):
            self.pushes += 1

    db = FakeDB()
    a = Fake("a")
    r = Router(db, [a])
    state = r.start("2026-12-03", "video", "item-1", {})
    assert state["status"] == DONE and a.submits == 1
    resumed = r.start("2026-12-03", "video", "item-1", {})
    assert resumed["status"] == DONE and a.submits == 1
    try:
        r.start("2026-12-03", "video", "item-2", {})
    except LookupError as exc:
        assert "OTHER_ITEM" in str(exc)
    else:
        raise AssertionError("another item on the same day must be refused")
    assert a.submits == 1

    db2 = FakeDB()
    first = Fake("first", outcome="rejected")
    second = Fake("second")
    r2 = Router(db2, [first, second])
    state2 = r2.start("2026-12-03", "video", "item-2", {})
    assert state2["provider"] == "second" and first.submits == 1 and second.submits == 1
    assert [x["provider"] for x in state2["attempts"]] == ["first"]

    db3 = FakeDB()
    bad = Fake("bad", outcome="ambiguous")
    other = Fake("other")
    r3 = Router(db3, [bad, other])
    try:
        r3.start("2026-12-03", "video", "item-3", {})
    except Ambiguous:
        pass
    else:
        raise AssertionError("ambiguous submission must raise")
    assert other.submits == 0
    try:
        r3.start("2026-12-03", "video", "item-3", {})
    except Ambiguous:
        pass
    else:
        raise AssertionError("ambiguous state must stay locked")
    assert bad.submits == 1 and other.submits == 0

    db4 = FakeDB()
    paid = Fake("paid")
    paid.cost_tier = "trial"
    r4 = Router(db4, [paid])
    try:
        r4.start("2026-12-03", "video", "item-4", {})
    except LookupError as exc:
        assert "PAID_PROVIDER_DISABLED" in str(exc)
    else:
        raise AssertionError("trial provider must be refused at $0")
    assert paid.submits == 0

    print("MEDIA_ROUTER_SELF_TEST_OK")


if __name__ == "__main__":
    self_test()
