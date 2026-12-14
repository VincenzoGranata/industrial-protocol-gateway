"""Gateway configuration and tag map schema.

The whole gateway is described by a single YAML document that is validated
with pydantic before anything touches the network. Validation errors are
reported with the full path of the offending field, which makes broken tag
maps easy to fix.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class DataType(StrEnum):
    BOOL = "bool"
    INT16 = "int16"
    UINT16 = "uint16"
    INT32 = "int32"
    UINT32 = "uint32"
    FLOAT32 = "float32"
    FLOAT64 = "float64"


class ByteOrder(StrEnum):
    BIG = "big"
    LITTLE = "little"


class RegisterType(StrEnum):
    HOLDING = "holding"
    INPUT = "input"
    COIL = "coil"
    DISCRETE = "discrete"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TagConfig(_Strict):
    """A single process value exposed by the gateway."""

    name: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.\-]+$", max_length=128)]
    description: str = ""
    datatype: DataType = DataType.UINT16
    unit: str = ""

    # Modbus addressing
    address: Annotated[int, Field(ge=0, le=65535)] | None = None
    register_type: RegisterType = RegisterType.HOLDING
    byte_order: ByteOrder = ByteOrder.BIG
    word_order: ByteOrder = ByteOrder.BIG

    # OPC UA addressing
    node_id: str | None = None

    # Engineering conversion: value = raw * scale + offset
    scale: float = 1.0
    offset: float = 0.0
    deadband: Annotated[float, Field(ge=0)] = 0.0

    @model_validator(mode="after")
    def _check_bit_types(self) -> TagConfig:
        bit_area = self.register_type in (RegisterType.COIL, RegisterType.DISCRETE)
        if bit_area and self.datatype is not DataType.BOOL:
            raise ValueError(f"{self.register_type} tags must use datatype 'bool'")
        if self.scale == 0:
            raise ValueError("scale must not be zero")
        return self


class BackoffConfig(_Strict):
    initial: Annotated[float, Field(gt=0)] = 1.0
    maximum: Annotated[float, Field(gt=0)] = 30.0
    factor: Annotated[float, Field(ge=1)] = 2.0


class DeviceConfig(_Strict):
    name: Annotated[str, Field(pattern=r"^[A-Za-z0-9_\-]+$")]
    protocol: Literal["modbus", "opcua"]
    enabled: bool = True

    host: str = "127.0.0.1"
    port: int | None = None
    unit_id: Annotated[int, Field(ge=0, le=255)] = 1
    endpoint: str | None = None

    poll_interval: Annotated[float, Field(gt=0)] = 1.0
    timeout: Annotated[float, Field(gt=0)] = 3.0
    stale_after: Annotated[float, Field(gt=0)] | None = None
    backoff: BackoffConfig = BackoffConfig()
    tags: list[TagConfig] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_addressing(self) -> DeviceConfig:
        for tag in self.tags:
            if self.protocol == "modbus" and tag.address is None:
                raise ValueError(f"tag '{tag.name}': modbus tags require 'address'")
            if self.protocol == "opcua" and not tag.node_id:
                raise ValueError(f"tag '{tag.name}': opcua tags require 'node_id'")
        if self.protocol == "opcua" and not self.endpoint:
            raise ValueError("opcua devices require 'endpoint'")
        return self

    @property
    def effective_port(self) -> int:
        return self.port if self.port is not None else 502

    @property
    def effective_stale_after(self) -> float:
        return self.stale_after if self.stale_after is not None else self.poll_interval * 3


class MqttConfig(_Strict):
    enabled: bool = True
    host: str = "127.0.0.1"
    port: int = 1883
    username: str | None = None
    password: str | None = None
    client_id: str = "ipgw"
    group_id: str = "plant"
    edge_node_id: str = "gateway-01"
    qos: Annotated[int, Field(ge=0, le=2)] = 0
    retain: bool = False


class ApiConfig(_Strict):
    enabled: bool = True
    host: str = "0.0.0.0"
    port: int = 8080
    write_allowlist: list[str] = Field(default_factory=list)


class GatewayConfig(_Strict):
    devices: list[DeviceConfig] = Field(min_length=1)
    mqtt: MqttConfig = MqttConfig()
    api: ApiConfig = ApiConfig()

    @model_validator(mode="after")
    def _check_cross_references(self) -> GatewayConfig:
        device_names: set[str] = set()
        tags: dict[str, tuple[DeviceConfig, TagConfig]] = {}
        for device in self.devices:
            if device.name in device_names:
                raise ValueError(f"duplicate device name '{device.name}'")
            device_names.add(device.name)
            for tag in device.tags:
                if tag.name in tags:
                    raise ValueError(f"duplicate tag name '{tag.name}'")
                tags[tag.name] = (device, tag)
        for name in self.api.write_allowlist:
            if name not in tags:
                raise ValueError(f"write_allowlist references unknown tag '{name}'")
            _, tag = tags[name]
            if tag.register_type in (RegisterType.INPUT, RegisterType.DISCRETE):
                raise ValueError(f"write_allowlist tag '{name}' is read-only ({tag.register_type})")
        return self

    def find_tag(self, name: str) -> tuple[DeviceConfig, TagConfig] | None:
        for device in self.devices:
            for tag in device.tags:
                if tag.name == name:
                    return device, tag
        return None


def load_config(path: str | Path) -> GatewayConfig:
    with Path(path).open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    return GatewayConfig.model_validate(data)
