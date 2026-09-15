"""
chain.py — Option chain from CBOE's free delayed-quotes feed.

    https://cdn.cboe.com/api/global/delayed_quotes/options/QQQ.json

No key, ~15 min delayed, every listed expiry, and per contract: bid/ask,
IV, greeks (gamma at current spot), open interest and volume. Index
products are prefixed with an underscore on CBOE (`_SPX`, `_NDX`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Dict, List, Optional

CBOE_URL = "https://cdn.cboe.com/api/global/delayed_quotes/options/{symbol}.json"

# CBOE serves cash indexes under an underscore-prefixed symbol.
INDEX_ROOTS = {"SPX", "SPXW", "NDX", "NDXP", "RUT", "RUTW", "VIX", "XSP", "DJX", "OEX", "XEO"}

# OCC-style contract id as CBOE writes it: root, YYMMDD, C/P, strike × 1000
_OCC_RE = re.compile(r"^([A-Z]+)(\d{6})([CP])(\d{8})$")


@dataclass(frozen=True)
class Contract:
    root: str
    expiry: date
    kind: str            # "C" or "P"
    strike: float
    oi: float
    volume: float
    iv: float            # annualised, e.g. 0.198
    gamma: float         # per-share gamma at current spot (CBOE)
    delta: float
    bid: float
    ask: float

    @property
    def is_call(self) -> bool:
        return self.kind == "C"


@dataclass
class Chain:
    symbol: str
    spot: float
    timestamp: datetime          # naive, exchange-local (America/New_York)
    contracts: List[Contract] = field(default_factory=list)
    iv30: Optional[float] = None

    def expiries(self) -> List[date]:
        return sorted({c.expiry for c in self.contracts})

    def for_expiries(self, expiries: List[date]) -> List[Contract]:
        keep = set(expiries)
        return [c for c in self.contracts if c.expiry in keep]

    def next_expiry(self) -> Optional[date]:
        """First expiry still alive: today until the 16:00 close, else the
        next listed date."""
        cutoff = self.timestamp.date()
        if self.timestamp.hour >= 16:
            cutoff = date.fromordinal(cutoff.toordinal() + 1)
        for e in self.expiries():
            if e >= cutoff:
                return e
        return None


def cboe_symbol(root: str) -> str:
    r = root.upper().lstrip("^")
    if r.startswith("_"):
        return r
    return f"_{r}" if r in INDEX_ROOTS else r


def parse_occ(option: str) -> Optional[tuple]:
    m = _OCC_RE.match(option)
    if not m:
        return None
    root, ymd, kind, strike = m.groups()
    expiry = datetime.strptime(ymd, "%y%m%d").date()
    return root, expiry, kind, int(strike) / 1000.0


def parse_chain(payload: dict) -> Chain:
    data = payload.get("data", payload)
    ts_raw = payload.get("timestamp") or data.get("timestamp") or ""
    try:
        ts = datetime.strptime(ts_raw, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        ts = datetime.now()
    contracts: List[Contract] = []
    for o in data.get("options", []):
        parsed = parse_occ(o.get("option", ""))
        if not parsed:
            continue
        root, expiry, kind, strike = parsed
        contracts.append(Contract(
            root=root,
            expiry=expiry,
            kind=kind,
            strike=strike,
            oi=float(o.get("open_interest") or 0.0),
            volume=float(o.get("volume") or 0.0),
            iv=float(o.get("iv") or 0.0),
            gamma=float(o.get("gamma") or 0.0),
            delta=float(o.get("delta") or 0.0),
            bid=float(o.get("bid") or 0.0),
            ask=float(o.get("ask") or 0.0),
        ))
    return Chain(
        symbol=str(data.get("symbol") or payload.get("symbol") or ""),
        spot=float(data.get("current_price") or 0.0),
        timestamp=ts,
        contracts=contracts,
        iv30=data.get("iv30"),
    )


async def fetch_chain(root: str, timeout: float = 60.0) -> Chain:
    import httpx
    url = CBOE_URL.format(symbol=cboe_symbol(root))
    headers = {"User-Agent": "Mozilla/5.0 (agentrt gex)"}
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        r = await client.get(url, headers=headers)
    if r.status_code == 404:
        raise ValueError(f"CBOE has no chain for '{root}' ({url})")
    r.raise_for_status()
    chain = parse_chain(r.json())
    if not chain.contracts:
        raise ValueError(f"CBOE returned an empty chain for '{root}'")
    return chain
