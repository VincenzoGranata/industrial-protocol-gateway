# industrial-protocol-gateway

[![CI](https://github.com/VincenzoGranata/industrial-protocol-gateway/actions/workflows/ci.yml/badge.svg)](https://github.com/VincenzoGranata/industrial-protocol-gateway/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)
![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-261230)

An asyncio IT/OT bridge. It polls field devices over **Modbus TCP** and **OPC UA**,
turns raw registers and nodes into typed, scaled tags described in a YAML tag map,
and publishes changes northbound to **MQTT** and a **REST API**.

The goal is a small gateway that is easy to reason about: one configuration file,
one process, no database, and behaviour that is covered by tests down to the
byte-order level.

## Features

- **Southbound connectors** behind a common `Connector` interface (adapter + factory
  registry): Modbus TCP via `pymodbus`, OPC UA via `asyncua`.
- **Typed tag map**: `bool`, `int16`, `uint16`, `int32`, `uint32`, `float32`, `float64`,
  configurable byte and word order (ABCD, CDAB, BADC, DCBA), linear scaling
  (`raw * scale + offset`), engineering units and per-tag deadband.
- **Read planning**: contiguous Modbus registers are merged into block reads.
- **Per-device scheduler** with poll interval, request timeout, exponential backoff
  with jitter and automatic reconnect.
- **Quality flags**: `GOOD`, `BAD` (communication failure, last value kept),
  `STALE` (no fresh sample within `stale_after`), `UNKNOWN` (never read).
- **MQTT publisher** using a Sparkplug-style topic namespace with JSON payloads,
  birth messages and a retained death certificate as last will.
- **REST API** for current values, tag metadata and write-back restricted to an
  explicit allowlist.
- **Prometheus metrics** at `/metrics` (polls, errors, reconnects, latency, writes).
- **Device simulators** for Modbus and OPC UA with values that change over time and
  react to writes.
- Strict configuration validation with clear error messages (`ipgw validate`).

## Architecture

```mermaid
flowchart LR
    subgraph Field
        PLC[Modbus TCP device]
        UA[OPC UA server]
    end

    subgraph Gateway
        direction LR
        MB[ModbusConnector]
        OC[OpcUaConnector]
        SCH[DevicePoller<br/>interval / timeout / backoff]
        COD[Codec<br/>byte & word order, scaling]
        TS[(TagStore<br/>deadband, quality)]
        MQ[MqttPublisher]
        API[REST API]
        MET[Metrics]
    end

    PLC <--> MB
    UA <--> OC
    MB --> SCH
    OC --> SCH
    SCH --> COD --> TS
    TS --> MQ --> BROKER[(MQTT broker)]
    TS --> API --> CLIENTS[HMI / MES / scripts]
    API -- write-back --> SCH
    SCH --> MET
    API -- /metrics --> PROM[Prometheus]
```

Each enabled device gets its own `DevicePoller` task. A poll cycle connects if needed,
reads all tags, converts raw values to engineering units and hands them to the
`TagStore`. The store only notifies subscribers when a value leaves its deadband or
the quality changes, so northbound traffic stays proportional to real process
activity. A watchdog flags tags as `STALE` when samples stop arriving.

## Tag map example

```yaml
devices:
  - name: skid-01
    protocol: modbus
    host: 192.168.10.20
    port: 502
    unit_id: 1
    poll_interval: 1.0      # seconds
    timeout: 2.0
    stale_after: 5.0        # default: 3 x poll_interval
    backoff: { initial: 1.0, maximum: 30.0, factor: 2.0 }
    tags:
      - name: tank.temperature
        address: 1
        datatype: int16
        scale: 0.1          # raw 215 -> 21.5
        unit: degC
        deadband: 0.2
      - name: line.flow
        address: 6
        datatype: float32
        word_order: little  # CDAB layout
        unit: m3/h
      - name: pump.running
        address: 0
        register_type: coil # holding | input | coil | discrete
        datatype: bool

  - name: oven-01
    protocol: opcua
    endpoint: opc.tcp://192.168.10.30:4840/
    tags:
      - name: oven.setpoint
        node_id: "ns=2;s=Oven.Setpoint"
        datatype: float64
        unit: degC

mqtt:
  host: broker.local
  group_id: plant
  edge_node_id: gateway-01

api:
  port: 8080
  write_allowlist: [pump.running, oven.setpoint]
```

A complete example wired to the simulators lives in
[`config/gateway.yaml`](config/gateway.yaml).

## Quickstart

### Docker Compose

```bash
docker compose up --build
curl http://localhost:8080/tags
mosquitto_sub -h localhost -t 'spBv1.0/#' -v
```

This starts the gateway, both simulators and a Mosquitto broker.

### Local

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

ipgw-sim modbus --host 127.0.0.1 --port 5020 &
ipgw-sim opcua --endpoint opc.tcp://127.0.0.1:4840/ipgw/ &

ipgw validate -c config/gateway.yaml
ipgw run -c config/gateway.yaml
```

Without a broker the MQTT publisher keeps retrying in the background; set
`mqtt.enabled: false` to turn it off.

## MQTT topics

| Topic | Retained | Content |
| --- | --- | --- |
| `spBv1.0/<group>/NBIRTH/<edge>` | yes | Gateway online |
| `spBv1.0/<group>/NDEATH/<edge>` | yes | Last will, gateway offline |
| `spBv1.0/<group>/DBIRTH/<edge>/<device>` | config | Full snapshot of a device on connect |
| `spBv1.0/<group>/DDATA/<edge>/<device>` | config | Changed tags only |

```json
{
  "timestamp": 1735689600000,
  "seq": 12,
  "metrics": [
    {"name": "tank.temperature", "value": 21.5, "quality": "GOOD", "unit": "degC", "timestamp": 1735689599950}
  ]
}
```

## REST API

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/health` | Liveness and version |
| `GET` | `/devices` | Devices, connection state and quality summary |
| `GET` | `/tags?device=<name>` | Current value, quality and timestamp of every tag |
| `GET` | `/tags/{name}` | Current value of a single tag |
| `GET` | `/tags/{name}/meta` | Tag configuration (address, type, scaling, writable) |
| `PUT` | `/tags/{name}` | Write `{"value": ...}` in engineering units; allowlisted tags only |
| `GET` | `/metrics` | Prometheus text exposition |

Write-back reverses the scaling, encodes the value with the tag's byte and word order
and reads the device again so the response of the next `GET` reflects the new state.
Tags outside `api.write_allowlist` return `403`; the allowlist itself is validated at
startup and cannot contain input registers or discrete inputs. Interactive docs are
available at `/docs`.

## Testing

```bash
pytest                  # full suite
pytest -m integration   # only tests that start the in-process Modbus simulator
ruff check . && ruff format --check .
```

The suite covers register decoding for every data type and byte/word order,
scaling and its inverse, tag map validation, deadband and staleness logic, backoff
and reconnect behaviour of the scheduler (with a fake connector and clock), the REST
API, and an end-to-end poll and write-back against the Modbus simulator.

## Project layout

```
src/ipgw/
  config.py         tag map schema and validation
  codec.py          register <-> value conversion, scaling
  tagstore.py       process image, deadband, quality, subscriptions
  scheduler.py      per-device polling, backoff, write-back
  connectors/       Connector base + factory, Modbus and OPC UA adapters
  publishers/mqtt.py
  api.py            FastAPI application
  metrics.py        Prometheus text format
  gateway.py        runtime wiring
  simulator/        Modbus and OPC UA simulators
```

## Roadmap

- MQTT command topics (`DCMD`) for write-back, with the same allowlist
- Sparkplug B protobuf payloads as an option alongside JSON
- OPC UA subscriptions instead of polling, plus security policies and certificates
- Modbus RTU over serial
- Store-and-forward buffer for broker outages
- Hot reload of the tag map

## License

[MIT](LICENSE) (c) 2025 Vincenzo Granata
