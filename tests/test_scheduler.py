import asyncio
import random

import pytest

from ipgw.config import BackoffConfig
from ipgw.connectors.base import Connector, ConnectorError, create_connector
from ipgw.connectors.modbus import ModbusConnector, plan_reads
from ipgw.metrics import default_metrics
from ipgw.model import Quality
from ipgw.scheduler import Backoff, DevicePoller
from ipgw.tagstore import TagStore


class FakeConnector(Connector):
    protocol = "fake"

    def __init__(self, device, script=None):
        super().__init__(device)
        self._connected = False
        self.script = list(script or [])
        self.connect_failures = 0
        self.writes = []
        self.closed = 0

    @property
    def connected(self):
        return self._connected

    async def connect(self):
        if self.connect_failures:
            self.connect_failures -= 1
            raise ConnectorError("refused")
        self._connected = True

    async def close(self):
        self._connected = False
        self.closed += 1

    async def read(self, tags):
        item = self.script.pop(0) if self.script else {}
        if isinstance(item, Exception):
            raise item
        return item

    async def write(self, tag, raw_value):
        self.writes.append((tag.name, raw_value))


RAW = {"speed": 1500, "temp": 215, "level": 1.5, "amps": 820, "run": True}


@pytest.fixture
def parts(config):
    device = config.devices[0]
    store = TagStore(config.devices)
    metrics = default_metrics()
    connector = FakeConnector(device)
    poller = DevicePoller(
        device, connector, store, metrics, backoff=Backoff(device.backoff, jitter=False)
    )
    return poller, connector, store, metrics


def test_backoff_grows_and_caps():
    b = Backoff(BackoffConfig(initial=1, maximum=10, factor=2), jitter=False)
    assert [b.next() for _ in range(6)] == [1, 2, 4, 8, 10, 10]
    b.reset()
    assert b.next() == 1


def test_backoff_jitter_bounds():
    b = Backoff(BackoffConfig(initial=4, maximum=4), rng=random.Random(1))
    for _ in range(50):
        assert 2 <= b.next() <= 4


async def test_successful_poll_applies_scaling(parts):
    poller, connector, store, metrics = parts
    connector.script = [RAW]
    assert await poller.poll_once()
    assert store.get("temp").value == pytest.approx(21.5)
    assert store.get("amps").value == pytest.approx(8.2)
    assert store.get("speed").quality is Quality.GOOD
    assert metrics.value("ipgw_polls_total", {"device": "plc"}) == 1
    assert metrics.value("ipgw_device_connected", {"device": "plc"}) == 1
    assert metrics.value("ipgw_tag_changes_total", {"device": "plc"}) == 5


async def test_missing_tag_marked_bad(parts):
    poller, connector, store, _ = parts
    connector.script = [{k: v for k, v in RAW.items() if k != "level"}]
    await poller.poll_once()
    assert store.get("level").quality is Quality.BAD
    assert store.get("speed").quality is Quality.GOOD


async def test_read_failure_marks_bad_and_disconnects(parts):
    poller, connector, store, metrics = parts
    connector.script = [RAW, ConnectorError("timeout")]
    await poller.poll_once()
    assert not await poller.poll_once()
    assert not connector.connected
    assert {v.quality for v in store.all()} == {Quality.BAD}
    # The last good value is preserved for diagnostics.
    assert store.get("speed").value == 1500
    assert metrics.value("ipgw_poll_errors_total", {"device": "plc"}) == 1
    assert metrics.value("ipgw_device_connected", {"device": "plc"}) == 0


async def test_reconnect_after_failures(parts):
    poller, connector, store, metrics = parts
    connector.connect_failures = 2
    connector.script = [RAW]
    assert not await poller.poll_once()
    assert not await poller.poll_once()
    assert await poller.poll_once()
    assert store.get("speed").quality is Quality.GOOD
    assert metrics.value("ipgw_reconnects_total", {"device": "plc"}) == 0  # attempts not counted
    assert poller.backoff.attempts == 0


async def test_run_loop_uses_backoff_then_interval(parts):
    poller, connector, _, metrics = parts
    connector.connect_failures = 3
    connector.script = [RAW, RAW]
    delays = []

    async def fake_sleep(delay):
        delays.append(delay)
        if len(delays) == 5:
            await poller.stop()

    poller._sleep = fake_sleep
    await asyncio.wait_for(poller.run(), timeout=2)
    assert delays[:3] == [1.0, 2.0, 4.0]
    assert all(0 <= d <= poller.device.poll_interval for d in delays[3:])
    assert metrics.value("ipgw_reconnects_total", {"device": "plc"}) == 3


async def test_timeout_is_treated_as_failure(parts, config):
    poller, connector, store, _ = parts

    async def hang(tags):
        await asyncio.sleep(10)

    connector.read = hang
    poller.device = config.devices[0].model_copy(update={"timeout": 0.05})
    assert not await poller.poll_once()
    assert store.get("speed").quality is Quality.BAD


async def test_write_reverses_scaling(parts):
    poller, connector, store, _ = parts
    connector.script = [RAW]
    await poller.poll_once()
    _, temp = store.metadata("temp")
    await poller.write(temp, 22.0)
    assert connector.writes == [("temp", 220)]


async def test_write_requires_connection(parts):
    poller, _, store, _ = parts
    _, speed = store.metadata("speed")
    with pytest.raises(ConnectorError, match="not connected"):
        await poller.write(speed, 1)


def test_factory_returns_protocol_adapter(config):
    assert isinstance(create_connector(config.devices[0]), ModbusConnector)
    with pytest.raises(ValueError, match="no connector"):
        create_connector(config.devices[0].model_copy(update={"protocol": "profinet"}))


def test_plan_reads_merges_contiguous_blocks(config):
    blocks = plan_reads(config.devices[0].tags)
    summary = {(str(area), start, count) for area, start, count, _ in blocks}
    assert summary == {("holding", 0, 4), ("input", 0, 1), ("coil", 0, 1)}


def test_plan_reads_splits_on_large_gap(config):
    from ipgw.config import TagConfig

    tags = [
        TagConfig(name="a", address=0),
        TagConfig(name="b", address=5, datatype="float32"),
        TagConfig(name="c", address=100),
    ]
    blocks = [(start, count) for _, start, count, _ in plan_reads(tags)]
    assert blocks == [(0, 7), (100, 1)]
