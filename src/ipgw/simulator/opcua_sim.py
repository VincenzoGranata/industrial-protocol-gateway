"""OPC UA server exposing a few changing process variables.

Nodes live in namespace ``urn:ipgw:simulator`` (index 2) with string node ids::

    ns=2;s=Oven.Temperature   Double, degC
    ns=2;s=Oven.Setpoint      Double, degC (writable)
    ns=2;s=Oven.HeaterOn      Boolean
    ns=2;s=Oven.CycleCount    UInt32
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import math
import time

from asyncua import Server, ua

log = logging.getLogger(__name__)

NAMESPACE_URI = "urn:ipgw:simulator"


class OpcUaSimulator:
    def __init__(self, endpoint: str = "opc.tcp://0.0.0.0:4840/ipgw/", period: float = 0.5):
        self.endpoint = endpoint
        self.period = period
        self.server = Server()
        self._nodes: dict[str, object] = {}

    async def initialise(self) -> None:
        await self.server.init()
        self.server.set_endpoint(self.endpoint)
        self.server.set_server_name("ipgw OPC UA simulator")
        self.server.set_security_policy([ua.SecurityPolicyType.NoSecurity])
        idx = await self.server.register_namespace(NAMESPACE_URI)
        oven = await self.server.nodes.objects.add_object(ua.NodeId("Oven", idx), "Oven")

        async def var(name: str, value: object, vtype: ua.VariantType):
            node = await oven.add_variable(
                ua.NodeId(f"Oven.{name}", idx), name, ua.Variant(value, vtype)
            )
            self._nodes[name] = node
            return node

        await var("Temperature", 20.0, ua.VariantType.Double)
        setpoint = await var("Setpoint", 180.0, ua.VariantType.Double)
        await setpoint.set_writable()
        await var("HeaterOn", False, ua.VariantType.Boolean)
        await var("CycleCount", 0, ua.VariantType.UInt32)

    async def _update_loop(self) -> None:
        temperature = 20.0
        cycles = 0
        started = time.monotonic()
        while True:
            setpoint = await self._nodes["Setpoint"].read_value()  # type: ignore[attr-defined]
            heater = temperature < setpoint
            temperature += (2.5 if heater else -1.5) * self.period
            temperature += 0.3 * math.sin(time.monotonic() - started)
            if not heater and abs(temperature - setpoint) < 2:
                cycles += 1
            await self._nodes["Temperature"].write_value(  # type: ignore[attr-defined]
                ua.Variant(round(temperature, 2), ua.VariantType.Double)
            )
            await self._nodes["HeaterOn"].write_value(  # type: ignore[attr-defined]
                ua.Variant(heater, ua.VariantType.Boolean)
            )
            await self._nodes["CycleCount"].write_value(  # type: ignore[attr-defined]
                ua.Variant(cycles, ua.VariantType.UInt32)
            )
            await asyncio.sleep(self.period)

    async def serve(self) -> None:
        await self.initialise()
        async with self.server:
            await self._update_loop()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="OPC UA device simulator")
    parser.add_argument("--endpoint", default="opc.tcp://0.0.0.0:4840/ipgw/")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("asyncua").setLevel(logging.WARNING)
    log.info("OPC UA simulator listening on %s", args.endpoint)
    asyncio.run(OpcUaSimulator(args.endpoint).serve())
