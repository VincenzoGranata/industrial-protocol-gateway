"""Southbound connector abstraction.

Each protocol implements :class:`Connector`. Connectors return *raw* values
(decoded to native numbers but not scaled); engineering conversion lives in
the poller so it behaves identically for every protocol.
"""

from __future__ import annotations

import abc
from collections.abc import Callable, Sequence
from typing import Any, ClassVar

from ipgw.config import DeviceConfig, TagConfig


class ConnectorError(RuntimeError):
    """Raised for communication failures that should trigger a reconnect."""


class Connector(abc.ABC):
    protocol: ClassVar[str]

    def __init__(self, device: DeviceConfig) -> None:
        self.device = device

    @property
    @abc.abstractmethod
    def connected(self) -> bool: ...

    @abc.abstractmethod
    async def connect(self) -> None: ...

    @abc.abstractmethod
    async def close(self) -> None: ...

    @abc.abstractmethod
    async def read(self, tags: Sequence[TagConfig]) -> dict[str, Any]:
        """Read ``tags`` and return raw values keyed by tag name."""

    @abc.abstractmethod
    async def write(self, tag: TagConfig, raw_value: Any) -> None: ...


ConnectorFactory = Callable[[DeviceConfig], Connector]
_REGISTRY: dict[str, ConnectorFactory] = {}


def register(protocol: str) -> Callable[[type[Connector]], type[Connector]]:
    def decorator(cls: type[Connector]) -> type[Connector]:
        cls.protocol = protocol
        _REGISTRY[protocol] = cls
        return cls

    return decorator


def create_connector(device: DeviceConfig) -> Connector:
    # Import lazily so the registry is populated without import cycles.
    from ipgw.connectors import modbus, opcua  # noqa: F401

    try:
        factory = _REGISTRY[device.protocol]
    except KeyError as exc:
        raise ValueError(f"no connector registered for protocol '{device.protocol}'") from exc
    return factory(device)


def registered_protocols() -> list[str]:
    from ipgw.connectors import modbus, opcua  # noqa: F401

    return sorted(_REGISTRY)
