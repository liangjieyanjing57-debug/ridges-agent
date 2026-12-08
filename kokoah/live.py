"""Live maker bot for the Kokoah subnet test. You start it yourself; it trades your Hyperliquid account.

What it does
- Keeps at most one post-only bid and one post-only ask on one coin, at the best price (one tick inside
  when the spread is wide), each carrying Kokoah's builder code so the fills count for the subnet.
- Never lets the position exceed --max-pos-usd. The side that adds to the position steps back as
  inventory grows; after a sudden move only the side that reduces the position stays.
- Every 30 s it measures cost = (equity at start - equity now) / traded volume, using Hyperliquid's own
  account value (all fees, funding and open-position value included).
- Stops by itself when: cost > --stop-cost-pct after --min-volume of trading, or the loss reaches
  --max-loss-usd, or --hours pass, or no builder fee shows up on the fills (the trades would not count).
- On stop (or Ctrl+C) it cancels its orders and closes the position, first with post-only orders,
  then, if needed, with one immediate reduce-only order.
- A dead-man switch on Hyperliquid cancels open orders within 90 s if this program dies or the computer sleeps.

The trading key is an API wallet (it can trade but cannot withdraw). It is read from a file only you
create; it is never printed or sent anywhere except as signatures to Hyperliquid.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import signal
import stat
import sys
import time
from dataclasses import asdict
from typing import Dict, List, Optional

from .feed import MAINNET_WS, TESTNET_WS, Feed
from .strategy import (KOKOAH_BUILDER, KOKOAH_FEE_TENTHS_BPS, MIN_ORDER_USD, Config, PauseGuard,
                       desired_quotes, round_px, round_sz)

HARD_MAX_POS_USD = 2000.0
HARD_MAX_ORDER_USD = 500.0
HARD_MAX_LEVERAGE = 10
STATE_DIR = os.path.expanduser("~/.kokoah_bot")
log = logging.getLogger("live")


def load_key(path: str) -> str:
    path = os.path.expanduser(path)
    st = os.stat(path)
    if st.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise SystemExit(f"鍵ファイルを他人が読める状態です。次を実行してから再開: chmod 600 {path}")
    key = open(path).read().strip()
    if not re.fullmatch(r"(0x)?[0-9a-fA-F]{64}", key):
        raise SystemExit("鍵ファイルの中身がAPIウォレットの秘密鍵の形（16進64文字）ではありません。")
    return key if key.startswith("0x") else "0x" + key


def now_ms() -> int:
    return int(time.time() * 1000)


class Bot:
    def __init__(self, args, info=None, exchange=None, feed=None):
        self.args = args
        self.coin = args.coin
        self.addr = args.address.lower()
        self.testnet = args.testnet
        self.builder = None if args.no_builder else {"b": KOKOAH_BUILDER, "f": KOKOAH_FEE_TENTHS_BPS}
        self.cfg = Config(order_usd=min(args.order_usd, HARD_MAX_ORDER_USD),
                          max_pos_usd=min(args.max_pos_usd, HARD_MAX_POS_USD))
        self.leverage = min(args.leverage, HARD_MAX_LEVERAGE)
        if info is None or exchange is None:
            import eth_account
            from hyperliquid.exchange import Exchange
            from hyperliquid.info import Info
            from hyperliquid.utils import constants
            base = constants.TESTNET_API_URL if self.testnet else constants.MAINNET_API_URL
            wallet = eth_account.Account.from_key(load_key(args.key_file))
            self.agent_addr = wallet.address.lower()
            info = Info(base, skip_ws=True)
            exchange = Exchange(wallet, base, account_address=self.addr)
        else:
            self.agent_addr = getattr(args, "agent_address", "0xagent").lower()
        self.info, self.ex = info, exchange
        self.feed = feed
        meta = self.info.meta()
        uni = {u["name"]: u for u in meta["universe"]}
        if self.coin not in uni:
            raise SystemExit(f"{self.coin} はHyperliquidの銘柄にありません。")
        self.szd = int(uni[self.coin]["szDecimals"])
        self.orders: Dict[bool, Optional[dict]] = {True: None, False: None}
        self.stop_reason: Optional[str] = None
        self.equity_start: Optional[float] = None
        self.start_ms: Optional[int] = None
        self.pos = 0.0
        self.equity = 0.0
        self.last_status: dict = {}
        self.errors = 0
        self.actions = 0
        self.bucket = float(args.max_actions_per_min) / 2
        self.bucket_t: Optional[float] = None

    def take_tokens(self, n: int, now: float) -> bool:
        """Hyperliquid limits how many orders/cancels an account may send; spend at most --max-actions-per-min."""
        rate = self.args.max_actions_per_min / 60.0
        cap = max(4.0, self.args.max_actions_per_min / 2)
        if self.bucket_t is not None:
            self.bucket = min(cap, self.bucket + (now - self.bucket_t) * rate)
        self.bucket_t = now
        if self.bucket >= n:
            self.bucket -= n
            self.actions += n
            return True
        return False

    # ---- account reads -------------------------------------------------------
    def state(self):
        st = self.info.user_state(self.addr)
        pos = 0.0
        for p in st.get("assetPositions", []):
            if p["position"]["coin"] == self.coin:
                pos = float(p["position"]["szi"])
        return pos, float(st["marginSummary"]["accountValue"]), st

    def max_builder_fee(self) -> int:
        return int(self.info.post("/info", {"type": "maxBuilderFee", "user": self.addr, "builder": KOKOAH_BUILDER}) or 0)

    def fills_since(self, start: int) -> List[dict]:
        seen, out, t = set(), [], start
        for _ in range(50):
            batch = self.info.user_fills_by_time(self.addr, t) or []
            for f in batch:
                key = (f.get("tid"), f.get("oid"), f.get("time"), f.get("px"), f.get("sz"))
                if key in seen or f.get("coin") != self.coin:
                    continue
                seen.add(key)
                out.append(f)
            if len(batch) < 2000:
                break
            t = max(int(f["time"]) for f in batch)
        return out

    # ---- checks --------------------------------------------------------------
    def check(self, strict: bool) -> bool:
        ok = True
        pos, eq, st = self.state()
        print(f"口座: {self.addr}  口座価値 ${eq:,.2f}  {self.coin} の持ち高 {pos}")
        if eq < 20:
            print("× 口座価値が$20未満です。入金を確認してください。"); ok = False
        try:
            agents = self.info.extra_agents(self.addr) or []
            names = {a.get("address", "").lower(): a.get("name") for a in agents}
            if self.agent_addr in names:
                print(f"○ このボット用のAPIウォレット {self.agent_addr} は承認済み（名前: {names[self.agent_addr]}）")
            else:
                print(f"× APIウォレット {self.agent_addr} が口座 {self.addr} に承認されていません。"); ok = False
        except Exception as e:
            print(f"△ APIウォレットの承認状況を読めませんでした: {e}")
        if self.builder:
            mbf = self.max_builder_fee()
            if mbf >= KOKOAH_FEE_TENTHS_BPS:
                print(f"○ Kokoahの手数料の承認あり（上限 {mbf/1000:.3f}%）")
            else:
                print("× Kokoahの手数料が未承認です。KokoahのEnable tradingで承認してください。"); ok = False
        else:
            print("△ ビルダーコードなしで動かします（テストネット用）。この取引はKokoahに数えられません。")
        others = [p["position"]["coin"] for p in st.get("assetPositions", [])
                  if p["position"]["coin"] != self.coin and float(p["position"].get("szi", 0) or 0) != 0]
        if others:
            print(f"{'×' if strict else '△'} 他の銘柄の持ち高があります（{', '.join(others)}）。その値動きでコストの計測が狂うので、閉じてから始めてください。")
            if strict and not self.args.allow_existing_position:
                ok = False
        if strict and abs(pos) > 0 and not self.args.allow_existing_position:
            print("× すでに持ち高があります。測定をきれいにするため、持ち高ゼロから始めてください。"); ok = False
        return ok

    # ---- orders --------------------------------------------------------------
    def _resp_status(self, resp) -> dict:
        if not isinstance(resp, dict) or resp.get("status") != "ok":
            return {"error": str(resp)[:300]}
        sts = ((resp.get("response") or {}).get("data") or {}).get("statuses") or [{}]
        return sts[0] if isinstance(sts[0], dict) else {"other": sts[0]}

    def place(self, is_buy: bool, px: float, sz: float, tif: str = "Alo", reduce_only: bool = False) -> Optional[int]:
        builder = dict(self.builder) if self.builder else None
        try:
            resp = self.ex.order(self.coin, is_buy, sz, px, {"limit": {"tif": tif}}, reduce_only=reduce_only, builder=builder)
        except Exception as e:
            self.errors += 1
            log.warning("order failed: %s", e)
            return None
        st = self._resp_status(resp)
        if "resting" in st:
            return int(st["resting"]["oid"])
        if "filled" in st:
            return None
        msg = st.get("error", str(st))
        if "Post only" not in msg:
            self.errors += 1
            log.warning("order rejected: %s", msg)
        return None

    def cancel(self, oid: int):
        try:
            self.ex.cancel(self.coin, oid)
        except Exception as e:
            log.warning("cancel failed: %s", e)

    def cancel_all(self):
        try:
            oo = [o for o in (self.info.open_orders(self.addr) or []) if o.get("coin") == self.coin]
            if oo:
                self.ex.bulk_cancel([{"coin": self.coin, "oid": int(o["oid"])} for o in oo])
        except Exception as e:
            log.warning("cancel all failed: %s", e)
        self.orders = {True: None, False: None}

    def reconcile(self):
        try:
            open_ids = {int(o["oid"]) for o in (self.info.open_orders(self.addr) or []) if o.get("coin") == self.coin}
        except Exception as e:
            log.warning("open orders read failed: %s", e)
            return
        for side in (True, False):
            o = self.orders[side]
            if o is not None and o["oid"] not in open_ids:
                self.orders[side] = None
        tracked = {o["oid"] for o in self.orders.values() if o is not None}
        stray = sorted(open_ids - tracked)
        if stray:
            try:
                self.ex.bulk_cancel([{"coin": self.coin, "oid": oid} for oid in stray])
            except Exception as e:
                log.warning("stray cancel failed: %s", e)

    def quote_once(self, book, paused: bool, now: float):
        want = {q.is_buy: q for q in desired_quotes(book, self.pos, self.cfg, self.szd, paused)}
        for side in (True, False):
            cur, w = self.orders[side], want.get(side)
            if w is None:
                if cur is not None and self.take_tokens(1, now):
                    self.cancel(cur["oid"])
                    self.orders[side] = None
                continue
            if cur is not None and abs(cur["px"] - w.px) < 1e-12 and abs(cur["sz"] - w.sz) <= 0.25 * w.sz:
                continue
            if cur is not None and now - cur["t"] < self.cfg.requote_min_s:
                continue
            if not self.take_tokens(2 if cur is not None else 1, now):
                continue
            if cur is not None:
                self.cancel(cur["oid"])
                self.orders[side] = None
            oid = self.place(side, w.px, w.sz)
            if oid is not None:
                self.orders[side] = {"oid": oid, "px": w.px, "sz": w.sz, "t": now}

    def flatten(self, wait_s: float = 120.0):
        self.cancel_all()
        t_end = time.time() + wait_s
        oid = None
        while time.time() < t_end:
            self.pos, self.equity, _ = self.state()
            if abs(self.pos) == 0:
                break
            book = self.feed.latest(self.coin) if self.feed else None
            if book is None:
                time.sleep(1)
                continue
            if oid is not None:
                self.cancel(oid)
            is_buy = self.pos < 0
            px = book.bid if is_buy else book.ask
            sz = round_sz(abs(self.pos), self.szd)
            if sz <= 0:
                break
            oid = self.place(is_buy, px, sz, tif="Alo", reduce_only=True)
            time.sleep(3)
        if oid is not None:
            self.cancel(oid)
        self.pos, self.equity, _ = self.state()
        if abs(self.pos) > 0:
            book = self.feed.latest(self.coin) if self.feed else None
            if book is not None:
                is_buy = self.pos < 0
                px = round_px(book.ask * 1.003 if is_buy else book.bid * 0.997, self.szd, down=not is_buy)
                self.place(is_buy, px, round_sz(abs(self.pos), self.szd), tif="Ioc", reduce_only=True)
                time.sleep(2)
        self.cancel_all()
        self.pos, self.equity, _ = self.state()

    # ---- measurement -----------------------------------------------------------
    def measure(self) -> dict:
        fills = self.fills_since(self.start_ms)
        vol = sum(float(f["px"]) * float(f["sz"]) for f in fills)
        hl_fee = sum(float(f.get("fee", 0)) for f in fills)
        b_fee = sum(float(f.get("builderFee", 0) or 0) for f in fills)
        taker = sum(float(f["px"]) * float(f["sz"]) for f in fills if f.get("crossed"))
        cost = (self.equity_start or 0) - self.equity
        s = {
            "time": time.strftime("%Y-%m-%d %H:%M:%S"), "coin": self.coin, "fills": len(fills),
            "volume_usd": round(vol, 2), "equity_start": round(self.equity_start or 0, 4), "equity_now": round(self.equity, 4),
            "cost_usd": round(cost, 4), "cost_pct_of_volume": round(cost / vol * 100, 5) if vol else None,
            "hl_fees_usd": round(hl_fee, 4), "kokoah_fees_usd": round(b_fee, 4), "taker_volume_usd": round(taker, 2),
            "position": self.pos, "errors": self.errors, "actions": self.actions,
            "hours": round((now_ms() - self.start_ms) / 3.6e6, 3),
        }
        self.last_status = s
        return s

    def should_stop(self, s: dict, now: float, t_end: float) -> Optional[str]:
        a = self.args
        if s["volume_usd"] >= a.min_volume and s["cost_pct_of_volume"] is not None and s["cost_pct_of_volume"] > a.stop_cost_pct:
            return f"コストが取引高の{s['cost_pct_of_volume']:.4f}%で、上限{a.stop_cost_pct}%を超えた"
        if s["cost_usd"] >= a.max_loss_usd:
            return f"損失が${s['cost_usd']:.2f}で、上限${a.max_loss_usd}に達した"
        if self.builder and s["fills"] >= 5 and s["kokoah_fees_usd"] <= 0:
            return "約定にKokoahの手数料が付いていない（この取引はサブネットに数えられない）"
        if now >= t_end:
            return "予定の時間が終わった"
        return None

    # ---- main loop ---------------------------------------------------------------
    def run(self):
        if not self.check(strict=True):
            raise SystemExit("準備が整っていないので開始しません。")
        os.makedirs(STATE_DIR, exist_ok=True)
        try:
            self.ex.update_leverage(self.leverage, self.coin, is_cross=True)
        except Exception as e:
            log.warning("leverage update failed: %s", e)
        self.cancel_all()
        self.pos, self.equity, _ = self.state()
        self.equity_start = self.equity
        self.start_ms = now_ms()
        run_id = time.strftime("%Y%m%d-%H%M%S")
        state_path = os.path.join(STATE_DIR, f"run-{run_id}.json")
        if self.feed is None:
            self.feed = Feed([self.coin], url=TESTNET_WS if self.testnet else MAINNET_WS, want_trades=False)
            self.feed.start()
        guard = PauseGuard(self.cfg)
        t_end = time.time() + self.args.hours * 3600
        last_state = last_oo = last_measure = last_deadman = 0.0
        print(f"開始: {self.coin} 1注文${self.cfg.order_usd:.0f} 持ち高上限${self.cfg.max_pos_usd:.0f} "
              f"停止条件: コスト>{self.args.stop_cost_pct}%（取引高${self.args.min_volume:,.0f}以降） / 損失${self.args.max_loss_usd} / {self.args.hours}時間")

        def on_signal(signum, frame):
            self.stop_reason = self.stop_reason or "手動で止めた（Ctrl+C）"
        signal.signal(signal.SIGINT, on_signal)
        signal.signal(signal.SIGTERM, on_signal)
        try:
            while self.stop_reason is None:
                now = time.time()
                if now - last_deadman > 30:
                    try:
                        self.ex.schedule_cancel(now_ms() + 90_000)
                    except Exception as e:
                        log.warning("dead-man switch failed: %s", e)
                    last_deadman = now
                book = self.feed.latest(self.coin)
                if book is None or now - book.ts > 10:
                    if any(self.orders.values()):
                        self.cancel_all()
                    time.sleep(1)
                    continue
                if now - last_state > 1.0:
                    try:
                        self.pos, self.equity, _ = self.state()
                    except Exception as e:
                        log.warning("state read failed: %s", e)
                    last_state = now
                if now - last_oo > 3.0:
                    self.reconcile()
                    last_oo = now
                paused = guard.update(book.mid, now)
                self.quote_once(book, paused, now)
                if now - last_measure > 30:
                    s = self.measure()
                    with open(state_path, "w") as f:
                        json.dump({"args": {k: v for k, v in vars(self.args).items() if k != "key_file"}, "status": s}, f, indent=1)
                    print(f"[{s['time']}] 取引高 ${s['volume_usd']:,.0f}  約定{s['fills']}回  コスト ${s['cost_usd']:.2f}"
                          f" ({s['cost_pct_of_volume'] if s['cost_pct_of_volume'] is not None else '-'}%)  Kokoah手数料 ${s['kokoah_fees_usd']:.2f}  持ち高 {self.pos}")
                    self.stop_reason = self.should_stop(s, now, t_end)
                    last_measure = now
                time.sleep(self.args.loop_s)
        finally:
            print(f"停止理由: {self.stop_reason or '不明'}。注文を取り消し、持ち高を閉じます…")
            try:
                self.flatten()
            finally:
                try:
                    self.ex.schedule_cancel(None)
                except Exception:
                    pass
                s = self.measure()
                s["stop_reason"] = self.stop_reason
                with open(state_path, "w") as f:
                    json.dump({"args": {k: v for k, v in vars(self.args).items() if k != "key_file"}, "status": s}, f, indent=1)
                print(json.dumps(s, ensure_ascii=False, indent=1))
                verdict = "合格（規模を上げてよい水準）" if (s["cost_pct_of_volume"] is not None and s["cost_pct_of_volume"] <= self.args.stop_cost_pct and s["volume_usd"] >= self.args.min_volume) else "不合格または取引高不足"
                print(f"結果: 取引高 ${s['volume_usd']:,.0f} / コスト {s['cost_pct_of_volume']}% → {verdict}")
                print(f"記録: {state_path}")


def build_parser():
    ap = argparse.ArgumentParser(description="Kokoah maker bot (post-only, position-capped)")
    ap.add_argument("command", choices=["check", "run"])
    ap.add_argument("--address", required=True, help="Hyperliquidの口座（メインウォレット）のアドレス 0x...")
    ap.add_argument("--key-file", default=os.path.join(STATE_DIR, "agent_key"))
    ap.add_argument("--coin", default="BTC")
    ap.add_argument("--order-usd", type=float, default=40.0)
    ap.add_argument("--max-pos-usd", type=float, default=200.0)
    ap.add_argument("--leverage", type=int, default=5)
    ap.add_argument("--hours", type=float, default=24.0)
    ap.add_argument("--stop-cost-pct", type=float, default=0.06)
    ap.add_argument("--min-volume", type=float, default=10000.0)
    ap.add_argument("--max-loss-usd", type=float, default=15.0)
    ap.add_argument("--loop-s", type=float, default=0.5)
    ap.add_argument("--max-actions-per-min", type=float, default=60.0)
    ap.add_argument("--testnet", action="store_true")
    ap.add_argument("--no-builder", action="store_true")
    ap.add_argument("--allow-existing-position", action="store_true")
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.testnet and not args.no_builder:
        print("テストネットではKokoahの手数料承認がないため、ビルダーコードを外して動かします。")
        args.no_builder = True
    bot = Bot(args)
    if args.command == "check":
        ok = bot.check(strict=False)
        sys.exit(0 if ok else 1)
    bot.run()


if __name__ == "__main__":
    main()
