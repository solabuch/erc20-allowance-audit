"""Console and HTML output for scan results."""
from __future__ import annotations

import html
import logging
from collections import Counter
from pathlib import Path

from .scanner import Risk, ScanResult

log = logging.getLogger(__name__)


def _incomplete_note(res: ScanResult) -> str:
    blocks = sum(end - start + 1 for start, end in res.skipped)
    return (f"Scan incomplete: the RPC refused {len(res.skipped)} block range(s), "
            f"{blocks:,} blocks in total. Use your own node or a provider key (--rpc).")


def render_console(res: ScanResult) -> str:
    allowances = res.allowances
    lines = [f"Allowances granted by {res.owner} (blocks {res.from_block:,}..{res.to_block:,})",
             "=" * 72]
    if not res.complete:
        lines.append("! " + _incomplete_note(res))
    if not allowances:
        lines.append("No active allowances found.")
        return "\n".join(lines)
    counts = Counter(a.risk for a in allowances)
    lines.append(f"Active: {len(allowances)}   high: {counts[Risk.HIGH]}   "
                 f"medium: {counts[Risk.MEDIUM]}   low: {counts[Risk.LOW]}")
    lines.append("-" * 72)
    for a in allowances:
        kind = "contract" if a.spender_is_contract else "EOA"
        lines.append(f"[{a.risk.value.upper():<6}] {a.symbol:<8} {a.human_amount()}")
        lines.append(f"          token   {a.token}")
        lines.append(f"          spender {a.spender} ({kind})")
    if counts[Risk.HIGH] or counts[Risk.MEDIUM]:
        lines.append("-" * 72)
        lines.append("To revoke, send approve(spender, 0) from the owner wallet "
                     "(e.g. via revoke.cash or the token page on a block explorer).")
    return "\n".join(lines)


_CSS = """
:root{color-scheme:light dark}
body{font:15px/1.5 system-ui,sans-serif;margin:0;padding:1.2rem;background:#0f1216;color:#e7eaee}
h1{font-size:1.15rem;margin:0 0 .2rem}
.sub{color:#98a0ab;font-size:.85rem;margin:0 0 1.2rem;word-break:break-all}
.warn{background:#3a311c;color:#e8b04a;border-radius:8px;padding:.6rem .8rem}
.kpi{display:flex;gap:.6rem;margin-bottom:1.1rem;flex-wrap:wrap}
.kpi div{background:#181c22;border:1px solid #272c34;border-radius:10px;padding:.6rem .9rem;flex:1;min-width:6rem}
.kpi b{display:block;font-size:1.5rem}
.kpi .high b{color:#f0726e}.kpi .medium b{color:#e8b04a}
.kpi small{color:#98a0ab}
table{width:100%;border-collapse:collapse}
td{padding:.7rem .5rem;border-bottom:1px solid #272c34;vertical-align:top}
.badge{font-size:.7rem;font-weight:700;padding:.15rem .45rem;border-radius:5px;background:#24372f;color:#54c3ae;white-space:nowrap}
tr.high .badge{background:#3a1f1f;color:#f0726e}
tr.medium .badge{background:#3a311c;color:#e8b04a}
.sym{font-weight:700}
.amt{font-variant-numeric:tabular-nums;white-space:nowrap}
.addr{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.72rem;color:#98a0ab;word-break:break-all}
.ok{text-align:center;color:#54c3ae;padding:2rem}
footer{margin-top:1.3rem;color:#98a0ab;font-size:.78rem}
"""


def render_html(res: ScanResult) -> str:
    allowances = res.allowances
    counts = Counter(a.risk for a in allowances)
    rows = []
    for a in allowances:
        kind = "contract" if a.spender_is_contract else "EOA"
        rows.append(
            f'<tr class="{a.risk.value}"><td><span class="badge">{a.risk.value}</span></td>'
            f'<td class="sym">{html.escape(a.symbol)}</td>'
            f'<td class="amt">{html.escape(a.human_amount())}</td>'
            f'<td class="addr">token: {a.token}<br>spender: {a.spender} ({kind})</td></tr>'
        )
    body = "".join(rows) or '<tr><td colspan="4" class="ok">No active allowances found.</td></tr>'
    warn = "" if res.complete else f'<p class="warn">{html.escape(_incomplete_note(res))}</p>'
    kpis = "".join(
        f'<div class="{r.value}"><b>{counts[r]}</b><small>{r.value} risk</small></div>'
        for r in Risk
    )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>ERC-20 allowances</title><style>{_CSS}</style></head><body>"
        f'<h1>Active ERC-20 allowances</h1><p class="sub">{html.escape(res.owner)} · '
        f"blocks {res.from_block:,}..{res.to_block:,}</p>{warn}"
        f'<div class="kpi"><div><b>{len(allowances)}</b><small>active</small></div>{kpis}</div>'
        f"<table><tbody>{body}</tbody></table>"
        "<footer>Read-only report. Revoking is a transaction from the owner wallet: "
        "approve(spender, 0).</footer></body></html>"
    )


def write_html(res: ScanResult, path: Path) -> None:
    path.write_text(render_html(res), encoding="utf-8")
    log.info("HTML report: %s", path)
