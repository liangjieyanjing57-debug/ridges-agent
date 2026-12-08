"""Quoting rules for a small post-only (maker) bot on Hyperliquid, routed through Kokoah's builder code.

Pure functions only: no network, no keys. Both the paper simulator and the live bot call these.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import List, Optional

# Kokoah publishes these at https://api.kokoah.com/v1/public-config (checked 2026-12-08).
KOKOAH_BUILDER = "0x43ccc0618e4358494f87a4b8699230203dc4ab67"
KOKOAH_FEE_TENTHS_BPS = 45  # 4.5 bps = 0.045% of each fill
KOKOAH_FEE = KOKOAH_FEE_TENTHS_BPS / 100_000
HL_MAKER_FEE = 0.00015  # Hyperliquid base-tier maker fee for perps (0.015%)
MIN_ORDER_USD = 10.0    # Hyperliquid minimum order value


@dataclass
class Config:
    order_usd: float = 60.0          # value of each resting order
    max_pos_usd: float = 300.0       # never hold more than this, long or short
    skew_ticks_per_order: int = 1    # move the adding side away by this many ticks per order of inventory
    pause_move_bps: float = 5.0      # pull the adding side when the mid moved more than this ...
    pause_window_s: float = 3.0      # ... within this many seconds
    pause_s: float = 5.0             # and keep it pulled this long
    improve_when_wide: bool = True   # if the spread is wider than one tick, quote one tick inside it
    requote_min_s: float = 1.0       # do not replace an order on the same side more often than this


@dataclass
class Book:
    bid: float
    ask: float
    bid_sz: float
    ask_sz: float
    ts: float
    bids: list = field(default_factory=list)  # [(px, sz)] best first
    asks: list = field(default_factory=list)

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2


@dataclass
class Quote:
    is_buy: bool
    px: float
    sz: float


def price_tick(px: float, sz_decimals: int) -> Decimal:
    """Smallest valid price step on a Hyperliquid perp at this price level.

    Rule: at most 5 significant figures and at most (6 - szDecimals) decimals; whole numbers are always allowed.
    """
    if px <= 0:
        raise ValueError("price must be positive")
    exp = math.floor(math.log10(px))
    sig_tick = Decimal(10) ** (exp - 4)
    dec_tick = Decimal(10) ** (-(6 - sz_decimals))
    tick = max(sig_tick, dec_tick)
    return min(tick, Decimal(1))


def round_px(px: float, sz_decimals: int, down: bool) -> float:
    tick = price_tick(px, sz_decimals)
    q = (Decimal(repr(px)) / tick).to_integral_value(rounding=ROUND_FLOOR if down else ROUND_CEILING)
    return float(q * tick)


def round_sz(sz: float, sz_decimals: int) -> float:
    step = Decimal(10) ** (-sz_decimals)
    return float((Decimal(repr(sz)) / step).to_integral_value(rounding=ROUND_FLOOR) * step)


class PauseGuard:
    """Remembers recent mids; says whether the market just jumped."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.hist: List[tuple] = []
        self.paused_until = 0.0

    def update(self, mid: float, now: float) -> bool:
        self.hist.append((now, mid))
        cutoff = now - self.cfg.pause_window_s
        while self.hist and self.hist[0][0] < cutoff:
            self.hist.pop(0)
        lo = min(m for _, m in self.hist)
        hi = max(m for _, m in self.hist)
        if lo > 0 and (hi - lo) / lo * 1e4 > self.cfg.pause_move_bps:
            self.paused_until = now + self.cfg.pause_s
        return now < self.paused_until


def desired_quotes(book: Book, pos_sz: float, cfg: Config, sz_decimals: int, paused: bool) -> List[Quote]:
    """What should be resting right now: at most one bid and one ask, both post-only.

    - Never let the position exceed max_pos_usd in either direction.
    - The side that adds to the position steps back by skew ticks per order of inventory.
    - While paused (market jumped), only the side that reduces the position stays.
    """
    if book.bid <= 0 or book.ask <= 0 or book.bid >= book.ask:
        return []
    mid = book.mid
    pos_usd = pos_sz * mid
    tick = float(price_tick(mid, sz_decimals))
    spread_ticks = round((book.ask - book.bid) / tick)
    out: List[Quote] = []

    for is_buy in (True, False):
        adding = (is_buy and pos_usd >= 0) or ((not is_buy) and pos_usd <= 0)
        if paused and adding:
            continue
        room = cfg.max_pos_usd - pos_usd if is_buy else cfg.max_pos_usd + pos_usd
        if adding:
            size_usd = min(cfg.order_usd, room)
        else:
            # reducing: offer up to the whole position, capped at one order
            size_usd = min(cfg.order_usd, abs(pos_usd)) if abs(pos_usd) >= MIN_ORDER_USD else min(cfg.order_usd, room)
        if size_usd < MIN_ORDER_USD * 1.05:
            continue
        inv_orders = int(abs(pos_usd) / cfg.order_usd + 1e-9) if adding else 0
        back = cfg.skew_ticks_per_order * inv_orders
        if is_buy:
            px = book.bid - back * tick
            if back == 0 and cfg.improve_when_wide and spread_ticks >= 2:
                px = book.bid + tick
            px = round_px(px, sz_decimals, down=True)
            if px >= book.ask:
                continue
        else:
            px = book.ask + back * tick
            if back == 0 and cfg.improve_when_wide and spread_ticks >= 2:
                px = book.ask - tick
            px = round_px(px, sz_decimals, down=False)
            if px <= book.bid:
                continue
        sz = round_sz(size_usd / px, sz_decimals)
        if sz <= 0 or sz * px < MIN_ORDER_USD:
            continue
        out.append(Quote(is_buy, px, sz))
    return out


def fee_per_fill(notional: float) -> float:
    """What one maker fill costs: Hyperliquid maker fee plus the Kokoah builder fee."""
    return notional * (HL_MAKER_FEE + KOKOAH_FEE)
