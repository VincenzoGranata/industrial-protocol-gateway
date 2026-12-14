"""``ipgw-sim modbus|opcua [options]``"""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] not in ("modbus", "opcua"):
        print("usage: ipgw-sim {modbus,opcua} [options]", file=sys.stderr)
        raise SystemExit(2)
    kind, rest = args[0], args[1:]
    if kind == "modbus":
        from ipgw.simulator.modbus_sim import main as run
    else:
        from ipgw.simulator.opcua_sim import main as run
    run(rest)


if __name__ == "__main__":
    main()
