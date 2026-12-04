"""Scenarios the audit must get right, each on a fresh local chain."""
from __future__ import annotations

import pytest

from allowance_audit.report import render_console, render_html
from allowance_audit.sandbox import MAX_UINT256, UNIT, Sandbox, build_demo
from allowance_audit.scanner import Risk, scan


@pytest.fixture
def sb() -> Sandbox:
    return Sandbox()


def test_unlimited_approval_to_plain_address_is_high_risk(sb: Sandbox) -> None:
    owner, spender = sb.accounts[:2]
    token = sb.deploy_token(owner)
    token.functions.approve(spender, MAX_UINT256).transact({"from": owner})

    [found] = scan(sb.w3, owner).allowances
    assert (found.token, found.spender) == (token.address, spender)
    assert found.is_unlimited and not found.spender_is_contract
    assert found.risk is Risk.HIGH


def test_partly_used_unlimited_approval_is_still_unlimited(sb: Sandbox) -> None:
    owner, spender = sb.accounts[:2]
    token = sb.deploy_token(owner)
    token.functions.approve(spender, MAX_UINT256).transact({"from": owner})
    token.functions.transferFrom(owner, spender, 100 * UNIT).transact({"from": spender})

    [found] = scan(sb.w3, owner).allowances
    assert found.amount == MAX_UINT256 - 100 * UNIT
    assert found.is_unlimited
    assert found.human_amount() == "unlimited"


def test_permit_allowance_is_found_although_owner_sent_no_transaction(sb: Sandbox) -> None:
    owner, spender = sb.accounts[:2]
    token = sb.deploy_token(owner)
    nonce_before = sb.w3.eth.get_transaction_count(owner)

    v, r, s = sb.sign_permit(token, owner, spender, 300 * UNIT, sb.deadline())
    token.functions.permit(owner, spender, 300 * UNIT, sb.deadline(), v, r, s).transact(
        {"from": spender})

    assert sb.w3.eth.get_transaction_count(owner) == nonce_before
    [found] = scan(sb.w3, owner).allowances
    assert found.spender == spender
    assert found.amount == 300 * UNIT


def test_revoked_and_fully_used_allowances_are_not_reported(sb: Sandbox) -> None:
    owner, spender = sb.accounts[:2]
    revoked = sb.deploy_token(owner)
    revoked.functions.approve(spender, MAX_UINT256).transact({"from": owner})
    revoked.functions.approve(spender, 0).transact({"from": owner})
    used = sb.deploy_token(owner)
    used.functions.approve(spender, 10 * UNIT).transact({"from": owner})
    used.functions.transferFrom(owner, spender, 10 * UNIT).transact({"from": spender})

    assert scan(sb.w3, owner).allowances == []


def test_limited_approval_to_contract_is_low_risk(sb: Sandbox) -> None:
    owner = sb.accounts[0]
    router = sb.deploy_token(owner).address  # any contract stands in for a router
    token = sb.deploy_token(owner)
    token.functions.approve(router, 250 * UNIT).transact({"from": owner})

    [found] = scan(sb.w3, owner).allowances
    assert found.spender_is_contract
    assert found.risk is Risk.LOW
    assert found.human_amount() == "250.0000"


def test_other_wallets_approvals_are_ignored(sb: Sandbox) -> None:
    owner, other, spender = sb.accounts[:3]
    token = sb.deploy_token(other)
    token.functions.approve(spender, MAX_UINT256).transact({"from": other})

    assert scan(sb.w3, owner).allowances == []


def test_small_chunks_give_the_same_result(sb: Sandbox) -> None:
    owner = build_demo(sb)
    small = scan(sb.w3, owner, chunk=1)
    assert small.complete
    assert small.allowances == scan(sb.w3, owner).allowances


def test_demo_wallet_report(sb: Sandbox) -> None:
    owner = build_demo(sb)
    res = scan(sb.w3, owner)

    assert [a.risk for a in res.allowances] == [Risk.HIGH, Risk.MEDIUM, Risk.MEDIUM, Risk.LOW]
    console = render_console(res)
    assert "Active: 4   high: 1   medium: 2   low: 1" in console
    assert "incomplete" not in console
    assert render_html(res).count("<tr class=") == 4


def test_refused_block_ranges_are_reported_not_hidden(sb: Sandbox,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    owner = build_demo(sb)
    real_get_logs = sb.w3.eth.get_logs

    def refusing_get_logs(params: dict) -> list:
        if params["fromBlock"] <= 3 <= params["toBlock"]:
            raise ValueError("ranges over 100 blocks are not supported on free plan")
        return real_get_logs(params)

    monkeypatch.setattr(sb.w3.eth, "get_logs", refusing_get_logs)
    res = scan(sb.w3, owner, chunk=1)

    assert res.skipped == [(3, 3)]
    assert not res.complete
    assert "Scan incomplete" in render_console(res)


def test_rate_limited_requests_are_retried(sb: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    owner, spender = sb.accounts[:2]
    token = sb.deploy_token(owner)
    token.functions.approve(spender, MAX_UINT256).transact({"from": owner})
    real_get_logs = sb.w3.eth.get_logs
    calls = {"n": 0}

    def busy_get_logs(params: dict) -> list:
        calls["n"] += 1
        if calls["n"] <= 2:
            raise ValueError("429 Client Error: Too Many Requests")
        return real_get_logs(params)

    monkeypatch.setattr(sb.w3.eth, "get_logs", busy_get_logs)
    monkeypatch.setattr("allowance_audit.scanner.time.sleep", lambda _s: None)
    res = scan(sb.w3, owner)

    assert res.complete
    assert calls["n"] == 3
    assert [a.spender for a in res.allowances] == [spender]
