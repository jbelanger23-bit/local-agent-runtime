"""
test_gex.py — option-chain parsing and GEX level computation (offline).
"""
from __future__ import annotations

from datetime import date, datetime

import pytest

from src.options.chain import cboe_symbol, parse_chain, parse_occ, utc_to_eastern
from src.options.gex import bs_gamma, compute_levels, find_flip, resolve_expiries
from src.options.report import format_report, levels_to_dict


def _opt(root, ymd, kind, strike, oi, vol=0.0, iv=0.5, gamma=0.02):
    return {
        "option": f"{root}{ymd}{kind}{int(strike * 1000):08d}",
        "open_interest": oi, "volume": vol, "iv": iv, "gamma": gamma,
        "delta": 0.5 if kind == "C" else -0.5, "bid": 1.0, "ask": 1.1,
    }


def _payload(spot=709.5, ts="2026-09-14 19:30:00"):
    """Put-heavy below spot, call-heavy well above: classic negative-gamma
    0DTE book with a flip above spot."""
    opts = []
    for k in range(700, 721):
        # calls: big OI at 720 and 715
        c_oi = {720: 9000, 715: 4000}.get(k, 200)
        # puts: big OI at 705 and 710
        p_oi = {705: 8000, 710: 6000}.get(k, 300)
        opts.append(_opt("QQQ", "260915", "C", k, c_oi, vol=k))
        opts.append(_opt("QQQ", "260915", "P", k, p_oi, vol=k * 2))
        # a second, far expiry with tiny OI
        opts.append(_opt("QQQ", "261016", "C", k, 10))
        opts.append(_opt("QQQ", "261016", "P", k, 10))
    return {"timestamp": ts, "data": {"symbol": "QQQ", "current_price": spot, "options": opts, "iv30": 18.0}}


def test_parse_occ():
    assert parse_occ("QQQ260915C00709000") == ("QQQ", date(2026, 9, 15), "C", 709.0)
    assert parse_occ("SPXW261218P05500000") == ("SPXW", date(2026, 12, 18), "P", 5500.0)
    assert parse_occ("garbage") is None


def test_cboe_symbol_index_prefix():
    assert cboe_symbol("QQQ") == "QQQ"
    assert cboe_symbol("spx") == "_SPX"
    assert cboe_symbol("_NDX") == "_NDX"
    assert cboe_symbol("^SPX") == "_SPX"


def test_parse_chain_and_expiries():
    ch = parse_chain(_payload())
    assert ch.symbol == "QQQ" and ch.spot == 709.5
    assert ch.expiries() == [date(2026, 9, 15), date(2026, 10, 16)]
    assert len(ch.contracts) == 21 * 4
    assert ch.next_expiry() == date(2026, 9, 15)


def test_cboe_timestamp_is_utc_converted_to_eastern():
    # 17:50 UTC on 15 Sep (EDT) is 13:50 ET — mid-session, 0DTE still alive
    ch = parse_chain(_payload(ts="2026-09-15 17:50:00"))
    assert ch.timestamp == datetime(2026, 9, 15, 13, 50)
    assert ch.next_expiry() == date(2026, 9, 15)
    # 00:15 UTC on 15 Sep is 20:15 ET on the 14th
    ch = parse_chain(_payload(ts="2026-09-15 00:15:00"))
    assert ch.timestamp == datetime(2026, 9, 14, 20, 15)


def test_utc_to_eastern_dst_boundaries():
    assert utc_to_eastern(datetime(2026, 1, 15, 12, 0)) == datetime(2026, 1, 15, 7, 0)    # EST
    assert utc_to_eastern(datetime(2026, 7, 15, 12, 0)) == datetime(2026, 7, 15, 8, 0)    # EDT
    # 2026: DST starts Sun 8 Mar 07:00 UTC, ends Sun 1 Nov 06:00 UTC
    assert utc_to_eastern(datetime(2026, 3, 8, 6, 59)) == datetime(2026, 3, 8, 1, 59)
    assert utc_to_eastern(datetime(2026, 3, 8, 7, 0)) == datetime(2026, 3, 8, 3, 0)
    assert utc_to_eastern(datetime(2026, 11, 1, 5, 59)) == datetime(2026, 11, 1, 1, 59)
    assert utc_to_eastern(datetime(2026, 11, 1, 6, 0)) == datetime(2026, 11, 1, 1, 0)


def test_next_expiry_rolls_after_close():
    # 21:30 UTC = 17:30 ET on the 15th: the 15th has expired, next is Oct 16
    ch = parse_chain(_payload(ts="2026-09-15 21:30:00"))
    assert ch.next_expiry() == date(2026, 10, 16)
    # 14:00 UTC = 10:00 ET on the 15th: still alive
    ch = parse_chain(_payload(ts="2026-09-15 14:00:00"))
    assert ch.next_expiry() == date(2026, 9, 15)


def test_resolve_expiries_specs():
    ch = parse_chain(_payload())
    assert resolve_expiries(ch, "next") == [date(2026, 9, 15)]
    assert resolve_expiries(ch, "all") == ch.expiries()
    assert resolve_expiries(ch, "week") == [date(2026, 9, 15)]
    assert resolve_expiries(ch, "261016") == [date(2026, 10, 16)]
    with pytest.raises(ValueError):
        resolve_expiries(ch, "260101")
    with pytest.raises(ValueError):
        resolve_expiries(ch, "nonsense")


def test_bs_gamma_peaks_at_the_money():
    t = 1 / 365
    atm = bs_gamma(700, 700, 0.5, t)
    assert atm > bs_gamma(700, 690, 0.5, t) > bs_gamma(700, 680, 0.5, t)
    assert bs_gamma(700, 700, 0.0, t) == 0.0


def test_walls_ranked_by_oi():
    ch = parse_chain(_payload())
    lv = compute_levels(ch, [date(2026, 9, 15)])
    assert [w.strike for w in lv.call_walls] == [720.0, 715.0]
    assert [w.strike for w in lv.put_walls] == [705.0, 710.0]
    assert lv.call_walls[0].oi == 9000
    assert lv.total_put_oi > lv.total_call_oi
    assert lv.pc_oi and lv.pc_oi > 1


def test_walls_ranked_by_gex_prefers_near_atm():
    ch = parse_chain(_payload())
    lv = compute_levels(ch, [date(2026, 9, 15)], rank="gex")
    # gamma is uniform in the fixture so GEX ranking == OI ranking here,
    # but the put-side sign must be handled (largest negative)
    assert lv.put_walls[0].strike == 705.0
    assert lv.put_walls[0].gex < 0


def test_flip_sits_between_put_and_call_mass():
    ch = parse_chain(_payload())
    lv = compute_levels(ch, [date(2026, 9, 15)])
    assert lv.flip is not None
    # puts dominate at/below spot, calls above → crossing somewhere above spot
    assert 709.5 < lv.flip < 720.0
    assert lv.regime == "negative"
    assert lv.profile and lv.profile[0][1] < 0 < lv.profile[-1][1]


def test_flip_none_when_single_signed():
    ch = parse_chain(_payload())
    # keep only puts → GEX negative everywhere
    puts = [c for c in ch.contracts if not c.is_call]
    flip, prof = find_flip(puts, ch.spot, ch.timestamp, 700, 720, 0.5)
    assert flip is None and all(g <= 0 for _, g in prof)


def test_window_limits_strikes():
    ch = parse_chain(_payload())
    lv = compute_levels(ch, [date(2026, 9, 15)], strikes_each_side=3)
    assert len(lv.rows) == 7
    # spot 709.5 is equidistant from 709 / 710; either centre is acceptable
    assert lv.rows[0].strike in (706.0, 707.0)
    assert lv.rows[-1].strike - lv.rows[0].strike == 6.0
    # walls at 720 / 705 fall outside the window and must not be reported
    assert all(w.strike <= lv.rows[-1].strike for w in lv.call_walls)
    assert all(w.strike >= lv.rows[0].strike for w in lv.put_walls)


def test_report_and_dict_are_ascii_and_complete():
    ch = parse_chain(_payload())
    lv = compute_levels(ch, [date(2026, 9, 15)])
    txt = format_report(lv, rows_each_side=5, scale=29160.0, scale_label="MNQ")
    txt.encode("ascii")                      # must print on a cp1252 console
    assert "PASTE INTO PINE" in txt
    assert "Call wall              720.00" in txt
    assert "-> MNQ" in txt
    assert "GAMMA FLIP" in txt
    d = levels_to_dict(lv)
    assert d["call_walls"][0]["strike"] == 720.0
    assert d["expiries"] == ["2026-09-15"]
    assert isinstance(d["flip"], float)
