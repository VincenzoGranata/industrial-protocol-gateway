import pytest

from ipgw.model import Quality
from ipgw.tagstore import TagStore, exceeds_deadband


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def store(config, clock):
    return TagStore(config.devices, clock=clock)


@pytest.mark.parametrize(
    ("prev", "cur", "deadband", "expected"),
    [
        (None, 1, 0, True),
        (1, 1, 0, False),
        (1, 2, 0, True),
        (10.0, 10.4, 0.5, False),
        (10.0, 10.5, 0.5, False),
        (10.0, 10.6, 0.5, True),
        (10.0, 9.4, 0.5, True),
        (True, False, 0.5, True),
        (False, False, 0.5, False),
        ("a", "b", 0, True),
    ],
)
def test_exceeds_deadband(prev, cur, deadband, expected):
    assert exceeds_deadband(prev, cur, deadband) is expected


def test_initial_state_unknown(store):
    value = store.get("temp")
    assert value.quality is Quality.UNKNOWN
    assert value.value is None
    assert store.get("missing") is None


def test_deadband_suppresses_small_changes(store):
    q = store.subscribe()
    assert store.update("temp", 20.0)
    assert not store.update("temp", 20.3)
    assert store.get("temp").value == 20.0  # last reported value is kept
    assert store.update("temp", 20.6)
    assert [q.get_nowait().value for _ in range(q.qsize())] == [20.0, 20.6]


def test_deadband_is_relative_to_last_reported_value(store):
    store.update("temp", 20.0)
    # Slow drift: each step is inside the deadband but the total is not.
    assert not store.update("temp", 20.3)
    assert store.update("temp", 20.6)


def test_quality_change_always_published(store):
    store.update("speed", 100)
    q = store.subscribe()
    assert store.update("speed", 100, Quality.BAD)
    assert q.get_nowait().quality is Quality.BAD
    assert store.update("speed", 100, Quality.GOOD)


def test_mark_device(store):
    for name in ("speed", "temp"):
        store.update(name, 1)
    changed = store.mark_device("plc", Quality.BAD)
    assert changed == 5
    assert {v.quality for v in store.all()} == {Quality.BAD}
    assert store.mark_device("plc", Quality.BAD) == 0


def test_mark_stale_uses_last_good_sample(store, clock):
    store.update("speed", 100)
    clock.now += 0.2
    assert store.mark_stale() == 0
    store.update("speed", 100)  # unchanged value still refreshes the timestamp
    clock.now += 0.2
    assert store.mark_stale() == 0
    clock.now += 0.2
    assert store.mark_stale() == 1
    assert store.get("speed").quality is Quality.STALE
    # A fresh sample brings it back to GOOD.
    assert store.update("speed", 100)
    assert store.get("speed").quality is Quality.GOOD


def test_slow_subscriber_drops_oldest(store):
    q = store.subscribe(maxsize=2)
    for v in (1, 2, 3):
        store.update("speed", v)
    assert [q.get_nowait().value for _ in range(2)] == [2, 3]


def test_snapshots_are_copies(store):
    store.update("speed", 1)
    snap = store.get("speed")
    snap.value = 999
    assert store.get("speed").value == 1
