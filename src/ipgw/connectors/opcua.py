"""OPC UA connector built on asyncua."""

from __future__ import annotations

import contextlib
from collections.abc import Sequence
from typing import Any

from asyncua import Client, ua

from ipgw.config import DataType, DeviceConfig, TagConfig
from ipgw.connectors.base import Connector, ConnectorError, register

_VARIANTS: dict[DataType, ua.VariantType] = {
    DataType.BOOL: ua.VariantType.Boolean,
    DataType.INT16: ua.VariantType.Int16,
    DataType.UINT16: ua.VariantType.UInt16,
    DataType.INT32: ua.VariantType.Int32,
    DataType.UINT32: ua.VariantType.UInt32,
    DataType.FLOAT32: ua.VariantType.Float,
    DataType.FLOAT64: ua.VariantType.Double,
}


@register("opcua")
class OpcUaConnector(Connector):
    def __init__(self, device: DeviceConfig) -> None:
        super().__init__(device)
        self._client: Client | None = None

    @property
    def connected(self) -> bool:
        return self._client is not None

    async def connect(self) -> None:
        client = Client(url=self.device.endpoint or "", timeout=self.device.timeout)
        try:
            await client.connect()
        except (TimeoutError, OSError, ua.UaError) as exc:
            raise ConnectorError(f"cannot connect to {self.device.endpoint}: {exc}") from exc
        self._client = client

    async def close(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            # Best effort: the session may already be gone.
            with contextlib.suppress(Exception):
                await client.disconnect()

    def _require(self) -> Client:
        if self._client is None:
            raise ConnectorError("not connected")
        return self._client

    async def read(self, tags: Sequence[TagConfig]) -> dict[str, Any]:
        client = self._require()
        nodes = [client.get_node(tag.node_id) for tag in tags]
        try:
            values = await client.read_values(nodes)
        except (TimeoutError, OSError, ua.UaError) as exc:
            raise ConnectorError(f"read failed: {exc}") from exc
        return {tag.name: value for tag, value in zip(tags, values, strict=True)}

    async def write(self, tag: TagConfig, raw_value: Any) -> None:
        client = self._require()
        node = client.get_node(tag.node_id)
        variant = ua.Variant(raw_value, _VARIANTS[tag.datatype])
        try:
            await node.write_value(ua.DataValue(variant))
        except (TimeoutError, OSError, ua.UaError) as exc:
            raise ConnectorError(f"write {tag.name} failed: {exc}") from exc
