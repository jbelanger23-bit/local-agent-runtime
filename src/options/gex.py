"""
gex.py — Dealer gamma exposure by strike and the levels the Pine engine
consumes: gamma flip, call walls, put walls.

Convention (the common "naive" one used by SpotGamma-style tools): dealers
are long the calls customers sold and short the puts customers bought, so
call OI contributes +gamma and put OI −gamma.

    GEX_contract = OI × gamma × spot² × 0.01 × 100

i.e. dollars of delta the dealer book must hedge per 1 % move, per contract
of 100 shares. Walls are ranked by raw OI by default — that is what the
chain UI shows and what traders quote; gamma-weighted ranking (rank="gex")
is available but collapses onto ATM for 0DTE because gamma peaks there.

The flip is the spot at which total net GEX changes sign. CBOE only gives
gamma at *current* spot, so the profile is re-priced with Black-Scholes
(r = 0) using each contract's own IV and time to its own 16:00 ET expiry,
then the negative→positive crossing closest to spot is returned.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Dict, List, Optional, Tuple

from src.options.chain import Chain, Contract

_SQRT_2PI = math.sqrt(2.0 * math.pi)
_MIN_T_YEARS = 15.0 / (365.0 * 24 * 60)     # floor T at 15 minutes


@dataclass
class StrikeRow:
    strike: float
    call_oi: float = 0.0
    put_oi: float = 0.0
    call_vol: float = 0.0
    put_vol: float = 0.0
    call_gex: float = 0.0
    put_gex: float = 0.0

    @property
    def net_gex(self) -> float:
        return self.call_gex + self.put_gex


@dataclass
class Wall:
    strike: float
    oi: float
    gex: float


@dataclass
class GexLevels:
    symbol: str
    spot: float
    as_of: datetime
    expiries: List[date]
    rows: List[StrikeRow]
    flip: Optional[float]
    call_walls: List[Wall]
    put_walls: List[Wall]
    total_call_gex: float
    total_put_gex: float
    total_call_oi: float
    total_put_oi: float
    profile: List[Tuple[float, float]] = field(default_factory=list)   # (spot', net GEX)

    @property
    def net_gex(self) -> float:
        return self.total_call_gex + self.total_put_gex

    @property
    def pc_oi(self) -> Optional[float]:
        return self.total_put_oi / self.total_call_oi if self.total_call_oi else None

    @property
    def regime(self) -> str:
        if self.flip is None:
            return "positive" if self.net_gex >= 0 else "negative"
        return "positive" if self.spot > self.flip else "negative"


def _years_to_expiry(expiry: date, now: datetime) -> float:
    exp_dt = datetime(expiry.year, expiry.month, expiry.day, 16, 0, 0)
    secs = (exp_dt - now).total_seconds()
    return max(secs / (365.0 * 24 * 3600), _MIN_T_YEARS)


def bs_gamma(spot: float, strike: float, sigma: float, t_years: float) -> float:
    if spot <= 0 or strike <= 0 or sigma <= 0 or t_years <= 0:
        return 0.0
    sq = sigma * math.sqrt(t_years)
    d1 = (math.log(spot / strike) + 0.5 * sigma * sigma * t_years) / sq
    return math.exp(-0.5 * d1 * d1) / _SQRT_2PI / (spot * sq)


def contract_gex(c: Contract, spot: float, gamma: Optional[float] = None) -> float:
    g = c.gamma if gamma is None else gamma
    sign = 1.0 if c.is_call else -1.0
    return sign * c.oi * g * spot * spot * 0.01 * 100.0


def _net_gex_at(contracts: List[Contract], spot: float, now: datetime) -> float:
    total = 0.0
    for c in contracts:
        if c.oi <= 0 or c.iv <= 0:
            continue
        g = bs_gamma(spot, c.strike, c.iv, _years_to_expiry(c.expiry, now))
        total += contract_gex(c, spot, g)
    return total


def find_flip(contracts: List[Contract], spot: float, now: datetime,
              lo: float, hi: float, step: float) -> Tuple[Optional[float], List[Tuple[float, float]]]:
    """Scan spot' from lo to hi; return the neg→pos crossing nearest spot
    and the sampled profile."""
    if hi <= lo or step <= 0:
        return None, []
    profile: List[Tuple[float, float]] = []
    s = lo
    while s <= hi + 1e-9:
        profile.append((round(s, 4), _net_gex_at(contracts, s, now)))
        s += step
    best: Optional[float] = None
    best_dist = float("inf")
    for (s0, g0), (s1, g1) in zip(profile, profile[1:]):
        if g0 < 0 <= g1:
            x = s1 if g1 == g0 else s0 + (s1 - s0) * (0 - g0) / (g1 - g0)
            d = abs(x - spot)
            if d < best_dist:
                best_dist, best = d, x
    return best, profile


def _strike_step(strikes: List[float]) -> float:
    diffs = sorted({round(b - a, 4) for a, b in zip(strikes, strikes[1:]) if b > a})
    return diffs[0] if diffs else 1.0


def compute_levels(chain: Chain, expiries: Optional[List[date]] = None,
                   strikes_each_side: int = 25, rank: str = "oi",
                   n_walls: int = 2) -> GexLevels:
    """
    expiries          None → all listed; otherwise only these dates.
    strikes_each_side window (in strikes) around spot used for walls, the
                      flip scan and the report rows. GEX totals use the window too.
    rank              "oi" (default, what the chain UI shows) or "gex" (gamma-weighted;
                      collapses onto ATM for 0DTE) for wall ranking.
    """
    if expiries is None:
        expiries = chain.expiries()
    contracts = chain.for_expiries(expiries)
    spot = chain.spot
    now = chain.timestamp

    all_strikes = sorted({c.strike for c in contracts})
    if not all_strikes:
        return GexLevels(chain.symbol, spot, now, expiries, [], None, [], [], 0, 0, 0, 0)

    # Window: N listed strikes each side of spot
    idx = min(range(len(all_strikes)), key=lambda i: abs(all_strikes[i] - spot))
    lo_i, hi_i = max(0, idx - strikes_each_side), min(len(all_strikes) - 1, idx + strikes_each_side)
    window = all_strikes[lo_i:hi_i + 1]
    wset = set(window)
    contracts = [c for c in contracts if c.strike in wset]

    rows: Dict[float, StrikeRow] = {k: StrikeRow(k) for k in window}
    for c in contracts:
        r = rows[c.strike]
        gex = contract_gex(c, spot)
        if c.is_call:
            r.call_oi += c.oi
            r.call_vol += c.volume
            r.call_gex += gex
        else:
            r.put_oi += c.oi
            r.put_vol += c.volume
            r.put_gex += gex
    row_list = [rows[k] for k in window]

    key_c = (lambda r: r.call_gex) if rank == "gex" else (lambda r: r.call_oi)
    key_p = (lambda r: -r.put_gex) if rank == "gex" else (lambda r: r.put_oi)
    call_walls = [Wall(r.strike, r.call_oi, r.call_gex)
                  for r in sorted(row_list, key=key_c, reverse=True)[:n_walls] if key_c(r) > 0]
    put_walls = [Wall(r.strike, r.put_oi, r.put_gex)
                 for r in sorted(row_list, key=key_p, reverse=True)[:n_walls] if key_p(r) > 0]

    step = _strike_step(window)
    flip, profile = find_flip(contracts, spot, now, window[0], window[-1], step / 4.0)

    return GexLevels(
        symbol=chain.symbol,
        spot=spot,
        as_of=now,
        expiries=sorted(expiries),
        rows=row_list,
        flip=flip,
        call_walls=call_walls,
        put_walls=put_walls,
        total_call_gex=sum(r.call_gex for r in row_list),
        total_put_gex=sum(r.put_gex for r in row_list),
        total_call_oi=sum(r.call_oi for r in row_list),
        total_put_oi=sum(r.put_oi for r in row_list),
        profile=profile,
    )


def resolve_expiries(chain: Chain, spec: str) -> List[date]:
    """'next' | 'all' | 'week' | 'YYMMDD[,YYMMDD...]'."""
    spec = (spec or "next").strip().lower()
    listed = chain.expiries()
    if spec == "all":
        return listed
    if spec == "next":
        e = chain.next_expiry()
        return [e] if e else []
    if spec == "week":
        first = chain.next_expiry()
        if not first:
            return []
        return [e for e in listed if 0 <= (e - first).days < 7]
    out: List[date] = []
    for part in spec.split(","):
        part = part.strip()
        try:
            d = datetime.strptime(part, "%y%m%d").date()
        except ValueError:
            raise ValueError(f"Bad expiry '{part}': use next | all | week | YYMMDD")
        if d not in listed:
            raise ValueError(f"Expiry {d:%y%m%d} not listed; have {', '.join(x.strftime('%y%m%d') for x in listed[:12])}…")
        out.append(d)
    return out
