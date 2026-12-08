"""Paper run: simulate the maker bot against live public Hyperliquid data. No account, no keys, no orders.

Fill model (conservative): an order joins the back of the queue at its price. It fills when trades at that
price use up the size that was ahead of it, or when a trade prints through its price. Orders become active
after a latency delay; a bid that would cross the ask on arrival is rejected (post-only).
Fees: Hyperliquid maker 0.015% + Kokoah 0.045% on every fill.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import threading
import time
import urllib.request
from dataclasses import asdict
from typing import Dict, List, Optional

from .feed import MAINNET_WS, Feed
from .strategy import Book, Config, PauseGuard, desired_quotes, fee_per_fill

EPS = 1e-9
log = logging.getLogger("paper")


def fetch_sz_decimals(url: str = "https://api.hyperliquid.xyz/info") -> Dict[str, int]:
    req = urllib.request.Request(url, data=json.dumps({"type": "meta"}).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        meta = json.loads(r.read().decode())
    return {u["name"]: int(u["szDecimals"]) for u in meta["universe"] if not u.get("isDelisted")}


class PaperCoin:
    def __init__(self, coin: str, cfg: Config, capital: float, sz_decimals: int, latency_s: float = 0.25, name: str = "",
                 max_actions_per_min: float = 60.0):
        self.coin, self.cfg, self.szd, self.latency = coin, cfg, sz_decimals, latency_s
        self.name = name or coin
        self.capital = capital
        self.cash = capital
        self.pos = 0.0
        self.volume = 0.0
        self.fees = 0.0
        self.n_fills = 0
        self.actions = 0
        self.rejects = 0
        self.max_abs_pos_usd = 0.0
        self.orders: Dict[bool, Optional[dict]] = {True: None, False: None}
        self.last_requote = {True: 0.0, False: 0.0}
        self.guard = PauseGuard(cfg)
        self.book: Optional[Book] = None
        self.started = None
        self.paused_s = 0.0
        self._last_t = None
        self.pending_marks: List[dict] = []
        self.marks = {10: [], 60: []}
        self.apm = max_actions_per_min
        self.bucket = max_actions_per_min / 2
        self.bucket_t = None
        self.skipped_requotes = 0

    def _tokens(self, n: int, now: float) -> bool:
        rate, cap = self.apm / 60.0, max(4.0, self.apm / 2)
        if self.bucket_t is not None:
            self.bucket = min(cap, self.bucket + (now - self.bucket_t) * rate)
        self.bucket_t = now
        if self.bucket >= n:
            self.bucket -= n
            return True
        self.skipped_requotes += 1
        return False

    # ---- market events -------------------------------------------------
    def on_book(self, book: Book, now: float):
        if self.started is None:
            self.started = now
        self.book = book
        paused = self.guard.update(book.mid, now)
        if self._last_t is not None and paused:
            self.paused_s += now - self._last_t
        self._last_t = now
        self._activate(now)
        self._markouts(book.mid, now)
        want = {q.is_buy: q for q in desired_quotes(book, self.pos, self.cfg, self.szd, paused)}
        for side in (True, False):
            cur, w = self.orders[side], want.get(side)
            if w is None:
                if cur is not None and self._tokens(1, now):
                    self.orders[side] = None
                    self.actions += 1
                continue
            if cur is not None and abs(cur["px"] - w.px) < EPS and abs(cur["rem"] - w.sz) <= 0.25 * w.sz:
                continue
            if cur is not None and now - self.last_requote[side] < self.cfg.requote_min_s:
                continue
            if not self._tokens(2 if cur is not None else 1, now):
                continue
            levels = book.bids if side else book.asks
            queue = 0.0
            for px, sz in levels:
                if abs(px - w.px) < EPS:
                    queue = sz
                    break
            self.orders[side] = {"px": w.px, "sz": w.sz, "rem": w.sz, "queue": queue, "active_at": now + self.latency, "active": False}
            self.actions += 2 if cur is not None else 1
            self.last_requote[side] = now

    def _activate(self, now: float):
        for side in (True, False):
            o = self.orders[side]
            if o is None or o["active"] or now < o["active_at"]:
                continue
            b = self.book
            if (side and o["px"] >= b.ask - EPS) or ((not side) and o["px"] <= b.bid + EPS):
                self.orders[side] = None
                self.rejects += 1
                continue
            o["active"] = True

    def on_trade(self, px: float, sz: float, taker_buy: bool, now: float):
        if self.book is None:
            return
        self._activate(now)
        side = False if taker_buy else True  # a taker buy hits our ask; a taker sell hits our bid
        o = self.orders[side]
        if o is None or not o["active"]:
            return
        through = (px < o["px"] - EPS) if side else (px > o["px"] + EPS)
        at = abs(px - o["px"]) < EPS
        if through:
            self._fill(side, o["px"], o["rem"], now)
        elif at:
            o["queue"] -= sz
            if o["queue"] < 0:
                q = min(o["rem"], -o["queue"])
                o["queue"] = 0.0
                self._fill(side, o["px"], q, now)

    def _fill(self, is_buy: bool, px: float, sz: float, now: float):
        notional = px * sz
        fee = fee_per_fill(notional)
        self.pos += sz if is_buy else -sz
        self.cash += -notional if is_buy else notional
        self.cash -= fee
        self.fees += fee
        self.volume += notional
        self.n_fills += 1
        mid = self.book.mid if self.book else px
        self.max_abs_pos_usd = max(self.max_abs_pos_usd, abs(self.pos) * mid)
        self.pending_marks.append({"t": now, "buy": is_buy, "px": px, "n": notional})
        o = self.orders[is_buy]
        if o is not None:
            o["rem"] -= sz
            if o["rem"] <= EPS * max(1.0, o["sz"]):
                self.orders[is_buy] = None

    def _markouts(self, mid: float, now: float):
        keep = []
        for m in self.pending_marks:
            for h in (10, 60):
                key = f"m{h}"
                if key not in m and now >= m["t"] + h:
                    edge = (mid - m["px"]) / m["px"] if m["buy"] else (m["px"] - mid) / m["px"]
                    m[key] = edge
                    self.marks[h].append((edge, m["n"]))
            if "m60" not in m:
                keep.append(m)
        self.pending_marks = keep

    # ---- results ---------------------------------------------------------
    def result(self) -> dict:
        mid = self.book.mid if self.book else 0.0
        equity = self.cash + self.pos * mid
        hours = max((self._last_t or 0) - (self.started or 0), 1e-9) / 3600
        cost = self.capital - equity
        out = {
            "name": self.name, "coin": self.coin, "hours": round(hours, 3), "fills": self.n_fills,
            "volume_usd": round(self.volume, 2), "volume_per_hour": round(self.volume / hours, 2),
            "fees_usd": round(self.fees, 4), "equity_change_usd": round(equity - self.capital, 4),
            "cost_pct_of_volume": round(cost / self.volume * 100, 5) if self.volume else None,
            "trading_pnl_excl_fees_usd": round(equity - self.capital + self.fees, 4),
            "open_position_usd": round(self.pos * mid, 2), "max_abs_position_usd": round(self.max_abs_pos_usd, 2),
            "actions": self.actions, "actions_per_hour": round(self.actions / hours, 1), "post_only_rejects": self.rejects,
            "skipped_requotes": self.skipped_requotes,
            "paused_share": round(self.paused_s / (hours * 3600), 3) if hours > 0 else None,
        }
        for h in (10, 60):
            xs = self.marks[h]
            w = sum(n for _, n in xs)
            out[f"markout_{h}s_bps"] = round(sum(e * n for e, n in xs) / w * 1e4, 3) if w else None
        return out


class SideConvention:
    """Learns whether the trade feed's 'B' means a taker buy, by comparing trade prices to the book."""

    def __init__(self):
        self.votes = {"B_buy": 0, "B_sell": 0}

    def taker_buy(self, side: str, px: float, book: Optional[Book]) -> bool:
        if book is not None:
            if px >= book.ask:
                self.votes["B_buy" if side == "B" else "B_sell"] += 1
            elif px <= book.bid:
                self.votes["B_sell" if side == "B" else "B_buy"] += 1
        b_is_buy = self.votes["B_buy"] >= self.votes["B_sell"]
        return (side == "B") == b_is_buy


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--coins", default="BTC,ETH,SOL,HYPE,XRP,DOGE")
    ap.add_argument("--hours", type=float, default=3.0)
    ap.add_argument("--capital", type=float, default=150.0)
    ap.add_argument("--order-usd", type=float, default=60.0)
    ap.add_argument("--max-pos-usd", type=float, default=300.0)
    ap.add_argument("--latency", type=float, default=0.25)
    ap.add_argument("--out", default="paper_result.json")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    szd = fetch_sz_decimals()
    coins = [c for c in args.coins.split(",") if c in szd]
    variants = {
        "base": Config(order_usd=args.order_usd, max_pos_usd=args.max_pos_usd),
        "nopause": Config(order_usd=args.order_usd, max_pos_usd=args.max_pos_usd, pause_move_bps=1e9),
        "skew2": Config(order_usd=args.order_usd, max_pos_usd=args.max_pos_usd, skew_ticks_per_order=2),
    }
    engines: Dict[str, List[PaperCoin]] = {
        c: [PaperCoin(c, cfg, args.capital, szd[c], args.latency, f"{c}:{v}") for v, cfg in variants.items()] for c in coins
    }
    conv = {c: SideConvention() for c in coins}
    lock = threading.Lock()

    def on_book(coin, book):
        now = time.time()
        with lock:
            for e in engines.get(coin, []):
                e.on_book(book, now)

    def on_trade(coin, px, sz, side, now):
        with lock:
            es = engines.get(coin, [])
            if not es:
                return
            tb = conv[coin].taker_buy(side, px, es[0].book)
            for e in es:
                e.on_trade(px, sz, tb, now)

    feed = Feed(coins, on_book=on_book, on_trade=on_trade, url=MAINNET_WS)
    feed.start()
    t_end = time.time() + args.hours * 3600
    next_save = time.time() + 600

    def snapshot(final=False):
        with lock:
            res = {"final": final, "ts": time.time(), "args": vars(args), "variants": {k: asdict(v) for k, v in variants.items()},
                   "reconnects": feed.reconnects, "side_votes": {c: conv[c].votes for c in coins},
                   "results": [e.result() for es in engines.values() for e in es]}
        with open(args.out, "w") as f:
            json.dump(res, f, indent=1)
        return res

    while time.time() < t_end:
        time.sleep(30)
        with lock:
            line = " | ".join(
                f"{e.name} vol ${e.volume:,.0f} fills {e.n_fills} eq {e.cash + e.pos * (e.book.mid if e.book else 0) - e.capital:+.2f}"
                for es in engines.values() for e in es if e.name.endswith(":base"))
        log.info(line)
        if time.time() >= next_save:
            snapshot()
            next_save = time.time() + 600
    feed.stop()
    res = snapshot(final=True)
    for r in res["results"]:
        log.info(json.dumps(r))


if __name__ == "__main__":
    main()
