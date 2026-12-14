from pathlib import Path

import pytest
from pydantic import ValidationError

from ipgw.config import GatewayConfig, load_config
from tests.conftest import make_config

ROOT = Path(__file__).resolve().parents[1]


def _device(**overrides):
    base = {
        "name": "d1",
        "protocol": "modbus",
        "tags": [{"name": "a", "address": 0}],
    }
    base.update(overrides)
    return base


def test_example_config_is_valid():
    cfg = load_config(ROOT / "config" / "gateway.yaml")
    assert {d.protocol for d in cfg.devices} == {"modbus", "opcua"}
    assert cfg.find_tag("line.flow") is not None


def test_docker_config_is_valid():
    cfg = load_config(ROOT / "docker" / "gateway.yaml")
    assert cfg.mqtt.host == "mosquitto"


def test_defaults(config):
    device = config.devices[0]
    assert device.effective_port == 5020
    assert device.effective_stale_after == pytest.approx(0.3)
    assert device.tags[0].byte_order == "big"


def test_duplicate_tag_names_rejected():
    with pytest.raises(ValidationError, match="duplicate tag name 'a'"):
        GatewayConfig.model_validate({"devices": [_device(), _device(name="d2")]})


def test_duplicate_device_names_rejected():
    with pytest.raises(ValidationError, match="duplicate device name"):
        GatewayConfig.model_validate(
            {"devices": [_device(), _device(tags=[{"name": "b", "address": 1}])]}
        )


def test_modbus_tag_requires_address():
    with pytest.raises(ValidationError, match="require 'address'"):
        GatewayConfig.model_validate({"devices": [_device(tags=[{"name": "a"}])]})


def test_opcua_requires_endpoint_and_node_id():
    with pytest.raises(ValidationError, match="require 'node_id'"):
        GatewayConfig.model_validate(
            {"devices": [_device(protocol="opcua", endpoint="opc.tcp://x:4840")]}
        )
    with pytest.raises(ValidationError, match="require 'endpoint'"):
        GatewayConfig.model_validate(
            {"devices": [_device(protocol="opcua", tags=[{"name": "a", "node_id": "i=1"}])]}
        )


def test_coil_must_be_bool():
    with pytest.raises(ValidationError, match="must use datatype 'bool'"):
        GatewayConfig.model_validate(
            {"devices": [_device(tags=[{"name": "a", "address": 0, "register_type": "coil"}])]}
        )


@pytest.mark.parametrize(
    "tag",
    [
        {"name": "a", "address": 70000},
        {"name": "a", "address": 0, "datatype": "int64"},
        {"name": "a", "address": 0, "deadband": -1},
        {"name": "a", "address": 0, "scale": 0},
        {"name": "bad name", "address": 0},
        {"name": "a", "address": 0, "unknown_key": 1},
    ],
)
def test_invalid_tag_fields(tag):
    with pytest.raises(ValidationError):
        GatewayConfig.model_validate({"devices": [_device(tags=[tag])]})


def test_allowlist_must_reference_existing_tag():
    with pytest.raises(ValidationError, match="unknown tag 'nope'"):
        make_config(api={"write_allowlist": ["nope"]})


def test_allowlist_rejects_read_only_area():
    with pytest.raises(ValidationError, match="read-only"):
        make_config(api={"write_allowlist": ["amps"]})


def test_empty_device_list_rejected():
    with pytest.raises(ValidationError):
        GatewayConfig.model_validate({"devices": []})
