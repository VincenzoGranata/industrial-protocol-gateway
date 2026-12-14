from __future__ import annotations

import socket
from typing import Any

import pytest

from ipgw.config import GatewayConfig


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def make_config(**overrides: Any) -> GatewayConfig:
    data: dict[str, Any] = {
        "devices": [
            {
                "name": "plc",
                "protocol": "modbus",
                "port": 5020,
                "poll_interval": 0.1,
                "tags": [
                    {"name": "speed", "address": 0, "datatype": "uint16", "unit": "rpm"},
                    {
                        "name": "temp",
                        "address": 1,
                        "datatype": "int16",
                        "scale": 0.1,
                        "deadband": 0.5,
                    },
                    {"name": "level", "address": 2, "datatype": "float32"},
                    {"name": "amps", "address": 0, "register_type": "input", "scale": 0.01},
                    {"name": "run", "address": 0, "register_type": "coil", "datatype": "bool"},
                ],
            }
        ],
        "mqtt": {"enabled": False},
        "api": {"write_allowlist": ["speed", "run"]},
    }
    data.update(overrides)
    return GatewayConfig.model_validate(data)


@pytest.fixture
def config() -> GatewayConfig:
    return make_config()
