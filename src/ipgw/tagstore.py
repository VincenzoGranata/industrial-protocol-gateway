"""In-memory process image with deadband filtering and change fan-out."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Callable, Iterable
from typing import Any

from ipgw.config import DeviceConfig, TagConfig
from ipgw.model import Quality, TagValue


def exceeds_deadband(previous: Any, current: Any, deadband: float) -> bool:
    """True when ``current`` differs enough from ``previous`` to be reported."""
    if previous is None or current is None:
        return previous is not current
    if isinstance(current, bool) or isinstance(previous, bool):
        return previous != current
    if isinstance(current, int | float) and isinstance(previous, int | float):
        if deadband <= 0:
            return current != previous
        return abs(current - previous) > deadband
    return previous != current


class TagStore:
    """Holds the latest value of every tag and notifies subscribers on change.

    A change is published when the value moves outside the tag deadband or the
    quality flips. Subscribers receive :class:`TagValue` snapshots through
    bounded queues; slow consumers lose the oldest updates instead of blocking
    the polling loop.
    """

    def __init__(self, devices: Iterable[DeviceConfig], clock: Callable[[], float] = time.time):
        self._clock = clock
        self._meta: dict[str, tuple[DeviceConfig, TagConfig]] = {}
        self._values: dict[str, TagValue] = {}
        self._subscribers: set[asyncio.Queue[TagValue]] = set()
        for device in devices:
            for tag in device.tags:
                self._meta[tag.name] = (device, tag)
                self._values[tag.name] = TagValue(
                    name=tag.name, device=device.name, unit=tag.unit, timestamp=clock()
                )

    # -- queries -----------------------------------------------------------
    def get(self, name: str) -> TagValue | None:
        value = self._values.get(name)
        return None if value is None else _copy(value)

    def all(self) -> list[TagValue]:
        return [_copy(v) for v in self._values.values()]

    def metadata(self, name: str) -> tuple[DeviceConfig, TagConfig] | None:
        return self._meta.get(name)

    def tag_names(self) -> list[str]:
        return list(self._meta)

    # -- updates -----------------------------------------------------------
    def update(self, name: str, value: Any, quality: Quality = Quality.GOOD) -> bool:
        """Record a sample. Returns True if subscribers were notified."""
        current = self._values[name]
        _, tag = self._meta[name]
        now = self._clock()
        changed = current.quality is not quality or (
            quality is Quality.GOOD and exceeds_deadband(current.value, value, tag.deadband)
        )
        if quality is Quality.GOOD:
            # Refresh the timestamp on every good sample so staleness detection
            # reflects communication health, not process activity.
            current.timestamp = now
            if changed:
                current.value = value
        elif changed:
            current.timestamp = now
        current.quality = quality
        if changed:
            self._publish(current)
        return changed

    def mark_device(self, device: str, quality: Quality) -> int:
        """Set the quality of every tag of ``device``; returns the number changed."""
        return sum(
            self.update(name, self._values[name].value, quality)
            for name, (dev, _) in self._meta.items()
            if dev.name == device and self._values[name].quality is not quality
        )

    def mark_stale(self) -> int:
        """Flag GOOD tags whose last good sample is older than ``stale_after``."""
        now = self._clock()
        count = 0
        for name, (device, _) in self._meta.items():
            value = self._values[name]
            if (
                value.quality is Quality.GOOD
                and now - value.timestamp > device.effective_stale_after
            ):
                value.quality = Quality.STALE
                value.timestamp = now
                self._publish(value)
                count += 1
        return count

    # -- subscriptions -----------------------------------------------------
    def subscribe(self, maxsize: int = 1000) -> asyncio.Queue[TagValue]:
        queue: asyncio.Queue[TagValue] = asyncio.Queue(maxsize=maxsize)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[TagValue]) -> None:
        self._subscribers.discard(queue)

    def _publish(self, value: TagValue) -> None:
        snapshot = _copy(value)
        for queue in self._subscribers:
            if queue.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            queue.put_nowait(snapshot)


def _copy(value: TagValue) -> TagValue:
    return TagValue(
        name=value.name,
        device=value.device,
        value=value.value,
        quality=value.quality,
        timestamp=value.timestamp,
        unit=value.unit,
    )
