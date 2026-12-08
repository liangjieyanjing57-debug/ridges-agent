"""Public Hyperliquid market data over websocket (order book tops and trades), with automatic reconnect.

Read-only: it sends nothing but subscriptions and pings.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Callable, Dict, List, Optional

import websocket  # websocket-client

from .strategy import Book

MAINNET_WS = "wss://api.hyperliquid.xyz/ws"
TESTNET_WS = "wss://api.hyperliquid-testnet.xyz/ws"
log = logging.getLogger("feed")


def parse_book(data: dict) -> Optional[Book]:
    levels = data.get("levels") or [[], []]
    bids = [(float(x["px"]), float(x["sz"])) for x in levels[0]]
    asks = [(float(x["px"]), float(x["sz"])) for x in levels[1]]
    if not bids or not asks:
        return None
    ts = float(data.get("time", time.time() * 1000)) / 1000
    return Book(bids[0][0], asks[0][0], bids[0][1], asks[0][1], ts, bids, asks, xt=ts)


class Feed(threading.Thread):
    def __init__(self, coins: List[str], on_book: Optional[Callable] = None, on_trade: Optional[Callable] = None,
                 url: str = MAINNET_WS, want_trades: bool = True):
        super().__init__(daemon=True)
        self.coins = coins
        self.on_book = on_book
        self.on_trade = on_trade
        self.url = url
        self.want_trades = want_trades
        self.books: Dict[str, Book] = {}
        self.last_msg = 0.0
        self.reconnects = 0
        self._stop = threading.Event()
        self._ws: Optional[websocket.WebSocketApp] = None
        self._lock = threading.Lock()

    def latest(self, coin: str) -> Optional[Book]:
        with self._lock:
            return self.books.get(coin)

    def stop(self):
        self._stop.set()
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass

    def _on_open(self, ws):
        for c in self.coins:
            ws.send(json.dumps({"method": "subscribe", "subscription": {"type": "l2Book", "coin": c}}))
            if self.want_trades:
                ws.send(json.dumps({"method": "subscribe", "subscription": {"type": "trades", "coin": c}}))

    def _on_message(self, ws, message):
        self.last_msg = time.time()
        try:
            msg = json.loads(message)
        except Exception:
            return
        ch = msg.get("channel")
        if ch == "l2Book":
            b = parse_book(msg.get("data") or {})
            coin = (msg.get("data") or {}).get("coin")
            if b is not None and coin:
                b.ts = time.time()  # local receive time keeps staleness checks honest
                with self._lock:
                    self.books[coin] = b
                if self.on_book:
                    self.on_book(coin, b)
        elif ch == "trades" and self.on_trade:
            for t in msg.get("data") or []:
                try:
                    xt = float(t["time"]) / 1000 if t.get("time") is not None else None
                    self.on_trade(t["coin"], float(t["px"]), float(t["sz"]), t["side"], time.time(), xt, t.get("users"))
                except Exception:
                    log.exception("trade handler failed")

    def _pinger(self):
        while not self._stop.is_set():
            time.sleep(25)
            try:
                if self._ws is not None and self._ws.sock and self._ws.sock.connected:
                    self._ws.send(json.dumps({"method": "ping"}))
            except Exception:
                pass

    def run(self):
        threading.Thread(target=self._pinger, daemon=True).start()
        while not self._stop.is_set():
            self._ws = websocket.WebSocketApp(self.url, on_open=self._on_open, on_message=self._on_message)
            try:
                self._ws.run_forever(ping_interval=0)
            except Exception:
                log.exception("websocket crashed")
            if self._stop.is_set():
                break
            self.reconnects += 1
            time.sleep(2)
