"""Wires configuration, pollers, publishers and the API together."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

import uvicorn

from ipgw.api import create_app
from ipgw.config import GatewayConfig
from ipgw.connectors.base import create_connector
from ipgw.metrics import default_metrics
from ipgw.publishers.mqtt import MqttPublisher
from ipgw.scheduler import DevicePoller
from ipgw.tagstore import TagStore

log = logging.getLogger(__name__)

STALE_CHECK_INTERVAL = 1.0


class Gateway:
    def __init__(self, config: GatewayConfig) -> None:
        self.config = config
        self.metrics = default_metrics()
        enabled = [d for d in config.devices if d.enabled]
        self.store = TagStore(enabled)
        self.pollers = {
            d.name: DevicePoller(d, create_connector(d), self.store, self.metrics) for d in enabled
        }

    async def write(self, tag_name: str, value: Any) -> None:
        meta = self.store.metadata(tag_name)
        if meta is None:
            raise ValueError(f"unknown tag '{tag_name}'")
        device, tag = meta
        await self.pollers[device.name].write(tag, value)
        # Read back immediately so clients see the effect without waiting a cycle.
        await self.pollers[device.name].poll_once()

    async def _stale_watchdog(self) -> None:
        while True:
            await asyncio.sleep(STALE_CHECK_INTERVAL)
            self.store.mark_stale()

    async def run(self) -> None:
        tasks = [asyncio.create_task(p.run(), name=f"poll:{n}") for n, p in self.pollers.items()]
        tasks.append(asyncio.create_task(self._stale_watchdog(), name="stale-watchdog"))
        if self.config.mqtt.enabled:
            publisher = MqttPublisher(self.config.mqtt, self.store, self.metrics)
            tasks.append(asyncio.create_task(publisher.run(), name="mqtt"))
        server: uvicorn.Server | None = None
        if self.config.api.enabled:
            app = create_app(self.config, self.store, self.metrics, writer=self)
            server = uvicorn.Server(
                uvicorn.Config(
                    app, host=self.config.api.host, port=self.config.api.port, log_level="warning"
                )
            )
            tasks.append(asyncio.create_task(server.serve(), name="api"))
        log.info("gateway started with %d device(s)", len(self.pollers))
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            for poller in self.pollers.values():
                with contextlib.suppress(Exception):
                    await poller.stop()
            await asyncio.gather(*tasks, return_exceptions=True)
