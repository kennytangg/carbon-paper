"""Scheduler invariants: every pending task is handed out exactly once, whatever stealing and deaths do."""

import random

import pytest

from conftest import make_tasks
from distributed.cluster.common import task_key
from distributed.cluster.scheduler import POLICIES, Scheduler


def _setup(n_plots=60, n_workers=6, policy="affinity", steal="half"):
    tasks = make_tasks(n_plots, sites=7)
    by_key = {task_key(t): t for t in tasks}
    order = list(by_key)
    workers = [f"w{i}" for i in range(n_workers)]
    return by_key, order, workers, Scheduler(policy, by_key, order, workers, steal=steal)


def test_task_key_matches_existing_runner():
    from estimation.runner import task_key as runner_key
    for t in make_tasks(5):
        assert task_key(t) == runner_key(t)


@pytest.mark.parametrize("policy", POLICIES)
def test_initial_placement_covers_every_task_once(policy):
    by_key, order, workers, s = _setup(policy=policy)
    seen = []
    for w in workers:
        while True:
            got = s.take(w, 3)
            if not got:
                break
            seen += got
    assert sorted(seen) == sorted(order)


@pytest.mark.parametrize("steal", ["half", "bucket"])
def test_stealing_never_loses_or_duplicates(steal):
    rng = random.Random(3)
    for trial in range(20):
        by_key, order, workers, s = _setup(n_plots=rng.randint(5, 80), n_workers=rng.randint(2, 9), steal=steal)
        taken, outstanding = [], {}
        dead = set()
        steps = 0
        while s.pending() or outstanding:
            steps += 1
            assert steps < 100000
            live = [w for w in workers if w not in dead]
            w = rng.choice(live)
            r = rng.random()
            if r < 0.05 and len(live) > 1 and trial % 2 == 0:
                # the worker dies: its queue is re-placed, its outstanding tasks come back
                dead.add(w)
                s.worker_left(w)
                for k, holder in list(outstanding.items()):
                    if holder == w:
                        del outstanding[k]
                        s.requeue(k, w)
                continue
            if r < 0.15 and outstanding:
                k = rng.choice(list(outstanding))
                if outstanding[k] == w:  # the holder fails the attempt
                    del outstanding[k]
                    s.requeue(k, w)
                    continue
            got = s.take(w, rng.randint(1, 3))
            for k in got:
                assert k not in outstanding
                outstanding[k] = w
            # finish some outstanding work
            for k in [k for k, h in outstanding.items() if h == w][: rng.randint(0, 2)]:
                del outstanding[k]
                taken.append(k)
        assert sorted(taken) == sorted(order), "every task completes exactly once"
        if trial % 2 == 1:
            assert s.steal_events > 0 or len(workers) == 1


def test_static_dead_worker_queue_is_replaced_over_survivors():
    for policy in ("tile", "ring", "lpt"):
        by_key, order, workers, s = _setup(policy=policy)
        victim = max(workers, key=lambda w: len(s.queues[w]))
        n = len(s.queues[victim])
        assert n > 0
        moved = s.worker_left(victim)
        assert moved == n and victim not in s.queues
        assert s.pending() == len(order)
        seen = []
        for w in s.live:
            while True:
                got = s.take(w, 5)
                if not got:
                    break
                seen += got
        assert sorted(seen) == sorted(order)


def test_ring_moves_only_the_dead_workers_buckets():
    by_key, order, workers, s = _setup(policy="ring", n_workers=8)
    before = {w: [k for _, ks in q.buckets for k in ks] for w, q in s.queues.items()}
    s.worker_left("w3")
    after = {w: [k for _, ks in q.buckets for k in ks] for w, q in s.queues.items()}
    for w in after:
        assert set(before[w]) <= set(after[w]), "survivors keep their own buckets"


def test_failed_attempt_is_retried_on_another_worker():
    for policy in ("tile", "ring", "lpt", "affinity"):
        by_key, order, workers, s = _setup(policy=policy)
        w = workers[0]
        k = s.take(w, 1)[0]
        s.requeue_elsewhere(k, w)
        holders = [x for x in workers if any(k in ks for _, ks in s.queues[x].buckets)]
        assert holders and holders[0] != w and len(holders) == 1
