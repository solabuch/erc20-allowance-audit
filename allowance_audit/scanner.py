"""Find the ERC-20 allowances a wallet has granted and rate how risky each one is.

Read-only: the scanner only reads logs and calls view functions. It never signs
anything and never needs a private key.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Any

from web3 import Web3

log = logging.getLogger(__name__)

# keccak256("Approval(address,address,uint256)")
APPROVAL_TOPIC = "0x8c5be1e5ebec7d5bd14f71427d1e84f3dd0314c0f7b2291e5b200ac8c7c3b925"
# Anything at or above 2**255 is treated as unlimited: a max approval that has been
# partly used is no longer exactly 2**256-1, but it is still effectively unlimited.
UNLIMITED_THRESHOLD = 2**255
MIN_CHUNK = 100  # e.g. free public RPCs allow only 100 blocks per eth_getLogs
MAX_RETRIES = 5  # on HTTP 429, with exponential backoff (2, 4, 8... seconds)

ERC20_ABI: list[dict[str, Any]] = [
    {"name": "allowance", "type": "function", "stateMutability": "view",
     "inputs": [{"name": "owner", "type": "address"}, {"name": "spender", "type": "address"}],
     "outputs": [{"type": "uint256"}]},
    {"name": "symbol", "type": "function", "stateMutability": "view",
     "inputs": [], "outputs": [{"type": "string"}]},
    {"name": "decimals", "type": "function", "stateMutability": "view",
     "inputs": [], "outputs": [{"type": "uint8"}]},
]


class Risk(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


@dataclass(frozen=True)
class Allowance:
    token: str
    spender: str
    amount: int
    symbol: str
    decimals: int
    spender_is_contract: bool

    @property
    def is_unlimited(self) -> bool:
        return self.amount >= UNLIMITED_THRESHOLD

    @property
    def risk(self) -> Risk:
        """Simple, explainable rating.

        DEX routers and other legitimate spenders are contracts, so an allowance
        to a plain address (EOA) is unusual. Unlimited amounts make it worse.
        """
        if self.is_unlimited and not self.spender_is_contract:
            return Risk.HIGH
        if self.is_unlimited or not self.spender_is_contract:
            return Risk.MEDIUM
        return Risk.LOW

    def human_amount(self) -> str:
        if self.is_unlimited:
            return "unlimited"
        return f"{Decimal(self.amount) / Decimal(10**self.decimals):,.4f}"


@dataclass
class ScanResult:
    owner: str
    from_block: int
    to_block: int
    allowances: list[Allowance] = field(default_factory=list)
    skipped: list[tuple[int, int]] = field(default_factory=list)  # block ranges the RPC refused

    @property
    def complete(self) -> bool:
        return not self.skipped


def _topic_for_address(address: str) -> str:
    """An address as a 32-byte log topic."""
    return "0x" + address.lower().removeprefix("0x").rjust(64, "0")


def _address_from_topic(topic: Any) -> str:
    raw = topic.hex() if hasattr(topic, "hex") else str(topic)
    return Web3.to_checksum_address("0x" + raw[-40:])


def _approval_logs(w3: Web3, owner: str, from_block: int, to_block: int,
                   chunk: int, skipped: list[tuple[int, int]]) -> Iterator[Any]:
    """eth_getLogs in chunks: public RPCs reject large block ranges.

    On an error the chunk shrinks down to MIN_CHUNK; a range that still fails
    is recorded in `skipped` so the result can say the scan is incomplete.
    """
    topics = [APPROVAL_TOPIC, _topic_for_address(owner)]
    start, attempt = from_block, 0
    while start <= to_block:
        end = min(start + chunk - 1, to_block)
        try:
            logs = w3.eth.get_logs({"fromBlock": start, "toBlock": end, "topics": topics})
        except Exception as exc:  # noqa: BLE001 – RPCs report errors in many shapes
            reason = str(exc).splitlines()[0]
            if _is_rate_limit(reason) and attempt < MAX_RETRIES:
                attempt += 1
                delay = 2**attempt
                log.info("Rate limited, retrying in %ds", delay)
                time.sleep(delay)
                continue
            attempt = 0
            if chunk > MIN_CHUNK:
                chunk = max(chunk // 4, MIN_CHUNK)
                log.info("Request refused, retrying with %d blocks per request", chunk)
                continue
            log.warning("Skipping blocks %d-%d: %s", start, end, reason)
            skipped.append((start, end))
            start = end + 1
            continue
        attempt = 0
        yield from logs
        start = end + 1


def _is_rate_limit(reason: str) -> bool:
    return "429" in reason or "too many requests" in reason.lower()


def _token_meta(w3: Web3, token: str) -> tuple[str, int]:
    """symbol and decimals, with fallbacks for non-standard tokens."""
    contract = w3.eth.contract(address=token, abi=ERC20_ABI)
    try:
        symbol = str(contract.functions.symbol().call())
    except Exception:  # noqa: BLE001
        symbol = "?"
    try:
        decimals = int(contract.functions.decimals().call())
    except Exception:  # noqa: BLE001
        decimals = 18
    return symbol, decimals


def scan(w3: Web3, owner: str, from_block: int = 0, to_block: int | None = None,
         chunk: int = 10_000) -> ScanResult:
    """Find the owner's non-zero allowances, riskiest first.

    1. Collect every (token, spender) pair from the owner's Approval events.
    2. Read the *current* allowance for each pair: revoked or fully used ones are 0.
    """
    owner = Web3.to_checksum_address(owner)
    if to_block is None:
        to_block = w3.eth.block_number
    log.info("Scanning approvals of %s, blocks %d..%d", owner, from_block, to_block)

    res = ScanResult(owner, from_block, to_block)
    pairs: set[tuple[str, str]] = set()
    for entry in _approval_logs(w3, owner, from_block, to_block, chunk, res.skipped):
        pairs.add((Web3.to_checksum_address(entry["address"]),
                   _address_from_topic(entry["topics"][2])))
    log.info("Found %d token/spender pairs", len(pairs))

    meta: dict[str, tuple[str, int]] = {}
    is_contract: dict[str, bool] = {}
    for token, spender in pairs:
        contract = w3.eth.contract(address=token, abi=ERC20_ABI)
        try:
            amount = int(contract.functions.allowance(owner, spender).call())
        except Exception:  # noqa: BLE001 – not an ERC-20 (e.g. an NFT emitting a lookalike event)
            continue
        if amount == 0:
            continue
        if token not in meta:
            meta[token] = _token_meta(w3, token)
        if spender not in is_contract:
            is_contract[spender] = len(w3.eth.get_code(spender)) > 0
        symbol, decimals = meta[token]
        res.allowances.append(Allowance(token, spender, amount, symbol, decimals,
                                        is_contract[spender]))

    order = {Risk.HIGH: 0, Risk.MEDIUM: 1, Risk.LOW: 2}
    res.allowances.sort(key=lambda a: (order[a.risk], -a.amount))
    return res
