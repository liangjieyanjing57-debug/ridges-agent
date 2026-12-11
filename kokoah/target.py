"""Shared yardstick for the daily target: how many UIDs a subnet needs to reach TARGET_JPY_DAY.

per-UID earning = median $/day of UIDs registered in the last 3 days when at least 3 of them are paid
(what a newcomer can expect), otherwise the median of all paid UIDs. Gross only: registration, API and
server costs are not subtracted, so the count is a lower bound.
"""
import json
import math

TARGET_JPY_DAY = 20000
DEFAULT_USD_JPY = 160.0


def usd_jpy(path="stats/coingecko.json"):
    try:
        b = (json.load(open(path)).get("bittensor") or {})
        return float(b["jpy"]) / float(b["usd"])
    except Exception:
        return DEFAULT_USD_JPY


def per_uid_usd(row):
    cnt, med = (row.get("new_paid_lt3d") or [0, 0])[:2]
    if cnt >= 3 and (med or 0) > 0:
        return float(med), "newcomer"
    return float(row.get("median_paid_miner_usd_day") or 0), "paid"


def uids_needed(row, rate):
    per, basis = per_uid_usd(row)
    if per <= 0:
        return None, None, basis
    n = math.ceil(TARGET_JPY_DAY / rate / per)
    burn = row.get("burn_usd") or 0
    return n, round(n * burn, 2), basis


NEWCOMER_MIN_USD = 8.0  # ~16 UIDs or fewer to the daily target at today's rate


def newcomer_signal(row):
    cnt, med = (row.get("new_paid_lt3d") or [0, 0])[:2]
    return cnt >= 3 and (med or 0) >= NEWCOMER_MIN_USD


def paid_count(row, min_usd=1.0):
    """Payees earning at least $1/day. Dust weights (fractions of a cent) are not payments."""
    pd = row.get("paid_detail")
    if pd:
        return sum(1 for p in pd if (p[0] or 0) >= min_usd)
    return row.get("miners_paid") or 0


def paid_jump(prev_paid, now_paid):
    """Payments widened sharply (e.g. 3 -> 21): at least double and at least 10 more payees."""
    p, n = prev_paid or 0, now_paid or 0
    return n >= 2 * p and n - p >= 10
