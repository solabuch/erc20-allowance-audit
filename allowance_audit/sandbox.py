"""Local in-memory chain (eth-tester) with DemoToken, for the demo and the tests.

Nothing here touches a real network or real keys: eth-tester's default accounts
use the well-known private keys 0x...01 to 0x...0a.
"""
from __future__ import annotations

import functools
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import solcx
from eth_account import Account
from eth_account.messages import encode_typed_data
from web3 import Web3
from web3.contract import Contract
from web3.providers.eth_tester import EthereumTesterProvider

log = logging.getLogger(__name__)

SOLC_VERSION = "0.8.20"
TOKEN_SOURCE = Path(__file__).resolve().parent.parent / "contracts" / "DemoToken.sol"
MAX_UINT256 = 2**256 - 1
UNIT = 10**18


@functools.cache
def compile_token() -> tuple[list[dict[str, Any]], str]:
    """Compile DemoToken.sol once per process; returns (abi, bytecode)."""
    if SOLC_VERSION not in {str(v) for v in solcx.get_installed_solc_versions()}:
        log.info("Installing solc %s (one-time download)", SOLC_VERSION)
        solcx.install_solc(SOLC_VERSION)
    compiled = solcx.compile_files([str(TOKEN_SOURCE)], output_values=["abi", "bin"],
                                   solc_version=SOLC_VERSION)
    key = next(k for k in compiled if k.endswith(":DemoToken"))
    return compiled[key]["abi"], compiled[key]["bin"]


def _test_key(address: str) -> str:
    """Private key of an eth-tester default account."""
    for i in range(1, 11):
        key = "0x" + format(i, "064x")
        if Account.from_key(key).address.lower() == address.lower():
            return key
    raise ValueError(f"{address} is not an eth-tester default account")


@dataclass
class Sandbox:
    w3: Web3 = field(default_factory=lambda: Web3(EthereumTesterProvider()))

    @property
    def accounts(self) -> list[str]:
        return list(self.w3.eth.accounts)

    def deploy_token(self, deployer: str, supply: int = 1_000 * UNIT) -> Contract:
        abi, bytecode = compile_token()
        factory = self.w3.eth.contract(abi=abi, bytecode=bytecode)
        tx = factory.constructor(supply).transact({"from": deployer})
        address = self.w3.eth.wait_for_transaction_receipt(tx).contractAddress
        return self.w3.eth.contract(address=address, abi=abi)

    def sign_permit(self, token: Contract, owner: str, spender: str, value: int,
                    deadline: int) -> tuple[int, bytes, bytes]:
        """EIP-712 permit signature of `owner`, made off-chain (no transaction)."""
        typed: dict[str, Any] = {
            "types": {
                "EIP712Domain": [
                    {"name": "name", "type": "string"},
                    {"name": "version", "type": "string"},
                    {"name": "chainId", "type": "uint256"},
                    {"name": "verifyingContract", "type": "address"},
                ],
                "Permit": [
                    {"name": "owner", "type": "address"},
                    {"name": "spender", "type": "address"},
                    {"name": "value", "type": "uint256"},
                    {"name": "nonce", "type": "uint256"},
                    {"name": "deadline", "type": "uint256"},
                ],
            },
            "primaryType": "Permit",
            "domain": {"name": "DemoToken", "version": "1",
                       "chainId": self.w3.eth.chain_id, "verifyingContract": token.address},
            "message": {"owner": owner, "spender": spender, "value": value,
                        "nonce": token.functions.nonces(owner).call(), "deadline": deadline},
        }
        signed = Account.sign_message(encode_typed_data(full_message=typed),
                                      private_key=_test_key(owner))
        return signed.v, signed.r.to_bytes(32, "big"), signed.s.to_bytes(32, "big")

    def deadline(self, seconds: int = 3_600) -> int:
        return int(self.w3.eth.get_block("latest")["timestamp"]) + seconds


def build_demo(sb: Sandbox) -> str:
    """Wallet with one allowance of every kind; returns the owner address.

    A deployed contract stands in for a DEX router: for the audit, only
    "is the spender a contract or a plain address" matters.
    """
    owner, app_a, app_b = sb.accounts[:3]
    router = sb.deploy_token(owner).address

    usdx = sb.deploy_token(owner)  # unlimited to a contract       -> medium
    usdx.functions.approve(router, MAX_UINT256).transact({"from": owner})

    wbtx = sb.deploy_token(owner)  # limited to a plain address    -> medium
    wbtx.functions.approve(app_a, 500 * UNIT).transact({"from": owner})

    link = sb.deploy_token(owner)  # unlimited via permit, partly used -> high
    v, r, s = sb.sign_permit(link, owner, app_b, MAX_UINT256, sb.deadline())
    link.functions.permit(owner, app_b, MAX_UINT256, sb.deadline(), v, r, s).transact({"from": app_b})
    link.functions.transferFrom(owner, app_b, 100 * UNIT).transact({"from": app_b})

    dai = sb.deploy_token(owner)   # limited to a contract          -> low
    dai.functions.approve(router, 250 * UNIT).transact({"from": owner})

    old = sb.deploy_token(owner)   # revoked                        -> not reported
    old.functions.approve(app_a, MAX_UINT256).transact({"from": owner})
    old.functions.approve(app_a, 0).transact({"from": owner})
    return owner
