import pytest
from fastapi.testclient import TestClient

from ipgw.api import create_app
from ipgw.connectors.base import ConnectorError
from ipgw.metrics import default_metrics
from ipgw.model import Quality
from ipgw.tagstore import TagStore


class RecordingWriter:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    async def write(self, tag_name, value):
        if self.error:
            raise self.error
        self.calls.append((tag_name, value))


@pytest.fixture
def store(config):
    s = TagStore(config.devices)
    s.update("speed", 1450)
    s.update("temp", 21.5)
    return s


@pytest.fixture
def writer():
    return RecordingWriter()


@pytest.fixture
def client(config, store, writer):
    metrics = default_metrics()
    metrics.set("ipgw_device_connected", 1, {"device": "plc"})
    return TestClient(create_app(config, store, metrics, writer))


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


def test_list_tags(client):
    tags = client.get("/tags").json()
    assert len(tags) == 5
    by_name = {t["name"]: t for t in tags}
    assert by_name["speed"]["value"] == 1450
    assert by_name["speed"]["quality"] == "GOOD"
    assert by_name["level"]["quality"] == "UNKNOWN"
    assert client.get("/tags", params={"device": "other"}).json() == []


def test_get_tag(client):
    body = client.get("/tags/temp").json()
    assert body == {**body, "name": "temp", "value": 21.5, "device": "plc"}


def test_unknown_tag_404(client):
    assert client.get("/tags/nope").status_code == 404
    assert client.get("/tags/nope/meta").status_code == 404
    assert client.put("/tags/nope", json={"value": 1}).status_code == 404


def test_tag_metadata(client):
    meta = client.get("/tags/temp/meta").json()
    assert meta["scale"] == 0.1
    assert meta["datatype"] == "int16"
    assert meta["protocol"] == "modbus"
    assert meta["writable"] is False
    assert client.get("/tags/speed/meta").json()["writable"] is True


def test_devices(client, store):
    store.update("level", None, Quality.BAD)
    devices = client.get("/devices").json()
    assert devices[0]["name"] == "plc"
    assert devices[0]["connected"] is True
    assert devices[0]["quality"]["BAD"] == 1


def test_write_allowed(client, writer):
    resp = client.put("/tags/speed", json={"value": 1200})
    assert resp.status_code == 200
    assert writer.calls == [("speed", 1200)]


def test_write_not_in_allowlist(client, writer):
    resp = client.put("/tags/temp", json={"value": 30})
    assert resp.status_code == 403
    assert writer.calls == []


def test_write_validation(client):
    assert client.put("/tags/speed", json={"value": "fast"}).status_code == 422
    assert client.put("/tags/speed", json={}).status_code == 422


@pytest.mark.parametrize(
    ("error", "status"), [(ConnectorError("down"), 502), (ValueError("too big"), 422)]
)
def test_write_errors(config, store, error, status):
    app = create_app(config, store, default_metrics(), RecordingWriter(error))
    assert TestClient(app).put("/tags/speed", json={"value": 1}).status_code == status


def test_write_without_writer(config, store):
    app = create_app(config, store, default_metrics(), None)
    assert TestClient(app).put("/tags/speed", json={"value": 1}).status_code == 503


def test_metrics_endpoint(client):
    client.put("/tags/temp", json={"value": 1})
    body = client.get("/metrics").text
    assert "# TYPE ipgw_polls_total counter" in body
    assert 'ipgw_device_connected{device="plc"} 1' in body
    assert 'ipgw_writes_total{result="forbidden"} 1' in body
