"""Offline tests: quoting rules, paper fill model, and the live bot against a fake exchange."""
import math
import types
import unittest

from kokoah import live
from kokoah.paper import PaperCoin, TakerProbe, hl_fees, vwap_take
from kokoah.strategy import (HL_MAKER_FEE, KOKOAH_BUILDER, KOKOAH_FEE, Book, Config, ToxicGuard, book_imbalance,
                             desired_quotes, price_tick, round_px, round_sz)


class StrategyTests(unittest.TestCase):
    def test_ticks(self):
        self.assertEqual(float(price_tick(91234.5, 5)), 1.0)
        self.assertAlmostEqual(float(price_tick(3123.4, 4)), 0.1)
        self.assertAlmostEqual(float(price_tick(0.15234, 0)), 1e-5)
        self.assertAlmostEqual(float(price_tick(23.456, 2)), 0.001)
        self.assertEqual(round_px(91234.7, 5, down=True), 91234.0)
        self.assertEqual(round_px(91234.2, 5, down=False), 91235.0)
        self.assertEqual(round_sz(0.0012349, 5), 0.00123)

    def book(self, bid=91000.0, ask=91001.0):
        return Book(bid, ask, 1.0, 1.0, 0.0, [(bid, 1.0)], [(ask, 1.0)])

    def test_flat_quotes_both_sides_at_touch(self):
        q = desired_quotes(self.book(), 0.0, Config(order_usd=60, max_pos_usd=300), 5, paused=False)
        self.assertEqual(len(q), 2)
        bid = [x for x in q if x.is_buy][0]
        ask = [x for x in q if not x.is_buy][0]
        self.assertEqual(bid.px, 91000.0)
        self.assertEqual(ask.px, 91001.0)
        self.assertTrue(10 <= bid.px * bid.sz <= 60.01)

    def test_long_inventory_backs_off_bid_and_caps(self):
        cfg = Config(order_usd=60, max_pos_usd=300)
        pos = 120 / 91000.5
        q = {x.is_buy: x for x in desired_quotes(self.book(), pos, cfg, 5, paused=False)}
        self.assertEqual(q[True].px, 91000.0 - 2)
        self.assertEqual(q[False].px, 91001.0)
        pos_cap = 300 / 91000.5
        q = {x.is_buy: x for x in desired_quotes(self.book(), pos_cap, cfg, 5, paused=False)}
        self.assertNotIn(True, q)
        self.assertIn(False, q)

    def test_paused_keeps_only_reducing_side(self):
        cfg = Config(order_usd=60, max_pos_usd=300)
        q = desired_quotes(self.book(), 0.0, cfg, 5, paused=True)
        self.assertEqual(q, [])
        q = desired_quotes(self.book(), -60 / 91000.5, cfg, 5, paused=True)
        self.assertEqual([x.is_buy for x in q], [True])

    def test_wide_spread_improves_inside(self):
        q = {x.is_buy: x for x in desired_quotes(self.book(91000, 91005), 0.0, Config(), 5, paused=False)}
        self.assertEqual(q[True].px, 91001.0)
        self.assertEqual(q[False].px, 91004.0)


class FilterTests(unittest.TestCase):
    def test_imbalance_blocks_the_thin_side(self):
        cfg = Config(imb_levels=1, imb_threshold=0.5)
        g = ToxicGuard(cfg)
        heavy_bids = Book(100.0, 100.1, 9.0, 1.0, 0.0, [(100.0, 9.0)], [(100.1, 1.0)])
        self.assertAlmostEqual(book_imbalance(heavy_bids, 1), 0.8)
        self.assertEqual(g.sides(heavy_bids, 1.0), (False, True))   # asks about to be run over: pull the ask
        heavy_asks = Book(100.0, 100.1, 1.0, 9.0, 0.0, [(100.0, 1.0)], [(100.1, 9.0)])
        self.assertEqual(g.sides(heavy_asks, 1.0), (True, False))
        even = Book(100.0, 100.1, 5.0, 4.0, 0.0, [(100.0, 5.0)], [(100.1, 4.0)])
        self.assertEqual(g.sides(even, 1.0), (False, False))

    def test_flow_blocks_for_hold_time(self):
        cfg = Config(flow_window_s=1.0, flow_ratio=0.5, flow_hold_s=2.0)
        g = ToxicGuard(cfg)
        b = Book(100.0, 100.1, 4.0, 4.0, 0.0, [(100.0, 4.0)], [(100.1, 4.0)])
        g.on_trade(1.5, True, 10.0)
        self.assertEqual(g.sides(b, 10.1), (False, False))   # 1.5 < 0.5 x 4
        g.on_trade(1.0, True, 10.2)
        self.assertEqual(g.sides(b, 10.3), (False, True))    # 2.5 >= 2: buyers are eating the ask
        self.assertEqual(g.sides(b, 12.0), (False, True))    # trades left the window, but the hold lasts to 12.3
        self.assertEqual(g.sides(b, 12.4), (False, False))

    def test_blocked_side_is_not_quoted(self):
        b = Book(91000.0, 91001.0, 1.0, 1.0, 0.0, [(91000.0, 1.0)], [(91001.0, 1.0)])
        q = desired_quotes(b, 0.0, Config(), 5, paused=False, block_ask=True)
        self.assertEqual([x.is_buy for x in q], [True])
        q = desired_quotes(b, 0.0, Config(), 5, paused=False, block_bid=True, block_ask=True)
        self.assertEqual(q, [])


class PaperTests(unittest.TestCase):
    def test_prop_queue_moves_up_when_size_ahead_cancels(self):
        cfg = Config(order_usd=50, max_pos_usd=300, pause_move_bps=1e9, requote_min_s=0, improve_when_wide=False)
        e = PaperCoin("X", cfg, 100.0, 2, latency_s=0.0, queue_model="prop")
        b = Book(100.0, 100.1, 10.0, 10.0, 0.0, [(100.0, 10.0), (99.9, 5.0)], [(100.1, 10.0), (100.2, 5.0)])
        e.on_book(b, 1.0)
        e.on_book(b, 1.1)
        bid = e.cur[True]
        self.assertEqual(bid["queue"], 10.0)
        e.on_trade(100.0, 2.0, False, 1.2)            # 2 trades ahead of us: queue 8
        self.assertAlmostEqual(bid["queue"], 8.0)
        b2 = Book(100.0, 100.1, 4.0, 10.0, 0.0, [(100.0, 4.0), (99.9, 5.0)], [(100.1, 10.0), (100.2, 5.0)])
        e.on_book(b2, 1.3)                             # level 10 -> 4 with 2 traded: 4 cancelled out of 8 -> half of ours
        self.assertAlmostEqual(bid["queue"], 4.0)
        b3 = Book(100.0, 100.1, 10.0, 10.0, 0.0, [(100.0, 10.0), (99.9, 5.0)], [(100.1, 10.0), (100.2, 5.0)])
        e.on_book(b3, 1.4)                             # 6 more join behind us
        self.assertAlmostEqual(bid["queue"], 4.0)
        self.assertAlmostEqual(bid["behind"], 6.0)
        b4 = Book(100.0, 100.1, 5.0, 10.0, 0.0, [(100.0, 5.0), (99.9, 5.0)], [(100.1, 10.0), (100.2, 5.0)])
        e.on_book(b4, 1.5)                             # 5 cancel: 40% of them were ahead of us
        self.assertAlmostEqual(bid["queue"], 2.0)
        self.assertAlmostEqual(bid["behind"], 3.0)
        back = PaperCoin("X", cfg, 100.0, 2, latency_s=0.0, queue_model="back")
        back.on_book(b, 1.0)
        back.on_book(b, 1.1)
        back.on_trade(100.0, 2.0, False, 1.2)
        back.on_book(b2, 1.3)
        self.assertAlmostEqual(back.cur[True]["queue"], 8.0)

    def test_cancel_takes_latency_and_order_stays_fillable(self):
        cfg = Config(order_usd=50, max_pos_usd=300, pause_move_bps=1e9, requote_min_s=0, improve_when_wide=False,
                     imb_levels=1, imb_threshold=0.5)
        e = PaperCoin("X", cfg, 100.0, 2, latency_s=0.3)
        even = Book(100.0, 100.1, 5.0, 5.0, 0.0, [(100.0, 5.0)], [(100.1, 5.0)])
        e.on_book(even, 1.0)
        e.on_book(even, 1.4)  # both orders active now
        self.assertTrue(e.live[True][0]["active"])
        heavy_asks = Book(100.0, 100.1, 1.0, 9.0, 0.0, [(100.0, 1.0)], [(100.1, 9.0)])
        e.on_book(heavy_asks, 2.0)  # filter pulls the bid; the cancel lands at 2.3
        self.assertIsNone(e.cur[True])
        self.assertEqual(len(e.live[True]), 1)
        e.on_trade(99.9, 10.0, False, 2.1)  # sweep before the cancel lands: we still get filled
        self.assertGreater(e.pos, 0)
        pos = e.pos
        e2 = PaperCoin("X", cfg, 100.0, 2, latency_s=0.3)
        e2.on_book(even, 1.0)
        e2.on_book(even, 1.4)
        e2.on_book(heavy_asks, 2.0)
        e2.on_trade(99.9, 10.0, False, 2.35)  # sweep after the cancel landed: no fill
        self.assertEqual(e2.pos, 0.0)
        self.assertEqual(e2.live[True], [])
        self.assertGreater(pos, 0)


    def test_queue_and_through_fills(self):
        cfg = Config(order_usd=50, max_pos_usd=300, pause_move_bps=1e9, requote_min_s=0, improve_when_wide=False)
        e = PaperCoin("X", cfg, 100.0, 2, latency_s=0.0)
        b = Book(100.0, 100.1, 5.0, 5.0, 0.0, [(100.0, 5.0)], [(100.1, 5.0)])
        e.on_book(b, 1.0)
        e.on_book(b, 1.1)  # activates
        bid = e.orders[True]
        self.assertIsNotNone(bid)
        self.assertEqual(bid["queue"], 5.0)
        e.on_trade(100.0, 3.0, False, 1.2)  # taker sell 3 at our price: queue 5 -> 2
        self.assertEqual(e.n_fills, 0)
        e.on_trade(100.0, 2.1, False, 1.3)  # uses up the queue; 0.1 fills us
        self.assertEqual(e.n_fills, 1)
        self.assertAlmostEqual(e.pos, 0.1)
        e.on_trade(99.9, 10.0, False, 1.4)  # prints through our bid: rest fills at our price
        self.assertAlmostEqual(e.pos, bid["sz"])
        notional = 100.0 * bid["sz"]
        self.assertAlmostEqual(e.fees, notional * (HL_MAKER_FEE + KOKOAH_FEE))
        self.assertAlmostEqual(e.volume, notional)
        self.assertAlmostEqual(e.cash, 100.0 - notional - e.fees)


class MinerCreditTests(unittest.TestCase):
    def test_fills_against_miners_are_not_credited(self):
        cfg = Config(order_usd=50, max_pos_usd=300, pause_move_bps=1e9, requote_min_s=0, improve_when_wide=False)
        e = PaperCoin("X", cfg, 100.0, 2, latency_s=0.0)
        b = Book(100.0, 100.1, 5.0, 5.0, 0.0, [(100.0, 5.0)], [(100.1, 5.0)])
        e.on_book(b, 1.0)
        e.on_book(b, 1.1)
        e.on_trade(99.9, 10.0, False, 1.2, True)    # a miner sells through our bid: filled, but no credit
        e.on_book(b, 1.3)
        e.on_trade(100.2, 10.0, True, 1.4, False)   # someone else buys through our ask: credited
        r = e.result()
        self.assertAlmostEqual(r["vs_miner_share"], 0.5, places=2)
        self.assertGreater(r["cost_pct_of_credited_volume"], r["cost_pct_of_volume"])


class TakerProbeTests(unittest.TestCase):
    def test_vwap_and_round_trip_cost(self):
        self.assertAlmostEqual(vwap_take([(100.0, 5.0), (101.0, 5.0)], 500.0), 100.0)
        px = vwap_take([(100.0, 5.0), (101.0, 5.0)], 1005.0)   # 500 at 100 and 505 at 101
        self.assertAlmostEqual(px, 1005.0 / (5.0 + 5.0))
        self.assertIsNone(vwap_take([(100.0, 1.0)], 500.0))
        p = TakerProbe("xyz:SP500", 300.0, hold_s=0.3, every_s=10.0)
        b = Book(7000.0, 7000.7, 1.0, 1.0, 0.0, [(7000.0, 1.0)], [(7000.7, 1.0)])   # spread 1 bp
        p.on_book(b, 1.0)          # buy 300 at the ask
        p.on_book(b, 1.4)          # sell back at the bid: lose the spread over two legs -> 0.5 bp of volume
        r = p.result()
        self.assertEqual(r["round_trips"], 1)
        self.assertAlmostEqual(r["cost_ex_fees_bps"], 0.7 / 7000.0 / 2 * 1e4, places=3)
        self.assertAlmostEqual(r["fees_bps"], 4.5 + 0.9, places=6)

    def test_hip3_fees(self):
        self.assertEqual(hl_fees("BTC"), (0.00015, 0.00045))
        self.assertEqual(hl_fees("xyz:SP500"), (0.00003, 0.00009))
        e = PaperCoin("xyz:SP500", Config(), 100.0, 3)
        self.assertAlmostEqual(e.maker_fee, 0.00003)


class FakeInfo:
    def __init__(self):
        self.pos = 0.0
        self.equity = 150.0
        self.open = []
        self.fills = []
        self.mbf = 100

    def meta(self):
        return {"universe": [{"name": "BTC", "szDecimals": 5}]}

    def user_state(self, addr):
        ap = [{"position": {"coin": "BTC", "szi": str(self.pos)}}] if self.pos else []
        return {"assetPositions": ap, "marginSummary": {"accountValue": str(self.equity)}}

    def post(self, path, body):
        return self.mbf

    def extra_agents(self, addr):
        return [{"address": "0xagent", "name": "kokoah-bot"}]

    def open_orders(self, addr):
        return list(self.open)

    def user_fills_by_time(self, addr, t):
        return [f for f in self.fills if f["time"] >= t]


class FakeExchange:
    def __init__(self, info):
        self.info = info
        self.sent = []
        self.next_oid = 1

    def order(self, coin, is_buy, sz, px, order_type, reduce_only=False, builder=None):
        self.sent.append(("order", coin, is_buy, sz, px, order_type, reduce_only, builder))
        oid = self.next_oid
        self.next_oid += 1
        self.info.open.append({"coin": coin, "oid": oid})
        return {"status": "ok", "response": {"data": {"statuses": [{"resting": {"oid": oid}}]}}}

    def cancel(self, coin, oid):
        self.sent.append(("cancel", oid))
        self.info.open = [o for o in self.info.open if o["oid"] != oid]

    def bulk_cancel(self, reqs):
        for r in reqs:
            self.cancel(r["coin"], r["oid"])

    def update_leverage(self, lev, coin, is_cross=True):
        self.sent.append(("lev", lev))

    def schedule_cancel(self, t):
        self.sent.append(("deadman", t))


class FakeFeed:
    def __init__(self, book):
        self.book = book

    def latest(self, coin):
        return self.book


class LiveTests(unittest.TestCase):
    def make(self, **over):
        args = live.build_parser().parse_args(["run", "--address", "0xABC", "--order-usd", "40", "--max-pos-usd", "200"])
        args.agent_address = "0xagent"
        for k, v in over.items():
            setattr(args, k, v)
        info = FakeInfo()
        ex = FakeExchange(info)
        import time
        book = Book(91000.0, 91001.0, 1, 1, time.time(), [(91000.0, 1)], [(91001.0, 1)])
        bot = live.Bot(args, info=info, exchange=ex, feed=FakeFeed(book))
        return bot, info, ex, book

    def test_orders_are_post_only_with_kokoah_builder(self):
        bot, info, ex, book = self.make()
        bot.quote_once(book, paused=False, now=1.0)
        orders = [s for s in ex.sent if s[0] == "order"]
        self.assertEqual(len(orders), 2)
        for o in orders:
            self.assertEqual(o[5], {"limit": {"tif": "Alo"}})
            self.assertEqual(o[7], {"b": KOKOAH_BUILDER, "f": 45})
            self.assertLessEqual(o[3] * o[4], 40.01)

    def test_no_requote_when_unchanged_and_requote_when_moved(self):
        bot, info, ex, book = self.make()
        bot.quote_once(book, False, 1.0)
        n = len(ex.sent)
        bot.quote_once(book, False, 3.0)
        self.assertEqual(len(ex.sent), n)
        moved = Book(91005.0, 91006.0, 1, 1, book.ts, [(91005.0, 1)], [(91006.0, 1)])
        bot.quote_once(moved, False, 5.0)
        kinds = [s[0] for s in ex.sent[n:]]
        self.assertEqual(kinds.count("cancel"), 2)
        self.assertEqual(kinds.count("order"), 2)

    def test_stop_rules(self):
        bot, info, ex, book = self.make()
        bot.start_ms = 0
        bot.equity_start = 150.0
        a = bot.args
        s = {"volume_usd": 20000, "cost_pct_of_volume": 0.07, "cost_usd": 14, "fills": 100, "kokoah_fees_usd": 9}
        self.assertIn("コスト", bot.should_stop(s, 0, 1e18))
        s.update(cost_pct_of_volume=0.05)
        self.assertIsNone(bot.should_stop(s, 0, 1e18))
        s.update(cost_usd=a.max_loss_usd)
        self.assertIn("損失", bot.should_stop(s, 0, 1e18))
        s.update(cost_usd=1, kokoah_fees_usd=0)
        self.assertIn("Kokoah", bot.should_stop(s, 0, 1e18))
        s.update(volume_usd=5000, cost_pct_of_volume=0.5, kokoah_fees_usd=1)
        self.assertIsNone(bot.should_stop(s, 0, 1e18))  # too little volume to judge yet

    def test_measure_uses_account_value_and_fills(self):
        bot, info, ex, book = self.make()
        bot.start_ms = 0
        bot.equity_start = 150.0
        bot.equity = 149.0
        info.fills = [{"coin": "BTC", "px": "91000", "sz": "0.0005", "fee": "0.0068", "builderFee": "0.0205", "time": 10, "tid": 1, "oid": 1, "crossed": False},
                      {"coin": "BTC", "px": "91001", "sz": "0.0005", "fee": "0.0068", "builderFee": "0.0205", "time": 11, "tid": 2, "oid": 2, "crossed": False},
                      {"coin": "ETH", "px": "3000", "sz": "1", "fee": "1", "builderFee": "1", "time": 12, "tid": 3, "oid": 3, "crossed": True}]
        s = bot.measure()
        self.assertAlmostEqual(s["volume_usd"], 91.0, places=1)
        self.assertAlmostEqual(s["cost_usd"], 1.0)
        self.assertAlmostEqual(s["kokoah_fees_usd"], 0.041)
        self.assertAlmostEqual(s["cost_pct_of_volume"], 1.0 / 91.0005 * 100, places=3)

    def test_flatten_closes_with_reduce_only(self):
        bot, info, ex, book = self.make()
        info.pos = 0.0004  # long about $36
        state = {"calls": 0}
        orig = info.user_state

        def user_state(addr):
            state["calls"] += 1
            if state["calls"] > 3:
                info.pos = 0.0
            return orig(addr)
        info.user_state = user_state
        import kokoah.live as L
        real_sleep = L.time.sleep
        L.time.sleep = lambda s: None
        try:
            bot.flatten(wait_s=5)
        finally:
            L.time.sleep = real_sleep
        sells = [s for s in ex.sent if s[0] == "order"]
        self.assertTrue(sells)
        self.assertTrue(all(s[6] for s in sells))  # reduce_only
        self.assertTrue(all(s[2] is False for s in sells))  # selling to close a long
        self.assertEqual(bot.pos, 0.0)

    def test_key_file_must_be_private(self):
        import os
        import tempfile
        d = tempfile.mkdtemp()
        p = os.path.join(d, "k")
        with open(p, "w") as f:
            f.write("ab" * 32)
        os.chmod(p, 0o644)
        with self.assertRaises(SystemExit):
            live.load_key(p)
        os.chmod(p, 0o600)
        self.assertEqual(live.load_key(p), "0x" + "ab" * 32)


if __name__ == "__main__":
    unittest.main()
