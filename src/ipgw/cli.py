"""Command line entry point: ``ipgw run`` and ``ipgw validate``."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import sys

from pydantic import ValidationError

from ipgw import __version__
from ipgw.config import load_config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ipgw", description="Industrial protocol gateway")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--log-level", default="INFO")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (("run", "start the gateway"), ("validate", "check a configuration")):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("-c", "--config", default="config/gateway.yaml")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=args.log_level.upper(), format="%(asctime)s %(levelname)-7s %(name)s: %(message)s"
    )
    logging.getLogger("asyncua").setLevel(logging.WARNING)
    if sys.platform == "win32":
        # The MQTT client relies on add_reader(), which the Proactor loop lacks.
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    try:
        config = load_config(args.config)
    except (OSError, ValidationError) as exc:
        print(f"invalid configuration: {exc}", file=sys.stderr)
        return 2

    if args.command == "validate":
        tags = sum(len(d.tags) for d in config.devices)
        print(f"ok: {len(config.devices)} device(s), {tags} tag(s)")
        return 0

    from ipgw.gateway import Gateway

    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(Gateway(config).run())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
