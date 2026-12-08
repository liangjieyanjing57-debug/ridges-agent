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
from .strategy import Book, Config, PauseGuard, ToxicGuard, desired_quotes, fee_per_fill

EPS = 1e-9
log = logging.getLogger("paper")


def fetch_sz_decimals(url: str = "https://api.hyperliquid.xyz/info") -> Dict[str, int]:
    req = urllib.request.Request(url, data=json.dumps({"type": "meta"}).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        meta = json.loads(r.read().decode())
    return {u["name"]: int(u["szDecimals"]) for u in meta["universe"] if not u.get("isDelisted")}


class PaperCoin:
    """One simulated bot on one coin. Orders and cancels both take `latency_s` to reach the exchange: an order is not
    fillable before then, and an order we cancel stays fillable until then."""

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
        self.cur: Dict[bool, Optional[dict]] = {True: None, False: None}   # the order we want resting on each side
        self.live: Dict[bool, List[dict]] = {True: [], False: []}         # what the exchange still holds (incl. cancels in flight)
        self.last_requote = {True: 0.0, False: 0.0}
        self.guard = PauseGuard(cfg)
        self.tox = ToxicGuard(cfg)
        self.book: Optional[Book] = None
        self.started = None
        self.paused_s = 0.0
        self.blocked_s = {True: 0.0, False: 0.0}
        self._prev_state = (False, False, False)  # paused, block_bid, block_ask during the interval that just ended
        self._last_t = None
        self.pending_marks: List[dict] = []
        self.marks = {10: [], 60: []}
        self.apm = max_actions_per_min
        self.bucket = max_actions_per_min / 2
        self.bucket_t = None
        self.skipped_requotes = 0

    @property
    def orders(self) -> Dict[bool, Optional[dict]]:
        return self.cur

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

    # ---- order lifecycle -------------------------------------------------
    def _cancel(self, side: bool, now: float):
        o = self.cur[side]
        if o is not None:
            o["cancel_at"] = now + self.latency
            self.cur[side] = None

    def _drop(self, side: bool, o: dict):
        self.live[side] = [x for x in self.live[side] if x is not o]
        if self.cur[side] is o:
            self.cur[side] = None

    def _expire(self, now: float):
        for side in (True, False):
            for o in list(self.live[side]):
                if o["cancel_at"] is not None and now >= o["cancel_at"]:
                    self._drop(side, o)

    def _activate(self, now: float):
        b = self.book
        for side in (True, False):
            for o in list(self.live[side]):
                if o["active"] or now < o["active_at"]:
                    continue
                if (side and o["px"] >= b.ask - EPS) or ((not side) and o["px"] <= b.bid + EPS):
                    self._drop(side, o)  # post-only order would have crossed: the exchange rejects it
                    self.rejects += 1
                    continue
                o["active"] = True

    # ---- market events -------------------------------------------------
    def on_book(self, book: Book, now: float):
        if self.started is None:
            self.started = now
        if self._last_t is not None:
            dt = now - self._last_t
            p, bb, ba = self._prev_state
            if p:
                self.paused_s += dt
            if bb:
                self.blocked_s[True] += dt
            if ba:
                self.blocked_s[False] += dt
        self._last_t = now
        self.book = book
        paused = self.guard.update(book.mid, now)
        self._expire(now)
        self._activate(now)
        self._markouts(book.mid, now)
        bb, ba = self.tox.sides(book, now) if self.tox.active else (False, False)
        self._prev_state = (paused, bb, ba)
        want = {q.is_buy: q for q in desired_quotes(book, self.pos, self.cfg, self.szd, paused, bb, ba)}
        for side in (True, False):
            cur, w = self.cur[side], want.get(side)
            if w is None:
                if cur is not None and self._tokens(1, now):
                    self._cancel(side, now)
                    self.actions += 1
                continue
            if cur is not None and abs(cur["px"] - w.px) < EPS and abs(cur["rem"] - w.sz) <= 0.25 * w.sz:
                continue
            if cur is not None and now - self.last_requote[side] < self.cfg.requote_min_s:
                continue
            if not self._tokens(2 if cur is not None else 1, now):
                continue
            if cur is not None:
                self._cancel(side, now)
            levels = book.bids if side else book.asks
            queue = 0.0
            for px, sz in levels:
                if abs(px - w.px) < EPS:
                    queue = sz
                    break
            o = {"px": w.px, "sz": w.sz, "rem": w.sz, "queue": queue, "active_at": now + self.latency, "active": False,
                 "cancel_at": None}
            self.live[side].append(o)
            self.cur[side] = o
            self.actions += 2 if cur is not None else 1
            self.last_requote[side] = now

    def on_trade(self, px: float, sz: float, taker_buy: bool, now: float):
        self.tox.on_trade(sz, taker_buy, now)
        if self.book is None:
            return
        self._expire(now)
        self._activate(now)
        side = False if taker_buy else True  # a taker buy hits our ask; a taker sell hits our bid
        for o in list(self.live[side]):
            if not o["active"]:
                continue
            through = (px < o["px"] - EPS) if side else (px > o["px"] + EPS)
            at = abs(px - o["px"]) < EPS
            if through:
                self._fill(side, o, o["rem"], now)
            elif at:
                o["queue"] -= sz
                if o["queue"] < 0:
                    q = min(o["rem"], -o["queue"])
                    o["queue"] = 0.0
                    self._fill(side, o, q, now)

    def _fill(self, is_buy: bool, o: dict, sz: float, now: float):
        px = o["px"]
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
        o["rem"] -= sz
        if o["rem"] <= EPS * max(1.0, o["sz"]):
            self._drop(is_buy, o)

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
        secs = max((self._last_t or 0) - (self.started or 0), 1e-9)
        hours = secs / 3600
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
            "paused_share": round(self.paused_s / secs, 3),
            "bid_blocked_share": round(self.blocked_s[True] / secs, 3),
            "ask_blocked_share": round(self.blocked_s[False] / secs, 3),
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


VARIANTS = {
    # name: overrides on top of --order-usd / --max-pos-usd
    "base": {},
    "nopause": {"pause_move_bps": 1e9},
    "skew2": {"skew_ticks_per_order": 2},
    "cap120": {"max_pos_usd": 120.0},
    "pause2": {"pause_move_bps": 2.0, "pause_window_s": 2.0, "pause_s": 3.0},
    "imb1_50": {"imb_levels": 1, "imb_threshold": 0.5},
    "imb1_30": {"imb_levels": 1, "imb_threshold": 0.3},
    "imb3_30": {"imb_levels": 3, "imb_threshold": 0.3},
    "flow": {"flow_window_s": 1.0, "flow_ratio": 0.5, "flow_hold_s": 1.0},
    "combo": {"imb_levels": 1, "imb_threshold": 0.5, "flow_window_s": 1.0, "flow_ratio": 0.5, "flow_hold_s": 1.0,
              "max_pos_usd": 120.0},
}


def build_variants(names: List[str], order_usd: float, max_pos_usd: float) -> Dict[str, Config]:
    out = {}
    for n in names:
        if n not in VARIANTS:
            raise SystemExit(f"unknown variant {n}; known: {', '.join(VARIANTS)}")
        kw = {"order_usd": order_usd, "max_pos_usd": max_pos_usd}
        kw.update(VARIANTS[n])
        out[n] = Config(**kw)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--coins", default="BTC,ETH,SOL,HYPE,XRP,DOGE")
    ap.add_argument("--hours", type=float, default=3.0)
    ap.add_argument("--capital", type=float, default=150.0)
    ap.add_argument("--order-usd", type=float, default=60.0)
    ap.add_argument("--max-pos-usd", type=float, default=300.0)
    ap.add_argument("--latency", type=float, default=0.25)
    ap.add_argument("--max-actions-per-min", type=float, default=60.0)
    ap.add_argument("--variants", default="base,nopause,skew2")
    ap.add_argument("--save-every", type=float, default=600.0, help="seconds between snapshots of the results file")
    ap.add_argument("--out", default="paper_result.json")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    szd = fetch_sz_decimals()
    coins = [c for c in args.coins.split(",") if c in szd]
    variants = build_variants([v for v in args.variants.split(",") if v], args.order_usd, args.max_pos_usd)
    engines: Dict[str, List[PaperCoin]] = {
        c: [PaperCoin(c, cfg, args.capital, szd[c], args.latency, f"{c}:{v}", args.max_actions_per_min)
            for v, cfg in variants.items()] for c in coins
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
    t0 = time.time()
    t_end = t0 + args.hours * 3600
    next_save = t0 + args.save_every

    def snapshot(final=False):
        with lock:
            res = {"final": final, "ts": time.time(), "elapsed_h": round((time.time() - t0) / 3600, 3), "args": vars(args),
                   "variants": {k: asdict(v) for k, v in variants.items()},
                   "reconnects": feed.reconnects, "side_votes": {c: conv[c].votes for c in coins},
                   "results": [e.result() for es in engines.values() for e in es]}
        tmp = args.out + ".tmp"
        with open(tmp, "w") as f:
            json.dump(res, f, indent=1)
        os.replace(tmp, args.out)  # readers never see a half-written file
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
            next_save = time.time() + args.save_every
    feed.stop()
    res = snapshot(final=True)
    for r in res["results"]:
        log.info(json.dumps(r))


if __name__ == "__main__":
    main()
