#!/usr/bin/env python3
"""Northstar FX — live forex bot for predicted-forex-week-01.

Python 3.13 stdlib only. Trades four Kraken FX pairs on predicted.gg with a
slow/fast moving-average signal, long-or-flat, small steady positions:
MPPM(gamma=10) punishes variance hard, so the goal is a small positive week.

Probed facts (2026-12-28, see strategy.md):
- Forex fee is 0.002% of USD notional per fill; fills land within ~1 pip of
  the touch; a crossing limit order fills at the touch, not at the limit.
- POST /v1/orders answers filled_qty=0 even when the order fills seconds
  later, so every order is polled by client_order_id until it settles.
- EUR-USD is refused venue-wide (422 triangular_arb); it is not traded.
- predicted.gg drops connections sometimes; every call retries with a
  browser-like User-Agent.

Every race order carries client_order_id "mf1.<commit8>.<n>" (n starts at the
current epoch so a restarted bot never reuses an id). The bind order's mf1:
nonce is excluded from the tagged-order ratio by the venue.

Required env: CT_API_KEY, RACE_COMMIT8 (first 8 hex of submitted commit).
Optional: TRADE_SYMBOLS, POLL_INTERVAL_SEC, MAX_POSITION_FRAC,
MIN_TRADE_NOTIONAL_USD, ONCE=1 (single cycle), DRY_RUN=1 (log, don't trade).
State (order counter, price history, fill counts) lives in STATE_PATH so a
restart resumes instead of re-trading.
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

ASSET_CLASS = "fx"
TIME_IN_FORCE = "gtc"
USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
# Fee actually charged by predicted.gg on forex fills (probed 2026-12-28):
# 0.002% of USD notional per fill. Used only for logging, never for sizing.
FEE_RATE = 0.00002
# Kraken price steps per pair (price_increment from /v1/instruments).
PIP = 0.0001


class ApiError(RuntimeError):
    pass


def log(msg: str) -> None:
    ts = datetime.now(timezone.utc).isoformat()
    print(f"[{ts}] {msg}", flush=True)


def api_call(base: str, key: str, method: str, path: str,
             payload: dict | None = None, tries: int = 3) -> dict:
    """One predicted.gg call with retries (the venue drops connections)."""
    url = base.rstrip("/") + path
    data = None if payload is None else json.dumps(payload).encode()
    last: Exception | None = None
    for attempt in range(tries):
        req = Request(url, data=data, method=method, headers={
            "Accept": "application/json", "Content-Type": "application/json",
            "User-Agent": USER_AGENT, "Authorization": f"Bearer {key}"})
        try:
            with urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode())
        except HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:300]
            # 4xx refusals (bad order, arb check) never pass on retry.
            if 400 <= exc.code < 500:
                raise ApiError(f"HTTP {exc.code} {method} {path}: {body}") from exc
            last = ApiError(f"HTTP {exc.code} {method} {path}: {body}")
        except (URLError, OSError, TimeoutError) as exc:
            last = ApiError(f"{method} {path} failed: {exc}")
        time.sleep(2 * (attempt + 1))
    raise last  # type: ignore[misc]


def fetch_kraken_quotes(symbols: list[str]) -> dict[str, tuple[float, float]]:
    """Best bid/ask per Kraken pair from Kraken's public Ticker (no key)."""
    pairs = [s.split(".")[0] for s in symbols if s.endswith(".KRAKEN")]
    if not pairs:
        return {}
    query = ",".join(p.replace("-", "") for p in pairs)
    url = ("https://api.kraken.com/0/public/Ticker?assetVersion=1&pair="
           + quote(query, safe=","))
    last: Exception | None = None
    for attempt in range(3):
        try:
            req = Request(url, headers={"Accept": "application/json",
                                        "User-Agent": USER_AGENT})
            with urlopen(req, timeout=15) as resp:
                doc = json.loads(resp.read().decode())
            break
        except (URLError, OSError, TimeoutError) as exc:
            last = exc
            time.sleep(2 * (attempt + 1))
    else:
        raise ApiError(f"Kraken ticker failed: {last}")
    result = doc.get("result") or {}
    if doc.get("error"):
        raise ApiError(f"Kraken error: {doc['error']}")
    out: dict[str, tuple[float, float]] = {}
    for pair in pairs:
        tick = result.get(pair.replace("-", "/"))
        if not tick:
            continue
        bid, ask = float(tick["b"][0]), float(tick["a"][0])
        if bid > 0 and ask > bid:
            out[f"{pair}.KRAKEN"] = (bid, ask)
    return out


def unit_value_usd(symbol: str, price: float) -> float:
    """USD value of one base unit: the price when quoted in USD, else $1."""
    base, _, quote_ccy = symbol.split(".")[0].partition("-")
    if quote_ccy == "USD":
        return price
    if base == "USD":
        return 1.0
    raise ValueError(f"{symbol}: no USD side, cannot size in dollars")


def compute_signal(closes: list[float], fast_n: int, slow_n: int,
                   threshold: float) -> int:
    """+1 long / 0 flat from fast-vs-slow mean of mids. Needs slow_n samples."""
    if len(closes) < slow_n:
        return 0
    fast = sum(closes[-fast_n:]) / fast_n
    slow = sum(closes[-slow_n:]) / slow_n
    if slow <= 0:
        return 0
    diff = (fast - slow) / slow
    if diff > threshold:
        return 1
    if diff < -threshold:
        return -1
    return 0


def floor_to_step(qty: float, step: float) -> float:
    if step <= 0:
        return math.floor(qty * 100) / 100
    return math.floor(qty / step + 1e-9) * step


def fetch_kraken_ohlc_closes(symbol: str, count: int) -> list[float]:
    """Last `count` 5-minute closes from Kraken's public OHLC (no key).

    Seeds the signal history so the first cycle already has a full slow
    window instead of waiting ~4h for 48 live samples.
    """
    pair = symbol.split(".")[0].replace("-", "")
    url = ("https://api.kraken.com/0/public/OHLC?pair="
           + quote(pair, safe="") + "&interval=5")
    last: Exception | None = None
    doc: dict | None = None
    for attempt in range(3):
        try:
            req = Request(url, headers={"Accept": "application/json",
                                        "User-Agent": USER_AGENT})
            with urlopen(req, timeout=15) as resp:
                doc = json.loads(resp.read().decode())
            break
        except (URLError, OSError, TimeoutError) as exc:
            last = exc
            time.sleep(2 * (attempt + 1))
    if doc is None:
        raise ApiError(f"Kraken OHLC failed: {last}")
    if doc.get("error"):
        raise ApiError(f"Kraken OHLC error: {doc['error']}")
    result = doc.get("result") or {}
    candles = None
    for key, val in result.items():
        if key != "last" and isinstance(val, list):
            candles = val
            break
    if not candles:
        return []
    closes = [float(c[4]) for c in candles if len(c) > 4]
    return closes[-count:]


# --- market calendar -------------------------------------------------------
# Trading days: Dec 28, 29, 30, 31 and Jan 4. Closed Dec 31 22:00Z -> Jan 3
# 22:00Z (New Year + weekend), and daily rollover pause 21:55-22:15 UTC
# (4:55-5:15pm New York). The race ends Jan 4 22:00Z; flatten by 21:00Z.
MARKET_CLOSED_START = datetime(2026, 12, 31, 22, 0, tzinfo=timezone.utc)
MARKET_CLOSED_END = datetime(2027, 1, 3, 22, 0, tzinfo=timezone.utc)
RACE_END = datetime(2027, 1, 4, 22, 0, tzinfo=timezone.utc)
FLATTEN_AT = datetime(2027, 1, 4, 21, 0, tzinfo=timezone.utc)


def market_open(now: datetime) -> bool:
    if now >= RACE_END:
        return False
    if MARKET_CLOSED_START <= now < MARKET_CLOSED_END:
        return False
    # Daily rollover pause 21:55-22:15 UTC.
    if now.hour == 21 and now.minute >= 55:
        return False
    if now.hour == 22 and now.minute < 15:
        return False
    return True


class State:
    """Persisted across restarts: order counter, price history, fill log."""

    def __init__(self, path: Path, symbols: list[str], hist_max: int):
        self.path = path
        self.seq = int(time.time())
        self.history: dict[str, deque[float]] = {
            s: deque(maxlen=hist_max) for s in symbols}
        self.fills = 0
        self.orders_placed = 0
        self.fees_usd = 0.0
        self._load(symbols)

    def _load(self, symbols: list[str]) -> None:
        try:
            raw = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return
        if isinstance(raw.get("seq"), int):
            self.seq = max(raw["seq"], self.seq)
        self.fills = int(raw.get("fills", 0))
        self.orders_placed = int(raw.get("orders_placed", 0))
        self.fees_usd = float(raw.get("fees_usd", 0.0))
        for sym, vals in (raw.get("history") or {}).items():
            if sym in self.history and isinstance(vals, list):
                self.history[sym].extend(float(v) for v in vals[-96:])

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({
            "seq": self.seq, "fills": self.fills,
            "orders_placed": self.orders_placed,
            "fees_usd": self.fees_usd,
            "history": {s: list(d) for s, d in self.history.items()},
        }))
        tmp.replace(self.path)

    def next_tag(self, commit8: str) -> str:
        self.seq += 1
        return f"mf1.{commit8}.{self.seq}"


class Bot:
    def __init__(self, cfg: dict, api_key: str, commit8: str,
                 state: State, dry_run: bool = False):
        self.base = cfg["api_base_url"]
        self.key = api_key
        self.commit8 = commit8
        self.symbols = list(cfg["symbols"])
        self.poll_sec = int(cfg.get("poll_interval_sec", 300))
        self.max_frac = float(cfg.get("max_position_frac", 0.10))
        self.min_trade = float(cfg.get("min_trade_notional_usd", 200))
        self.threshold = float(cfg.get("signal_threshold", 0.0002))
        self.fast_n = int(cfg.get("fast_periods", 12))
        self.slow_n = int(cfg.get("slow_periods", 48))
        self.flatten_at = datetime.fromisoformat(
            cfg.get("flatten_at", "2027-01-04T21:00:00Z").replace("Z", "+00:00"))
        self.state = state
        self.dry_run = dry_run

    def get(self, path: str) -> dict:
        return api_call(self.base, self.key, "GET", path)

    def account_equity(self) -> float:
        acct = self.get("/v1/account")
        eq = float(acct.get("equity") or 0)
        if not math.isfinite(eq) or eq <= 0:
            raise ApiError("account equity unavailable")
        return eq

    def positions(self) -> dict[str, float]:
        doc = self.get("/v1/positions")
        out: dict[str, float] = {}
        for item in doc.get("items", []):
            out[str(item["symbol"])] = float(item.get("qty") or 0)
        return out

    def poll_order(self, tag: str) -> dict | None:
        """Fill records land ~0.5s after accept; poll until settled."""
        for _ in range(6):
            time.sleep(2)
            try:
                doc = self.get(f"/v1/orders?client_order_id={quote(tag, safe='')}")
            except ApiError as exc:
                log(f"poll {tag} failed: {exc}")
                continue
            items = doc.get("items", [])
            if not items:
                continue
            order = items[0]
            filled = float(order.get("filled_qty") or 0)
            status = str(order.get("status", ""))
            if filled > 0 or status in ("filled", "cancelled", "rejected"):
                return order
        return None

    def place(self, symbol: str, side: str, qty: float,
              limit_price: float) -> dict | None:
        tag = self.state.next_tag(self.commit8)
        qty_s = f"{qty:.8f}".rstrip("0").rstrip(".")
        px_s = f"{limit_price:.5f}".rstrip("0").rstrip(".")
        order = {"client_order_id": tag, "symbol": symbol,
                 "asset_class": ASSET_CLASS, "side": side, "type": "limit",
                 "qty": qty_s, "limit_price": px_s,
                 "time_in_force": TIME_IN_FORCE}
        if self.dry_run:
            log(f"DRY RUN {side} {qty_s} {symbol} @ {px_s} id={tag}")
            return None
        try:
            accepted = api_call(self.base, self.key, "POST", "/v1/orders", order)
        except ApiError as exc:
            log(f"order refused {tag} {symbol} {side}: {exc}")
            return None
        self.state.orders_placed += 1
        settled = self.poll_order(tag)
        rec = settled or {}
        filled = float(rec.get("filled_qty") or 0)
        fees = float(rec.get("fees") or 0)
        if filled > 0:
            self.state.fills += 1
            self.state.fees_usd += fees
        log(f"{side} {qty_s} {symbol} @ {rec.get('avg_fill_price') or px_s} "
            f"id={tag} filled={filled} fees=${fees:.4f} "
            f"status={rec.get('status', 'accepted')}")
        return accepted

    def run_step(self) -> None:
        now = datetime.now(timezone.utc)
        flatten = now >= self.flatten_at
        if not flatten and not market_open(now):
            log("market closed/pause, cycle skipped")
            return
        equity = self.account_equity()
        pos = self.positions()
        try:
            quotes = fetch_kraken_quotes(self.symbols)
        except ApiError as exc:
            log(f"price source failed, cycle skipped: {exc}")
            return
        for symbol in self.symbols:
            quote_pair = quotes.get(symbol)
            if not quote_pair:
                log(f"{symbol} no quote, skipped")
                continue
            bid, ask = quote_pair
            mid = (bid + ask) / 2
            hist = self.state.history[symbol]
            if len(hist) < self.slow_n:
                try:
                    seed = fetch_kraken_ohlc_closes(symbol, self.slow_n)
                    for c in seed:
                        hist.append(c)
                    log(f"{symbol} seeded history with {len(seed)} 5-min closes")
                except ApiError as exc:
                    log(f"{symbol} history seed failed: {exc}")
            hist.append(mid)
            signal = 0 if flatten else compute_signal(
                list(hist), self.fast_n, self.slow_n, self.threshold)
            target_frac = self.max_frac if signal > 0 else 0.0
            unit = unit_value_usd(symbol, mid)
            cur_qty = pos.get(symbol, 0.0)
            cur_value = cur_qty * unit
            target_value = equity * target_frac
            delta = target_value - cur_value
            if abs(delta) < self.min_trade:
                continue
            # One order may open/add at most 25% of equity; stay well under.
            delta = max(-equity * 0.20, min(equity * 0.20, delta))
            if delta > 0:
                qty = delta / unit
                qty = floor_to_step(qty, 0.00000001)
                if qty * unit < self.min_trade:
                    continue
                # Cross the touch slightly so the limit fills at the touch.
                self.place(symbol, "buy", qty, ask + PIP)
            else:
                qty = min(cur_qty, abs(delta) / unit)
                qty = floor_to_step(qty, 0.00000001)
                if qty <= 0 or qty * unit < self.min_trade:
                    # Too small to sell partially: close the whole remainder
                    # only if it is still worth an order.
                    if cur_qty * unit < self.min_trade:
                        continue
                    qty = floor_to_step(cur_qty, 0.00000001)
                self.place(symbol, "sell", qty, bid - PIP)
        self.state.save()
        log(f"cycle done equity=${equity:,.2f} fills={self.state.fills} "
            f"orders={self.state.orders_placed} fees=${self.state.fees_usd:.2f}")


def load_config(path: Path) -> dict:
    cfg = json.loads(path.read_text())
    if isinstance(cfg.get("state_path"), str):
        cfg["state_path"] = os.path.expanduser(cfg["state_path"])
    return cfg


def main() -> int:
    here = Path(__file__).resolve().parent
    cfg = load_config(here / "config.json")
    api_key = os.environ.get("CT_API_KEY", "").strip()
    commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
    if not api_key:
        log("missing CT_API_KEY")
        return 2
    if len(commit8) != 8 or any(c not in "0123456789abcdef" for c in commit8):
        log("RACE_COMMIT8 must be 8 hex chars")
        return 2
    dry_run = os.environ.get("DRY_RUN", "") == "1"
    once = os.environ.get("ONCE", "") == "1"
    state = State(Path(cfg.get("state_path", "~/.northstar-fx-state.json")),
                  cfg["symbols"], int(cfg.get("history_maxlen", 96)))
    bot = Bot(cfg, api_key, commit8, state, dry_run=dry_run)
    log(f"Northstar FX starting (symbols={','.join(bot.symbols)} "
        f"commit8={commit8} dry_run={dry_run})")
    while True:
        try:
            bot.run_step()
        except Exception as exc:  # keep the loop alive across API outages
            log(f"cycle error: {exc}")
        if once:
            break
        time.sleep(bot.poll_sec)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
