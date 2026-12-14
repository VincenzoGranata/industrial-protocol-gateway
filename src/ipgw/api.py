"""REST API: current values, tag metadata, write-back and metrics."""

from __future__ import annotations

from typing import Any, Protocol

from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from ipgw import __version__
from ipgw.config import GatewayConfig
from ipgw.connectors.base import ConnectorError
from ipgw.metrics import Metrics
from ipgw.tagstore import TagStore


class TagWriter(Protocol):
    async def write(self, tag_name: str, value: Any) -> None: ...


class WriteRequest(BaseModel):
    value: float | int | bool


def create_app(
    config: GatewayConfig, store: TagStore, metrics: Metrics, writer: TagWriter | None = None
) -> FastAPI:
    app = FastAPI(title="industrial-protocol-gateway", version=__version__)
    allowlist = set(config.api.write_allowlist)

    def _require_tag(name: str) -> None:
        if store.metadata(name) is None:
            raise HTTPException(status_code=404, detail=f"unknown tag '{name}'")

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "version": __version__}

    @app.get("/devices")
    async def devices() -> list[dict[str, Any]]:
        values = store.all()
        result = []
        for device in config.devices:
            qualities = [str(v.quality) for v in values if v.device == device.name]
            result.append(
                {
                    "name": device.name,
                    "protocol": device.protocol,
                    "enabled": device.enabled,
                    "poll_interval": device.poll_interval,
                    "tags": len(device.tags),
                    "connected": metrics.value("ipgw_device_connected", {"device": device.name})
                    == 1,
                    "quality": {q: qualities.count(q) for q in sorted(set(qualities))},
                }
            )
        return result

    @app.get("/tags")
    async def tags(device: str | None = None) -> list[dict[str, Any]]:
        return [v.as_dict() for v in store.all() if device is None or v.device == device]

    @app.get("/tags/{name}")
    async def tag(name: str) -> dict[str, Any]:
        _require_tag(name)
        value = store.get(name)
        assert value is not None
        return value.as_dict()

    @app.get("/tags/{name}/meta")
    async def tag_meta(name: str) -> dict[str, Any]:
        _require_tag(name)
        meta = store.metadata(name)
        assert meta is not None
        device, tag_cfg = meta
        data = tag_cfg.model_dump(mode="json", exclude_none=True)
        data["device"] = device.name
        data["protocol"] = device.protocol
        data["writable"] = name in allowlist
        return data

    @app.put("/tags/{name}")
    async def write_tag(name: str, request: WriteRequest) -> dict[str, Any]:
        _require_tag(name)
        if name not in allowlist:
            metrics.inc("ipgw_writes_total", labels={"result": "forbidden"})
            raise HTTPException(status_code=403, detail=f"tag '{name}' is not writable")
        if writer is None:
            raise HTTPException(status_code=503, detail="write-back is not available")
        try:
            await writer.write(name, request.value)
        except ValueError as exc:
            metrics.inc("ipgw_writes_total", labels={"result": "invalid"})
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except (ConnectorError, TimeoutError) as exc:
            metrics.inc("ipgw_writes_total", labels={"result": "error"})
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        metrics.inc("ipgw_writes_total", labels={"result": "ok"})
        return {"name": name, "value": request.value, "status": "written"}

    @app.get("/metrics", response_class=PlainTextResponse)
    async def prometheus() -> str:
        return metrics.render()

    return app
