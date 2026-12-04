"""Read-only audit of the ERC-20 allowances a wallet has granted."""
from .scanner import Allowance, Risk, ScanResult, scan

__all__ = ["Allowance", "Risk", "ScanResult", "scan"]
