"""Per-device polling with reconnect and exponential backoff."""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from typing import Any

from ipgw.codec import to_engineering, to_raw
from ipgw.config import BackoffConfig, DeviceConfig, TagConfig
from ipgw.connectors.base import Connector, ConnectorError
from ipgw.metrics import Metrics
from ipgw.model import Quality
from ipgw.tagstore import TagStore

log = logging.getLogger(__name__)

Sleep = Callable[[float], Awaitable[None]]


class Backoff:
    """Exponential backoff with optional full jitter.

    ``next()`` returns the delay to wait before the next attempt; ``reset()``
    is called after a successful cycle.
    """

    def __init__(
        self, config: BackoffConfig, jitter: bool = True, rng: random.Random | None = None
    ) -> None:
        self._config = config
        self._jitter = jitter
        self._rng = rng or random.Random()
        self.attempts = 0

    def next(self) -> float:
        cfg = self._config
        delay = min(cfg.maximum, cfg.initial * cfg.factor**self.attempts)
        self.attempts += 1
        if self._jitter:
            delay = self._rng.uniform(delay / 2, delay)
        return delay

    def reset(self) -> None:
        self.attempts = 0


class DevicePoller:
    """Owns one connector and keeps the tag store in sync with the device."""

    def __init__(
        self,
        device: DeviceConfig,
        connector: Connector,
        store: TagStore,
        metrics: Metrics,
        *,
        sleep: Sleep = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        backoff: Backoff | None = None,
    ) -> None:
        self.device = device
        self.connector = connector
        self.store = store
        self.metrics = metrics
        self._sleep = sleep
        self._clock = clock
        self.backoff = backoff or Backoff(device.backoff)
        self._lock = asyncio.Lock()
        self._labels = {"device": device.name}
        self._stopping = asyncio.Event()

    async def poll_once(self) -> bool:
        """Run a single cycle. Returns True on success."""
        started = self._clock()
        async with self._lock:
            try:
                if not self.connector.connected:
                    if self.backoff.attempts:
                        self.metrics.inc("ipgw_reconnects_total", labels=self._labels)
                    await asyncio.wait_for(self.connector.connect(), self.device.timeout)
                    log.info("connected to device %s", self.device.name)
                raw = await asyncio.wait_for(
                    self.connector.read(self.device.tags), self.device.timeout
                )
            except (ConnectorError, TimeoutError, OSError) as exc:
                log.warning("poll of %s failed: %s", self.device.name, exc)
                await self._on_failure()
                return False
        self.metrics.set("ipgw_device_connected", 1, self._labels)
        self.metrics.inc("ipgw_polls_total", labels=self._labels)
        self.metrics.set("ipgw_poll_duration_seconds", self._clock() - started, self._labels)
        self._apply(raw)
        self.backoff.reset()
        return True

    def _apply(self, raw: dict[str, Any]) -> None:
        for tag in self.device.tags:
            if tag.name not in raw:
                self.store.update(tag.name, None, Quality.BAD)
                continue
            if self.store.update(tag.name, to_engineering(raw[tag.name], tag), Quality.GOOD):
                self.metrics.inc("ipgw_tag_changes_total", labels=self._labels)

    async def _on_failure(self) -> None:
        self.metrics.inc("ipgw_poll_errors_total", labels=self._labels)
        self.metrics.set("ipgw_device_connected", 0, self._labels)
        self.store.mark_device(self.device.name, Quality.BAD)
        try:
            await self.connector.close()
        except Exception:  # pragma: no cover - closing a dead link must not raise
            log.debug("error while closing %s", self.device.name, exc_info=True)

    async def write(self, tag: TagConfig, value: Any) -> None:
        raw = to_raw(value, tag)
        async with self._lock:
            if not self.connector.connected:
                raise ConnectorError(f"device {self.device.name} is not connected")
            await asyncio.wait_for(self.connector.write(tag, raw), self.device.timeout)

    async def run(self) -> None:
        """Poll forever at ``poll_interval``, backing off while the device is down."""
        interval = self.device.poll_interval
        while not self._stopping.is_set():
            started = self._clock()
            ok = await self.poll_once()
            if ok:
                delay = max(0.0, interval - (self._clock() - started))
            else:
                delay = self.backoff.next()
                log.info("retrying %s in %.1fs", self.device.name, delay)
            await self._sleep(delay)

    async def stop(self) -> None:
        self._stopping.set()
        await self.connector.close()
