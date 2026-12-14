from ipgw.config import MqttConfig
from ipgw.metrics import Metrics
from ipgw.model import Quality, TagValue
from ipgw.publishers.mqtt import build_payload, build_topic


def test_sparkplug_topics():
    cfg = MqttConfig(group_id="plant", edge_node_id="gw1")
    assert build_topic(cfg, "NBIRTH") == "spBv1.0/plant/NBIRTH/gw1"
    assert build_topic(cfg, "DDATA", "skid") == "spBv1.0/plant/DDATA/gw1/skid"


def test_payload_shape():
    values = [TagValue("a", "d", 1.5, Quality.GOOD, timestamp=10.0, unit="bar")]
    payload = build_payload(values, seq=7, now=12.5)
    assert payload == {
        "timestamp": 12500,
        "seq": 7,
        "metrics": [
            {"name": "a", "value": 1.5, "quality": "GOOD", "unit": "bar", "timestamp": 10000}
        ],
    }


def test_metrics_render():
    m = Metrics()
    m.describe("x_total", "counter", "Things.")
    m.inc("x_total", labels={"device": 'a"b'})
    m.inc("x_total", 2, labels={"device": 'a"b'})
    m.set("y", 0.5)
    text = m.render()
    assert "# HELP x_total Things." in text
    assert 'x_total{device="a\\"b"} 3' in text
    assert "y 0.5" in text
    assert text.endswith("\n")
