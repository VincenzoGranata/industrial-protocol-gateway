"""Minimal Prometheus text exposition without external dependencies."""

from __future__ import annotations

import threading
from collections import defaultdict

Labels = tuple[tuple[str, str], ...]


def _labels(labels: dict[str, str] | None) -> Labels:
    return tuple(sorted((labels or {}).items()))


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


class Metrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._help: dict[str, tuple[str, str]] = {}
        self._values: dict[str, dict[Labels, float]] = defaultdict(dict)

    def describe(self, name: str, kind: str, help_text: str) -> None:
        self._help[name] = (kind, help_text)

    def inc(self, name: str, amount: float = 1.0, labels: dict[str, str] | None = None) -> None:
        key = _labels(labels)
        with self._lock:
            series = self._values[name]
            series[key] = series.get(key, 0.0) + amount

    def set(self, name: str, value: float, labels: dict[str, str] | None = None) -> None:
        with self._lock:
            self._values[name][_labels(labels)] = value

    def value(self, name: str, labels: dict[str, str] | None = None) -> float:
        return self._values.get(name, {}).get(_labels(labels), 0.0)

    def render(self) -> str:
        lines: list[str] = []
        with self._lock:
            for name in sorted(set(self._help) | set(self._values)):
                if name in self._help:
                    kind, help_text = self._help[name]
                    lines.append(f"# HELP {name} {help_text}")
                    lines.append(f"# TYPE {name} {kind}")
                for labels, value in sorted(self._values.get(name, {}).items()):
                    rendered = ",".join(f'{k}="{_escape(v)}"' for k, v in labels)
                    suffix = f"{{{rendered}}}" if rendered else ""
                    lines.append(f"{name}{suffix} {value:g}")
        return "\n".join(lines) + "\n"


def default_metrics() -> Metrics:
    m = Metrics()
    m.describe("ipgw_polls_total", "counter", "Completed poll cycles per device.")
    m.describe("ipgw_poll_errors_total", "counter", "Failed poll cycles per device.")
    m.describe("ipgw_poll_duration_seconds", "gauge", "Duration of the last poll cycle.")
    m.describe("ipgw_device_connected", "gauge", "1 if the device connection is up.")
    m.describe("ipgw_reconnects_total", "counter", "Connection attempts after a failure.")
    m.describe("ipgw_tag_changes_total", "counter", "Tag updates that passed the deadband.")
    m.describe("ipgw_mqtt_messages_total", "counter", "Messages published to MQTT.")
    m.describe("ipgw_writes_total", "counter", "Write requests by result.")
    return m
