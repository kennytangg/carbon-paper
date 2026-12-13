"""Pure guards: token buckets, cooldowns, input bounds, client address, event hub limits."""

import pytest

from lab.controller.guards import Cooldown, TokenBucket, bounded_int, client_ip, one_of
from lab.controller.hub import EventHub


def test_bucket_allows_burst_then_refuses_and_refills():
    b = TokenBucket(capacity=3, rate=0.5)
    assert [b.take("a", 0.0)[0] for _ in range(3)] == [True, True, True]
    ok, wait = b.take("a", 0.0)
    assert not ok and wait == pytest.approx(2.0)
    assert not b.take("a", 1.0)[0]          # half a token after 1 s
    assert b.take("a", 2.1)[0]              # a whole token after 2 s


def test_bucket_keys_are_independent_and_bounded():
    b = TokenBucket(capacity=1, rate=0.01, max_keys=100)
    assert b.take("a", 0)[0] and not b.take("a", 0)[0]
    assert b.take("b", 0)[0]
    for i in range(500):
        b.take(f"ip{i}", 0)
    assert len(b) == 100


def test_cooldown_is_global_and_reports_remaining():
    c = Cooldown(3.0)
    assert c.try_mark(10.0) == 0.0
    assert c.try_mark(11.0) == pytest.approx(2.0)
    assert c.remaining(12.5) == pytest.approx(0.5)
    assert c.try_mark(13.0) == 0.0


@pytest.mark.parametrize("raw,ok", [(1, True), (50, True), (0, False), (51, False), (True, False), ("7", True),
                                    ("1e3", False), (2.5, False), ("9999999", False), ([], False)])
def test_bounded_int(raw, ok):
    if ok:
        assert 1 <= bounded_int(raw, 1, 50) <= 50
    else:
        with pytest.raises(ValueError):
            bounded_int(raw, 1, 50)


def test_bounded_int_default_and_one_of():
    assert bounded_int(None, 1, 50, default=10) == 10
    assert one_of(None, {"a", "b"}, default="a") == "a"
    with pytest.raises(ValueError):
        one_of("__import__('os')", {"a", "b"})


def test_client_ip_trusts_proxy_header_only_when_told():
    h = {"X-Real-IP": "203.0.113.9", "X-Forwarded-For": "1.1.1.1, 198.51.100.2"}
    assert client_ip(h, "127.0.0.1", trust_proxy=True) == "203.0.113.9"
    assert client_ip({"X-Forwarded-For": "1.1.1.1, 198.51.100.2"}, "127.0.0.1", True) == "198.51.100.2"
    assert client_ip(h, "127.0.0.1", trust_proxy=False) == "127.0.0.1"


def test_replica_tamper_event_is_forwarded():
    from lab.controller.config import Config
    from lab.controller.ledger import LedgerCluster
    hub = EventHub()
    L = LedgerCluster(Config(), hub)
    L._on_node_event("n2", {"event": "tamper", "data": '{"type": "tamper", "node": "n2", "ts": 5.0, "index": 7, '
                                                       '"op": "set", "path": "req.body.x", "at": 4.0}'})
    ev = hub.buffer[-1]
    assert ev["type"] == "tamper" and ev["node"] == "n2" and ev["index"] == 7 and ev["at"] == 5.0 and ev["event_at"] == 4.0
    hub.publish("ledger", "x", id=999, t=0)
    assert hub.buffer[-1]["src"] == "ledger" and hub.buffer[-1]["id"] != 999


def test_hub_limits_subscribers_and_keeps_kills_in_history():
    hub = EventHub(keep=50, max_subscribers=3, per_ip=2)
    assert hub.subscribe("a") and hub.subscribe("a")
    assert hub.subscribe("a") is None                 # per address
    assert hub.subscribe("b")
    assert hub.subscribe("c") is None                 # in total
    hub.publish("lab", "worker_killed", worker="w01")
    for i in range(200):
        hub.publish("cluster", "lease", key=str(i))
    hub.publish("lab", "snapshot", keep=False)
    assert len(hub.buffer) == 50
    assert all(e["type"] != "snapshot" for e in hub.buffer)
    # the kill fell out of the 50-event ring buffer: history can only return what is still buffered
    hub2 = EventHub(keep=400)
    hub2.publish("lab", "worker_killed", worker="w01")
    for i in range(300):
        hub2.publish("cluster", "lease", key=str(i))
    hist2 = hub2.history(notable=10, latest=5)
    assert hist2[0]["type"] == "worker_killed" and len(hist2) == 6
    assert [e["id"] for e in hist2] == sorted(e["id"] for e in hist2)
