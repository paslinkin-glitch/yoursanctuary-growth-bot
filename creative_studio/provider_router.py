"""Fail-closed provider selection. Preflight must never submit generation."""
from dataclasses import dataclass
from typing import Callable, Protocol

class Provider(Protocol):
    id: str
    def preflight(self, day: str) -> bool: ...
    def submit(self, brief: dict) -> dict: ...
    def poll(self, task_id: str) -> dict: ...

def select_provider(providers, day):
    for provider in providers:
        try:
            if provider.preflight(day) is True:
                return provider
        except Exception:
            continue
    return None

def submit_once(providers, day, brief, claim: Callable):
    """claim(provider_id) must atomically persist the shared daily claim.
    No fallback after claim, even if submit raises or returns unknown status.
    Caller must validate approval and date before calling.
    """
    provider = select_provider(providers, day)
    if provider is None:
        return None
    if not claim(provider.id):
        return None
    return provider.id, provider.submit(brief)

def self_test():
    class Fake:
        def __init__(self, id, ready, fail=False):
            self.id, self.ready, self.fail = id, ready, fail
            self.calls = 0
        def preflight(self, day):
            return self.ready
        def submit(self, brief):
            self.calls += 1
            if self.fail:
                raise TimeoutError()
            return {"task_id": "test"}
    a, b, c = Fake("a", False), Fake("b", True, True), Fake("c", True)
    claims = []
    def claim(id):
        if claims:
            return False
        claims.append(id)
        return True
    try:
        submit_once([a,b,c], "test", {}, claim)
    except TimeoutError:
        pass
    else:
        raise AssertionError("expected timeout")
    assert claims == ["b"] and (a.calls,b.calls,c.calls) == (0,1,0)
    assert submit_once([c], "test", {}, claim) is None
    assert c.calls == 0
    assert select_provider([a], "test") is None
    print("PROVIDER_ROUTER_SELF_TEST_OK")

if __name__ == "__main__":
    self_test()
