"""MQTT northbound publisher with a Sparkplug-style topic namespace.

Topics follow the Sparkplug B layout so existing tooling can route them, but
payloads are plain JSON rather than protobuf to keep consumers simple::

    spBv1.0/<group>/NBIRTH/<edge_node>
    spBv1.0/<group>/NDEATH/<edge_node>            (last will)
    spBv1.0/<group>/DBIRTH/<edge_node>/<device>
    spBv1.0/<group>/DDATA/<edge_node>/<device>
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import time
from collections import defaultdict
from typing import Any

import aiomqtt

from ipgw.config import MqttConfig
from ipgw.metrics import Metrics
from ipgw.model import TagValue
from ipgw.tagstore import TagStore

log = logging.getLogger(__name__)

NAMESPACE = "spBv1.0"


def build_topic(cfg: MqttConfig, message_type: str, device: str | None = None) -> str:
    parts = [NAMESPACE, cfg.group_id, message_type, cfg.edge_node_id]
    if device:
        parts.append(device)
    return "/".join(parts)


def build_payload(values: list[TagValue], seq: int, now: float | None = None) -> dict[str, Any]:
    return {
        "timestamp": int((now if now is not None else time.time()) * 1000),
        "seq": seq,
        "metrics": [
            {
                "name": v.name,
                "value": v.value,
                "quality": str(v.quality),
                "unit": v.unit,
                "timestamp": int(v.timestamp * 1000),
            }
            for v in values
        ],
    }


class MqttPublisher:
    def __init__(self, cfg: MqttConfig, store: TagStore, metrics: Metrics) -> None:
        self.cfg = cfg
        self.store = store
        self.metrics = metrics
        self._seq = itertools.count()

    def _next_seq(self) -> int:
        # Sparkplug sequence numbers wrap at 256.
        return next(self._seq) % 256

    async def _send(self, client: aiomqtt.Client, topic: str, values: list[TagValue]) -> None:
        payload = json.dumps(build_payload(values, self._next_seq()))
        await client.publish(topic, payload, qos=self.cfg.qos, retain=self.cfg.retain)
        self.metrics.inc("ipgw_mqtt_messages_total")

    async def _birth(self, client: aiomqtt.Client) -> None:
        await client.publish(
            build_topic(self.cfg, "NBIRTH"),
            json.dumps({"timestamp": int(time.time() * 1000), "seq": self._next_seq()}),
            qos=self.cfg.qos,
            retain=True,
        )
        by_device: dict[str, list[TagValue]] = defaultdict(list)
        for value in self.store.all():
            by_device[value.device].append(value)
        for device, values in by_device.items():
            await self._send(client, build_topic(self.cfg, "DBIRTH", device), values)

    async def run(self) -> None:
        will = aiomqtt.Will(build_topic(self.cfg, "NDEATH"), b"{}", qos=1, retain=True)
        queue = self.store.subscribe()
        try:
            while True:
                try:
                    async with aiomqtt.Client(
                        self.cfg.host,
                        port=self.cfg.port,
                        username=self.cfg.username,
                        password=self.cfg.password,
                        identifier=self.cfg.client_id,
                        will=will,
                    ) as client:
                        log.info("connected to MQTT broker %s:%s", self.cfg.host, self.cfg.port)
                        await self._birth(client)
                        while True:
                            batch = [await queue.get()]
                            while not queue.empty():
                                batch.append(queue.get_nowait())
                            by_device: dict[str, list[TagValue]] = defaultdict(list)
                            for value in batch:
                                by_device[value.device].append(value)
                            for device, values in by_device.items():
                                topic = build_topic(self.cfg, "DDATA", device)
                                await self._send(client, topic, values)
                except aiomqtt.MqttError as exc:
                    log.warning("MQTT connection lost: %s; reconnecting in 5s", exc)
                    await asyncio.sleep(5)
        finally:
            self.store.unsubscribe(queue)
