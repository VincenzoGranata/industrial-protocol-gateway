"""End-to-end test: gateway poller against the in-process Modbus simulator."""

import asyncio

import pytest

from ipgw.config import GatewayConfig, load_config
from ipgw.connectors.modbus import ModbusConnector
from ipgw.metrics import default_metrics
from ipgw.model import Quality
from ipgw.scheduler import DevicePoller
from ipgw.simulator.modbus_sim import ModbusSimulator
from ipgw.tagstore import TagStore
from tests.conftest import free_port
from tests.test_config import ROOT

pytestmark = pytest.mark.integration


@pytest.fixture
async def simulator():
    port = free_port()
    sim = ModbusSimulator("127.0.0.1", port, period=0.05)
    task = asyncio.create_task(sim.serve())
    # Wait until the listener accepts connections.
    for _ in range(100):
        try:
            _, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.close()
            await writer.wait_closed()
            break
        except OSError:
            await asyncio.sleep(0.05)
    yield sim, port
    await sim.shutdown()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def _config(port: int) -> GatewayConfig:
    data = load_config(ROOT / "config" / "gateway.yaml").model_dump()
    skid = next(d for d in data["devices"] if d["name"] == "skid-01")
    skid["port"] = port
    skid["timeout"] = 1.0
    data["devices"] = [skid]
    data["api"]["write_allowlist"] = ["pump.speed_sp", "pump.running"]
    return GatewayConfig.model_validate(data)


async def test_poll_decode_and_write_back(simulator):
    _, port = simulator
    config = _config(port)
    device = config.devices[0]
    store = TagStore(config.devices)
    poller = DevicePoller(device, ModbusConnector(device), store, default_metrics())
    try:
        assert await poller.poll_once()
        speed = store.get("pump.speed_sp")
        assert speed.quality is Quality.GOOD
        assert speed.value == 1450
        assert 10 < store.get("tank.temperature").value < 40
        assert 1.5 < store.get("line.pressure").value < 6.0
        assert store.get("pump.running").value is True
        assert store.get("pump.current").value > 0

        # CDAB counter must increase monotonically between polls.
        first = store.get("line.pieces").value
        await asyncio.sleep(0.2)
        await poller.poll_once()
        assert store.get("line.pieces").value > first

        _, speed_tag = store.metadata("pump.speed_sp")
        await poller.write(speed_tag, 900)
        _, run_tag = store.metadata("pump.running")
        await poller.write(run_tag, False)
        await asyncio.sleep(0.2)
        await poller.poll_once()
        assert store.get("pump.speed_sp").value == 900
        assert store.get("pump.running").value is False
        assert store.get("pump.current").value == 0
    finally:
        await poller.stop()


async def test_device_down_marks_bad(simulator):
    sim, port = simulator
    config = _config(port)
    device = config.devices[0]
    store = TagStore(config.devices)
    poller = DevicePoller(device, ModbusConnector(device), store, default_metrics())
    assert await poller.poll_once()
    await sim.shutdown()
    await asyncio.sleep(0.1)
    assert not await poller.poll_once()
    assert store.get("pump.speed_sp").quality is Quality.BAD
    await poller.stop()


async def test_unreachable_device():
    config = _config(free_port())
    device = config.devices[0]
    store = TagStore(config.devices)
    poller = DevicePoller(device, ModbusConnector(device), store, default_metrics())
    assert not await poller.poll_once()
    assert {v.quality for v in store.all()} == {Quality.BAD}
