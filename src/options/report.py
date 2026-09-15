"""
report.py - Text / JSON rendering of GEX levels. The PASTE block is in the
chain's own units (QQQ dollars); the Pine engine scales them to the chart
(MNQ) itself via its 'Scale via' input.
"""
from __future__ import annotations

from typing import List, Optional

from src.options.gex import GexLevels


def _m(v: float) -> str:
    """Dollar GEX in millions, signed."""
    return f"{v / 1e6:+,.1f}M"


def _k(v: float) -> str:
    if v >= 1_000_000:
        return f"{v / 1e6:.2f}M"
    if v >= 1000:
        return f"{v / 1e3:.1f}K"
    return f"{v:.0f}"


def _px(v: Optional[float], scale: float = 1.0) -> str:
    if v is None:
        return "-"
    return f"{v * scale:,.2f}"


def format_report(lv: GexLevels, rows_each_side: int = 10, scale: float = 0.0,
                  scale_label: str = "chart") -> str:
    exp_txt = ", ".join(e.strftime("%a %d %b") for e in lv.expiries) if len(lv.expiries) <= 3 \
        else f"{lv.expiries[0]:%d %b} -> {lv.expiries[-1]:%d %b} ({len(lv.expiries)} expiries)"
    out: List[str] = []
    out.append(f"GEX  {lv.symbol}  spot {lv.spot:,.2f}   as of {lv.as_of:%Y-%m-%d %H:%M} ET   [{exp_txt}]")
    reg = "POSITIVE GAMMA - hedging fades moves, walls pin" if lv.regime == "positive" \
        else "NEGATIVE GAMMA - hedging chases moves, walls break"
    out.append(f"regime  {reg}")
    pc = f"{lv.pc_oi:.2f}" if lv.pc_oi is not None else "-"
    out.append(f"net GEX {_m(lv.net_gex)}   calls {_m(lv.total_call_gex)}   puts {_m(lv.total_put_gex)}   "
               f"OI C/P {_k(lv.total_call_oi)} / {_k(lv.total_put_oi)}  (P/C {pc})")
    out.append("")

    # --- strike table around spot ---
    idx = min(range(len(lv.rows)), key=lambda i: abs(lv.rows[i].strike - lv.spot)) if lv.rows else 0
    lo, hi = max(0, idx - rows_each_side), min(len(lv.rows), idx + rows_each_side + 1)
    cw = {w.strike: i + 1 for i, w in enumerate(lv.call_walls)}
    pw = {w.strike: i + 1 for i, w in enumerate(lv.put_walls)}
    out.append(f"{'strike':>9} {'call OI':>9} {'put OI':>9} {'call vol':>9} {'put vol':>9} {'net GEX':>10}  ")
    flip_drawn = False
    for r in reversed(lv.rows[lo:hi]):
        if lv.flip is not None and not flip_drawn and r.strike < lv.flip:
            out.append(f"{'':>9} {'':>9} {'':>9} {'':>9} {'':>9} {'':>10}  -- GAMMA FLIP {lv.flip:,.2f} --")
            flip_drawn = True
        tag = []
        if r.strike in cw:
            tag.append("CALL WALL" + ("" if cw[r.strike] == 1 else f" {cw[r.strike]}"))
        if r.strike in pw:
            tag.append("PUT WALL" + ("" if pw[r.strike] == 1 else f" {pw[r.strike]}"))
        if r is lv.rows[idx]:
            tag.append("<- spot")
        out.append(f"{r.strike:>9,.2f} {_k(r.call_oi):>9} {_k(r.put_oi):>9} {_k(r.call_vol):>9} {_k(r.put_vol):>9} "
                   f"{_m(r.net_gex):>10}  {'  '.join(tag)}")
    if lv.flip is not None and not flip_drawn:
        out.append(f"{'':>9} {'':>9} {'':>9} {'':>9} {'':>9} {'':>10}  -- GAMMA FLIP {lv.flip:,.2f} (below table) --")
    out.append("")

    # --- paste block ---
    def w(ws: List, i: int) -> Optional[float]:
        return ws[i].strike if len(ws) > i else None

    ratio = (scale / lv.spot) if scale and lv.spot else 0.0
    out.append("PASTE INTO PINE  (Gamma / GEX group, manual boxes - units: " + lv.symbol +
               (f", and {scale_label} at x{ratio:.4f}" if ratio else "") + ")")
    lines = [
        ("Gamma flip / HVL", lv.flip),
        ("Call wall",        w(lv.call_walls, 0)),
        ("Call wall 2",      w(lv.call_walls, 1)),
        ("Put wall",         w(lv.put_walls, 0)),
        ("Put wall 2",       w(lv.put_walls, 1)),
    ]
    for name, v in lines:
        line = f"  {name:<18} {_px(v):>10}"
        if ratio and v is not None:
            line += f"   -> {scale_label} {_px(v, ratio):>12}"
        out.append(line)
    if lv.flip is None:
        out.append("  (no flip: net GEX keeps one sign across the scanned strikes - regime from sign of net GEX)")
    return "\n".join(out)


def levels_to_dict(lv: GexLevels) -> dict:
    return {
        "symbol": lv.symbol,
        "spot": lv.spot,
        "as_of": lv.as_of.isoformat(),
        "expiries": [e.isoformat() for e in lv.expiries],
        "regime": lv.regime,
        "flip": lv.flip,
        "call_walls": [{"strike": w.strike, "oi": w.oi, "gex": w.gex} for w in lv.call_walls],
        "put_walls": [{"strike": w.strike, "oi": w.oi, "gex": w.gex} for w in lv.put_walls],
        "net_gex": lv.net_gex,
        "total_call_gex": lv.total_call_gex,
        "total_put_gex": lv.total_put_gex,
        "total_call_oi": lv.total_call_oi,
        "total_put_oi": lv.total_put_oi,
        "pc_oi": lv.pc_oi,
        "rows": [
            {"strike": r.strike, "call_oi": r.call_oi, "put_oi": r.put_oi,
             "call_vol": r.call_vol, "put_vol": r.put_vol, "net_gex": r.net_gex}
            for r in lv.rows
        ],
    }
