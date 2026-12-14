"""Runtime value model shared by connectors, the tag store and publishers."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Quality(StrEnum):
    GOOD = "GOOD"
    BAD = "BAD"
    STALE = "STALE"
    UNKNOWN = "UNKNOWN"


@dataclass(slots=True)
class TagValue:
    name: str
    device: str
    value: Any = None
    quality: Quality = Quality.UNKNOWN
    timestamp: float = field(default_factory=time.time)
    unit: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "device": self.device,
            "value": self.value,
            "quality": str(self.quality),
            "timestamp": self.timestamp,
            "unit": self.unit,
        }
