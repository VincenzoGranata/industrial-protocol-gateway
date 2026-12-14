"""Modbus TCP connector built on pymodbus."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from pymodbus.client import AsyncModbusTcpClient
from pymodbus.exceptions import ModbusException

from ipgw.codec import decode_registers, encode_value, register_count
from ipgw.config import DeviceConfig, RegisterType, TagConfig
from ipgw.connectors.base import Connector, ConnectorError, register

# Maximum registers per read request allowed by the Modbus specification.
MAX_REGISTERS_PER_READ = 125
MAX_BITS_PER_READ = 2000


def plan_reads(
    tags: Sequence[TagConfig], max_gap: int = 8
) -> list[tuple[RegisterType, int, int, list[TagConfig]]]:
    """Group tags into contiguous block reads.

    Tags in the same register area whose addresses are at most ``max_gap``
    apart are merged into a single request, which matters a lot on slow
    serial-to-TCP converters.
    """
    blocks: list[tuple[RegisterType, int, int, list[TagConfig]]] = []
    by_area: dict[RegisterType, list[TagConfig]] = {}
    for tag in tags:
        by_area.setdefault(tag.register_type, []).append(tag)
    for area, area_tags in by_area.items():
        limit = (
            MAX_BITS_PER_READ
            if area in (RegisterType.COIL, RegisterType.DISCRETE)
            else MAX_REGISTERS_PER_READ
        )
        area_tags.sort(key=lambda t: t.address or 0)
        start = end = -1
        members: list[TagConfig] = []
        for tag in area_tags:
            addr = tag.address or 0
            tag_end = addr + register_count(tag.datatype)
            if members and addr - end <= max_gap and max(end, tag_end) - start <= limit:
                end = max(end, tag_end)
                members.append(tag)
                continue
            if members:
                blocks.append((area, start, end - start, members))
            start, end, members = addr, tag_end, [tag]
        if members:
            blocks.append((area, start, end - start, members))
    return blocks


@register("modbus")
class ModbusConnector(Connector):
    def __init__(self, device: DeviceConfig) -> None:
        super().__init__(device)
        self._client: AsyncModbusTcpClient | None = None

    @property
    def connected(self) -> bool:
        return self._client is not None and bool(self._client.connected)

    async def connect(self) -> None:
        # The pymodbus client binds to the running loop, so it is created here
        # rather than in __init__. Reconnects are driven by the poller.
        await self.close()
        client = AsyncModbusTcpClient(
            self.device.host,
            port=self.device.effective_port,
            timeout=self.device.timeout,
            retries=0,
            reconnect_delay=0,
        )
        if not await client.connect():
            client.close()
            raise ConnectorError(
                f"cannot connect to {self.device.host}:{self.device.effective_port}"
            )
        self._client = client

    async def close(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            client.close()

    def _require(self) -> AsyncModbusTcpClient:
        if self._client is None:
            raise ConnectorError("not connected")
        return self._client

    async def _read_block(self, area: RegisterType, address: int, count: int) -> list[Any]:
        client = self._require()
        unit = self.device.unit_id
        try:
            if area is RegisterType.HOLDING:
                rr = await client.read_holding_registers(address, count=count, device_id=unit)
            elif area is RegisterType.INPUT:
                rr = await client.read_input_registers(address, count=count, device_id=unit)
            elif area is RegisterType.COIL:
                rr = await client.read_coils(address, count=count, device_id=unit)
            else:
                rr = await client.read_discrete_inputs(address, count=count, device_id=unit)
        except (ModbusException, OSError) as exc:
            raise ConnectorError(f"read {area}@{address} failed: {exc}") from exc
        if rr.isError():
            raise ConnectorError(f"device returned error for {area}@{address}: {rr}")
        if area in (RegisterType.COIL, RegisterType.DISCRETE):
            return list(rr.bits[:count])
        return list(rr.registers)

    async def read(self, tags: Sequence[TagConfig]) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for area, start, count, members in plan_reads(tags):
            data = await self._read_block(area, start, count)
            for tag in members:
                offset = (tag.address or 0) - start
                if area in (RegisterType.COIL, RegisterType.DISCRETE):
                    values[tag.name] = bool(data[offset])
                    continue
                words = data[offset : offset + register_count(tag.datatype)]
                values[tag.name] = decode_registers(
                    words, tag.datatype, tag.byte_order, tag.word_order
                )
        return values

    async def write(self, tag: TagConfig, raw_value: Any) -> None:
        client = self._require()
        unit = self.device.unit_id
        address = tag.address or 0
        try:
            if tag.register_type is RegisterType.COIL:
                rr = await client.write_coil(address, bool(raw_value), device_id=unit)
            elif tag.register_type is RegisterType.HOLDING:
                words = encode_value(raw_value, tag.datatype, tag.byte_order, tag.word_order)
                rr = await client.write_registers(address, words, device_id=unit)
            else:
                raise ValueError(f"tag '{tag.name}' is read-only ({tag.register_type})")
        except (ModbusException, OSError) as exc:
            raise ConnectorError(f"write {tag.name} failed: {exc}") from exc
        if rr.isError():
            raise ConnectorError(f"device rejected write to {tag.name}: {rr}")
