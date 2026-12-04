# erc20-allowance-audit

Read-only audit of the ERC-20 allowances a wallet has granted: which contracts and addresses can still move its tokens, how much, and how risky each allowance looks.

An `approve()` – or an EIP-2612 `permit` signature – stays on-chain until it is revoked. Wallets don't list these allowances, so an old "unlimited" approval to a forgotten app keeps working for years. This tool finds them. Revoking is an ordinary `approve(spender, 0)` sent from the wallet.

No private keys, no signing, no transactions – it only reads logs and calls view functions.

## How it works

1. `eth_getLogs` for `Approval(owner = wallet)` events, in chunks. The chunk shrinks when the RPC refuses a range, HTTP 429 is retried with exponential backoff, and ranges that still fail are reported – the scan never silently says "clean".
2. For every token/spender pair it reads the **current** `allowance()`, so revoked or fully used allowances drop out.
3. It rates each allowance:

   | Risk | Rule |
   |---|---|
   | high | unlimited, and the spender is a plain address (EOA) |
   | medium | unlimited to a contract, or any amount to an EOA |
   | low | limited amount to a contract |

   Legitimate spenders (DEX routers, bridges, staking) are contracts, so an allowance to an EOA is unusual. "Unlimited" means ≥ 2²⁵⁵: a max approval that has been partly used is no longer exactly 2²⁵⁶−1 but is still effectively unlimited.
4. Prints a console report and, optionally, an HTML report ([sample](docs/sample_report.html)).

## Quick start

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt        # Windows: .venv\Scripts\pip

# local sandbox chain with one allowance of every kind – works offline
python -m allowance_audit --demo --html report.html

# a real wallet through a free public RPC (recent 10,000 blocks)
python -m allowance_audit --chain eth --owner 0xYourWallet

# full history through your own node or a provider key
python -m allowance_audit --rpc https://YOUR_RPC_URL --owner 0xYourWallet --from-block 0
```

Exit code: `0` – scan complete, `2` – some block ranges were refused (the report says how many), `1` – no connection.

Free public RPCs limit `eth_getLogs` hard (e.g. 100 blocks per request and no old blocks), which is why the default window is the last 10,000 blocks. For a full-history scan use your own node or a provider such as Alchemy or Infura.

### Demo output

```
Allowances granted by 0x7E5F4552091A69125d5DfCb7b8C2659029395Bdf (blocks 0..13)
========================================================================
Active: 4   high: 1   medium: 2   low: 1
------------------------------------------------------------------------
[HIGH  ] DEMO     unlimited
          token   0x6D411e0A54382eD43F02410Ce1c7a7c122afA6E1
          spender 0x6813Eb9362372EEF6200f3b1dbC3f819671cBA69 (EOA)
[MEDIUM] DEMO     unlimited
          token   0x2946259E0334f33A064106302415aD3391BeD384
          spender 0xF2E246BB76DF876Cef8b38ae84130F4F55De395b (contract)
[MEDIUM] DEMO     500.0000
          token   0x51a240271AB8AB9f9a21C82d9a85396b704E164d
          spender 0x2B5AD5c4795c026514f8317c7a215E218DcCD6cF (EOA)
[LOW   ] DEMO     250.0000
          token   0x5CF7F96627F3C9903763d128A1cc5D97556A6b99
          spender 0xF2E246BB76DF876Cef8b38ae84130F4F55De395b (contract)
```

The demo wallet also has a revoked approval – it is correctly not listed.

## Test cases

`pytest` runs every case on a fresh in-memory chain (eth-tester + a small Solidity token with `permit`, compiled with py-solc-x):

| Case | Expected |
|---|---|
| Unlimited approval to a plain address | high risk |
| Unlimited approval, partly spent | still shown as unlimited |
| Allowance granted by a `permit` signature – the owner sent no transaction | still found: `permit` emits `Approval` too |
| Revoked allowance, fully used allowance | not reported |
| Limited approval to a contract | low risk |
| Approvals made by other wallets | ignored |
| Scanning in 1-block chunks | same result as one big request |
| RPC refuses a block range | reported as an incomplete scan |
| RPC answers 429 | retried with backoff, scan completes |

```bash
pytest -q
```

## Layout

```
allowance_audit/
  scanner.py    log scan, current allowances, risk rating
  report.py     console and HTML reports
  sandbox.py    local chain: deploy the token, sign permits, demo wallet
  __main__.py   CLI
contracts/DemoToken.sol   ERC-20 + EIP-2612, test fixture only
tests/test_scenarios.py
```

## Limitations

- Only ERC-20 `approve`/`permit`. Uniswap Permit2 allowances live inside the Permit2 contract, and NFT `setApprovalForAll` is a different event – neither is covered yet.
- The risk rating is a heuristic: a contract spender can still be malicious, and an EOA can be your own second wallet.
- Tokens that don't follow ERC-20 (no `symbol`/`decimals`) are shown as `?` with 18 decimals.

## Stack

Python 3.10+, web3.py 7, Solidity 0.8.20, py-solc-x, eth-tester (py-evm), pytest.
