"""Conversion between raw 16-bit registers and typed engineering values.

Modbus only knows 16-bit registers; anything wider is split across several
registers and every vendor picks its own byte and word order. The helpers here
are pure functions so they can be tested exhaustively without a device.
"""

from __future__ import annotations

import math
import struct
from collections.abc import Sequence

from ipgw.config import ByteOrder, DataType, TagConfig

_FORMATS: dict[DataType, str] = {
    DataType.INT16: "h",
    DataType.UINT16: "H",
    DataType.INT32: "i",
    DataType.UINT32: "I",
    DataType.FLOAT32: "f",
    DataType.FLOAT64: "d",
}


def register_count(datatype: DataType) -> int:
    """Number of 16-bit registers needed to hold ``datatype``."""
    if datatype is DataType.BOOL:
        return 1
    return struct.calcsize(_FORMATS[datatype]) // 2


def _arrange(words: list[bytes], byte_order: ByteOrder, word_order: ByteOrder) -> bytes:
    if byte_order is ByteOrder.LITTLE:
        words = [w[::-1] for w in words]
    if word_order is ByteOrder.LITTLE:
        words = list(reversed(words))
    return b"".join(words)


def decode_registers(
    registers: Sequence[int],
    datatype: DataType,
    byte_order: ByteOrder = ByteOrder.BIG,
    word_order: ByteOrder = ByteOrder.BIG,
) -> int | float | bool:
    """Decode registers (as read from the wire) into a Python value.

    ``byte_order`` describes the order of the two bytes inside each register,
    ``word_order`` the order of registers inside a multi-register value. The
    common "CDAB" float layout is ``byte_order=big, word_order=little``.
    """
    expected = register_count(datatype)
    if len(registers) != expected:
        raise ValueError(f"{datatype} needs {expected} registers, got {len(registers)}")
    if datatype is DataType.BOOL:
        return bool(registers[0])
    for reg in registers:
        if not 0 <= reg <= 0xFFFF:
            raise ValueError(f"register value out of range: {reg}")
    words = [reg.to_bytes(2, "big") for reg in registers]
    # Undo the device layout to obtain a canonical big-endian buffer.
    buffer = _arrange(words, byte_order, word_order)
    return struct.unpack(">" + _FORMATS[datatype], buffer)[0]


def encode_value(
    value: int | float | bool,
    datatype: DataType,
    byte_order: ByteOrder = ByteOrder.BIG,
    word_order: ByteOrder = ByteOrder.BIG,
) -> list[int]:
    """Inverse of :func:`decode_registers`."""
    if datatype is DataType.BOOL:
        return [1 if value else 0]
    fmt = _FORMATS[datatype]
    if fmt in "hHiI":
        if isinstance(value, float):
            if not value.is_integer():
                raise ValueError(f"{datatype} cannot represent {value}")
            value = int(value)
    try:
        canonical = struct.pack(">" + fmt, value)
    except struct.error as exc:
        raise ValueError(f"{value!r} does not fit in {datatype}") from exc
    words = [canonical[i : i + 2] for i in range(0, len(canonical), 2)]
    # The transformation is its own inverse.
    device = _arrange(words, byte_order, word_order)
    return [int.from_bytes(device[i : i + 2], "big") for i in range(0, len(device), 2)]


def to_engineering(raw: int | float | bool, tag: TagConfig) -> int | float | bool:
    """Apply linear scaling. Booleans and unscaled integers keep their type."""
    if isinstance(raw, bool) or tag.datatype is DataType.BOOL:
        return bool(raw)
    if tag.scale == 1.0 and tag.offset == 0.0:
        return raw
    return raw * tag.scale + tag.offset


def to_raw(value: int | float | bool, tag: TagConfig) -> int | float | bool:
    """Reverse scaling for write-back; rounds for integer register types."""
    if tag.datatype is DataType.BOOL:
        return bool(value)
    raw = (float(value) - tag.offset) / tag.scale
    if tag.datatype in (DataType.FLOAT32, DataType.FLOAT64):
        return raw
    if not math.isfinite(raw):
        raise ValueError(f"cannot convert {value!r} to {tag.datatype}")
    return round(raw)
