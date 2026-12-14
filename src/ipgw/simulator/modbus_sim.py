"""Modbus TCP server that emulates a small process skid.

Register layout (holding registers unless noted):

====== ========== ======== ===========================================
Addr   Type       Order    Meaning
====== ========== ======== ===========================================
0      uint16              Pump speed setpoint, rpm (writable)
1      int16      x0.1     Tank temperature, degC
2-3    float32    ABCD     Line pressure, bar
4-5    uint32     CDAB     Produced pieces counter
6-7    float32    CDAB     Flow rate, m3/h
0 (IR) uint16              Motor current, x0.01 A (input register)
0 (CO) bool                Pump running (coil, writable)
====== ========== ======== ===========================================
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import math
import time

from pymodbus.server import ModbusTcpServer
from pymodbus.simulator import DataType as SimType
from pymodbus.simulator import SimData, SimDevice

from ipgw.codec import encode_value
from ipgw.config import ByteOrder, DataType

log = logging.getLogger(__name__)

UNIT_ID = 1
FC_COILS, FC_HOLDING, FC_INPUT = 1, 3, 4


def build_server(host: str = "127.0.0.1", port: int = 5020) -> ModbusTcpServer:
    def regs() -> list[SimData]:
        return [SimData(0, count=64, values=0, datatype=SimType.REGISTERS)]

    def bits() -> list[SimData]:
        return [SimData(0, count=16, values=False, datatype=SimType.BITS)]

    device = SimDevice(UNIT_ID, simdata=(bits(), bits(), regs(), regs()))
    return ModbusTcpServer(device, address=(host, port))


class ModbusSimulator:
    def __init__(self, host: str = "127.0.0.1", port: int = 5020, period: float = 0.5):
        self.host = host
        self.port = port
        self.period = period
        self._server: ModbusTcpServer | None = None
        self.counter = 0
        self._started = time.monotonic()

    @property
    def server(self) -> ModbusTcpServer:
        # pymodbus binds the server to the running loop, so build it lazily.
        if self._server is None:
            self._server = build_server(self.host, self.port)
        return self._server

    async def initialise(self) -> None:
        await self.server.async_setValues(UNIT_ID, FC_HOLDING, 0, [1450])
        await self.server.async_setValues(UNIT_ID, FC_COILS, 0, [True])

    async def step(self) -> None:
        t = time.monotonic() - self._started
        speed = (await self.server.async_getValues(UNIT_ID, FC_HOLDING, 0, 1))[0]
        running = bool((await self.server.async_getValues(UNIT_ID, FC_COILS, 0, 1))[0])
        load = speed / 1500 if running else 0.0
        temperature = 21.5 + 4.0 * math.sin(t / 30) + 6.0 * load
        pressure = 2.0 + 3.5 * load + 0.05 * math.sin(t * 1.7)
        flow = 12.0 * load + 0.2 * math.sin(t / 3)
        if running:
            self.counter = (self.counter + 1) & 0xFFFFFFFF
        current = int((8.2 * load + 0.1 * math.sin(t)) * 100) if running else 0

        hr = [
            *encode_value(round(temperature * 10), DataType.INT16),
            *encode_value(pressure, DataType.FLOAT32),
            *encode_value(self.counter, DataType.UINT32, word_order=ByteOrder.LITTLE),
            *encode_value(flow, DataType.FLOAT32, word_order=ByteOrder.LITTLE),
        ]
        await self.server.async_setValues(UNIT_ID, FC_HOLDING, 1, hr)
        await self.server.async_setValues(UNIT_ID, FC_INPUT, 0, [max(0, current)])

    async def _update_loop(self) -> None:
        while True:
            await self.step()
            await asyncio.sleep(self.period)

    async def serve(self) -> None:
        await self.initialise()
        await self.step()
        updater = asyncio.create_task(self._update_loop())
        try:
            await self.server.serve_forever()
        finally:
            updater.cancel()

    async def shutdown(self) -> None:
        if self._server is not None:
            await self._server.shutdown()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Modbus TCP device simulator")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=5020)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    log.info("Modbus simulator listening on %s:%d", args.host, args.port)
    asyncio.run(ModbusSimulator(args.host, args.port).serve())
