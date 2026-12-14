import math
import struct

import pytest

from ipgw.codec import decode_registers, encode_value, register_count, to_engineering, to_raw
from ipgw.config import ByteOrder, DataType, TagConfig

BIG, LITTLE = ByteOrder.BIG, ByteOrder.LITTLE


@pytest.mark.parametrize(
    ("datatype", "count"),
    [
        (DataType.BOOL, 1),
        (DataType.INT16, 1),
        (DataType.UINT16, 1),
        (DataType.INT32, 2),
        (DataType.UINT32, 2),
        (DataType.FLOAT32, 2),
        (DataType.FLOAT64, 4),
    ],
)
def test_register_count(datatype, count):
    assert register_count(datatype) == count


def test_int16_sign_handling():
    assert decode_registers([0xFFFF], DataType.INT16) == -1
    assert decode_registers([0x8000], DataType.INT16) == -32768
    assert decode_registers([0xFFFF], DataType.UINT16) == 65535


def test_uint32_word_orders():
    # 0x12345678 -> ABCD = [0x1234, 0x5678]
    assert decode_registers([0x1234, 0x5678], DataType.UINT32) == 0x12345678
    # CDAB (word swap), common on many PLCs
    assert decode_registers([0x5678, 0x1234], DataType.UINT32, BIG, LITTLE) == 0x12345678
    # BADC (byte swap)
    assert decode_registers([0x3412, 0x7856], DataType.UINT32, LITTLE, BIG) == 0x12345678
    # DCBA (fully little endian)
    assert decode_registers([0x7856, 0x3412], DataType.UINT32, LITTLE, LITTLE) == 0x12345678


@pytest.mark.parametrize(
    ("byte_order", "word_order", "registers"),
    [
        (BIG, BIG, [0x41C8, 0x0000]),  # ABCD
        (BIG, LITTLE, [0x0000, 0x41C8]),  # CDAB
        (LITTLE, BIG, [0xC841, 0x0000]),  # BADC
        (LITTLE, LITTLE, [0x0000, 0xC841]),  # DCBA
    ],
)
def test_float32_layouts(byte_order, word_order, registers):
    assert decode_registers(registers, DataType.FLOAT32, byte_order, word_order) == 25.0
    assert encode_value(25.0, DataType.FLOAT32, byte_order, word_order) == registers


@pytest.mark.parametrize("byte_order", [BIG, LITTLE])
@pytest.mark.parametrize("word_order", [BIG, LITTLE])
@pytest.mark.parametrize(
    ("datatype", "value"),
    [
        (DataType.INT16, -1234),
        (DataType.UINT16, 54321),
        (DataType.INT32, -123456789),
        (DataType.UINT32, 4_000_000_000),
        (DataType.FLOAT64, math.pi),
        (DataType.BOOL, True),
    ],
)
def test_round_trip(datatype, value, byte_order, word_order):
    regs = encode_value(value, datatype, byte_order, word_order)
    assert all(0 <= r <= 0xFFFF for r in regs)
    assert decode_registers(regs, datatype, byte_order, word_order) == value


def test_float32_round_trip_precision():
    regs = encode_value(3.14159, DataType.FLOAT32)
    expected = struct.unpack(">f", struct.pack(">f", 3.14159))[0]
    assert decode_registers(regs, DataType.FLOAT32) == expected


def test_wrong_register_count_rejected():
    with pytest.raises(ValueError, match="needs 2 registers"):
        decode_registers([1], DataType.FLOAT32)


def test_out_of_range_register_rejected():
    with pytest.raises(ValueError, match="out of range"):
        decode_registers([70000], DataType.UINT16)


@pytest.mark.parametrize(
    ("value", "datatype"),
    [
        (70000, DataType.UINT16),
        (-1, DataType.UINT32),
        (40000, DataType.INT16),
        (1.5, DataType.INT16),
    ],
)
def test_encode_rejects_unrepresentable(value, datatype):
    with pytest.raises(ValueError):
        encode_value(value, datatype)


def test_scaling_round_trip():
    tag = TagConfig(name="t", address=0, datatype=DataType.INT16, scale=0.1, offset=-40)
    assert to_engineering(650, tag) == pytest.approx(25.0)
    assert to_raw(25.0, tag) == 650


def test_unscaled_integer_keeps_type():
    tag = TagConfig(name="t", address=0, datatype=DataType.UINT16)
    value = to_engineering(42, tag)
    assert value == 42
    assert isinstance(value, int)


def test_float_raw_is_not_rounded():
    tag = TagConfig(name="t", address=0, datatype=DataType.FLOAT32, scale=2.0)
    assert to_raw(5.0, tag) == 2.5


def test_bool_passthrough():
    tag = TagConfig(name="t", address=0, datatype=DataType.BOOL, register_type="coil")
    assert to_engineering(1, tag) is True
    assert to_raw(0, tag) is False
