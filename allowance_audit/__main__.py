"""CLI: python -m allowance_audit --chain eth --owner 0x... [--html report.html]"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from web3 import Web3

from .report import render_console, write_html
from .scanner import scan

# Public RPCs that need no key (best effort; use your own node for heavy scans).
CHAINS: dict[str, str] = {
    "eth": "https://eth.drpc.org",
    "bsc": "https://bsc.drpc.org",
    "polygon": "https://polygon.drpc.org",
    "arbitrum": "https://arbitrum.drpc.org",
}

# Free public RPCs limit eth_getLogs to ~100 blocks per call and often refuse old
# blocks, so by default only a recent window is scanned.
DEFAULT_WINDOW = 10_000

log = logging.getLogger("allowance_audit")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="allowance_audit",
                                description="Read-only audit of a wallet's ERC-20 allowances")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--demo", action="store_true", help="run against a local sandbox chain")
    src.add_argument("--chain", choices=sorted(CHAINS), help="public RPC preset")
    src.add_argument("--rpc", help="your own RPC URL")
    p.add_argument("--owner", help="wallet address to audit")
    p.add_argument("--from-block", type=int,
                   help=f"default: the last {DEFAULT_WINDOW:,} blocks (0 = full history)")
    p.add_argument("--to-block", type=int)
    p.add_argument("--chunk", type=int, default=10_000,
                   help="blocks per eth_getLogs request (shrinks automatically on errors)")
    p.add_argument("--html", type=Path, help="also write an HTML report")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)
    if not args.demo and not args.owner:
        p.error("--owner is required with --chain/--rpc")
    if args.owner and not Web3.is_address(args.owner):
        p.error(f"not an address: {args.owner}")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)s %(message)s")

    if args.demo:
        from .sandbox import Sandbox, build_demo  # needs solc + eth-tester only here

        sb = Sandbox()
        w3, owner = sb.w3, build_demo(sb)
    else:
        rpc = args.rpc or CHAINS[args.chain]
        w3 = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": 30}))
        if not w3.is_connected():
            log.error("Cannot connect to %s", rpc)
            return 1
        owner = Web3.to_checksum_address(args.owner)

    to_block = args.to_block if args.to_block is not None else w3.eth.block_number
    from_block = args.from_block
    if from_block is None:
        from_block = 0 if args.demo else max(0, to_block - DEFAULT_WINDOW)
    res = scan(w3, owner, from_block, to_block, args.chunk)
    print(render_console(res))
    if args.html:
        write_html(res, args.html)
    return 0 if res.complete else 2


if __name__ == "__main__":
    sys.exit(main())
