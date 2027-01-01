#!/usr/bin/env python3
"""
Schlusskurse (OHLC + Volumen, reguläre Sitzung) über die Yahoo-Finance-Chart-API.

Ersatz für iex_close.py: Der kostenlose IEX-HIST-Endpunkt (iextrading.com)
ist abgeschaltet (HTTP 403) – die Tagesläufe scheitern seit 2026-11-13.
Yahoo liefert splitbereinigte Tageskurse samt Split-Ereignissen über einen
freien Endpunkt, der weder API-Key noch Cookie/Crumb verlangt:

  https://query2.finance.yahoo.com/v8/finance/chart/{SYMBOL}
      ?period1=…&period2=…&interval=1d&events=div,splits

Schnittstelle (kompatibel zum alten iex_close):
  scan(link, day_yyyymmdd, wanted) -> (dict[Symbol, {...}], None)
      je Symbol: {"last": close, "hi": high, "lo": low, "vol": volume, "n": int}
      "last" ist None, wenn für den Tag kein Kurs vorliegt
  split_events(ticker, start_excl_iso, end_incl_iso) -> [(iso, ratio)] | None
      None = unbekannt (Fetch-Fehler), dann greift in update.py die alte Heuristik
  trading_days(years=6) -> {yyyymmdd: {"link": yyyymmdd, "size": 0}}
      Handelstage-Index (Index für update.py, früher aus IEX HIST)

Wichtig: Yahoo passt die Vergangenheit an bereits erfolgte Splits an (Kurse
auf heutiger Split-Basis). update.py rechnet für data/prices.json auf die
am Handelstag gehandelte Basis zurück – s. traded_factor() dort.

Hinweis: Der Chart-Endpunkt ist ein informeller Yahoo-Endpunkt ohne Garantie
(kein offizielles API-Produkt). Der Tageslauf toleriert einzelne Ausfälle,
bestätigt über Retries und bricht lieber ganz ab, als still zu veralten.
"""
import datetime as dt
import json
import sys
import time
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
HIST_API = "https://query2.finance.yahoo.com/v8/finance/chart"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

SYMBOL_MAP = {           # Schreibweisen aus tickers.txt -> Yahoo-Schreibweise
    "BRK.B": "BRK-B",
    "BRK B": "BRK-B",
    "BF.B": "BF-B",
    "BF B": "BF-B",
}

_cache = {}              # Yahoo-Symbol -> {"win": (start, ende), "rows": {iso: (o,h,l,c,v)}, "splits": {iso: ratio}}
_EARLIEST = dt.date(1990, 1, 1)


def _ysym(sym):
    return SYMBOL_MAP.get(sym, sym.replace(" ", "-"))


def _chart(symbol, start_iso, end_iso, events=True):
    """Ein Chart-Fetch für [start_iso, end_iso]. ([rows], {splits}) oder None bei Fehler."""
    d0 = max(dt.date.fromisoformat(start_iso) - dt.timedelta(days=2), _EARLIEST)
    d1 = dt.date.fromisoformat(end_iso) + dt.timedelta(days=2)
    p1 = int(dt.datetime.combine(d0, dt.time.min, tzinfo=dt.timezone.utc).timestamp())
    p2 = int(dt.datetime.combine(d1, dt.time.min, tzinfo=dt.timezone.utc).timestamp())
    url = (f"{HIST_API}/{urllib.parse.quote(symbol, safe='')}"
           f"?period1={p1}&period2={p2}&interval=1d&includePrePost=false"
           + ("&events=div,splits" if events else ""))
    payload = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                payload = json.load(r)
            break
        except Exception as e:
            if attempt == 2:
                print(f"  {symbol}: Yahoo-Fetch fehlgeschlagen ({e})", file=sys.stderr)
                return None
            time.sleep((2, 5)[attempt])
    try:
        res = payload["chart"]["result"][0]
        q = res["indicators"]["quote"][0]
        rows = {}
        for ts, o, h, l, c, v in zip(res.get("timestamp") or [],
                                     q["open"], q["high"], q["low"], q["close"], q["volume"]):
            if c is None:
                continue
            iso = dt.datetime.fromtimestamp(ts, NY).date().isoformat()
            rows[iso] = (o, h, l, c, int(v) if v is not None else 0)
        splits = {}
        for ev in (res.get("events") or {}).get("splits", {}).values():
            iso = dt.datetime.fromtimestamp(ev["date"], NY).date().isoformat()
            num, den = float(ev.get("numerator") or 1), float(ev.get("denominator") or 1)
            if den:
                splits[iso] = num / den
        return rows, splits
    except Exception as e:
        print(f"  {symbol}: Yahoo-Antwort unparsebar ({e})", file=sys.stderr)
        return None


def _ensure(symbol, start_iso, end_iso):
    """Cache so befüllen, dass [start_iso, end_iso] abgedeckt ist. False = Fetch fehlgeschlagen."""
    ent = _cache.setdefault(symbol, {"win": None, "rows": {}, "splits": {}})
    win = ent["win"]
    if win and win[0] <= start_iso and end_iso <= win[1]:
        return True
    got = _chart(symbol, start_iso, end_iso)
    if got is None:
        return False
    rows, splits = got
    ent["rows"].update(rows)
    ent["splits"].update(splits)
    ent["win"] = (min(start_iso, win[0]) if win else start_iso,
                  max(end_iso, win[1]) if win else end_iso)
    return True


def scan(_link, day, wanted):
    """Tageskurse für alle wanted-Symbole (inkl. Namensvarianten wie 'BRK B').

    _link wird ignoriert (war früher der IEX-Downloadlink); der Tag kommt aus
    `day` (yyyymmdd). Es wird pro Symbol ein Fenster [Tag-3, Tag+100] geladen
    und im Prozess gecacht – ein Catch-up über viele Tage kostet so einen
    Fetch je Ticker statt einen je Tag.
    """
    iso = f"{day[:4]}-{day[4:6]}-{day[6:]}"
    d = dt.date.fromisoformat(iso)
    w0 = (d - dt.timedelta(days=3)).isoformat()
    w1 = (d + dt.timedelta(days=100)).isoformat()
    empty = {"last": None, "hi": None, "lo": None, "vol": 0, "n": 0}
    out = {}
    for sym in wanted:
        ysym = _ysym(sym)
        ent = _cache.get(ysym)
        if not (ent and ent["win"] and ent["win"][0] <= iso <= ent["win"][1]):
            if not _ensure(ysym, w0, w1):
                out[sym] = dict(empty)
                continue
            ent = _cache[ysym]
        row = ent["rows"].get(iso)
        if row is None:
            out[sym] = dict(empty)
        else:
            o, h, l, c, v = row
            out[sym] = {"last": round(c, 4), "hi": round(h, 4), "lo": round(l, 4),
                        "vol": v, "n": 1}
    return out, None


def split_events(ticker, start_excl, end_incl):
    """Splits [(iso, ratio)] mit start_excl < iso <= end_incl. None = unbekannt."""
    ysym = _ysym(ticker)
    ent = _cache.get(ysym)
    if not (ent and ent["win"] and ent["win"][0] <= start_excl and end_incl <= ent["win"][1]):
        d0 = dt.date.fromisoformat(start_excl)
        d1 = dt.date.fromisoformat(end_incl)
        if not _ensure(ysym, (d0 - dt.timedelta(days=3)).isoformat(),
                       (d1 + dt.timedelta(days=3)).isoformat()):
            return None
        ent = _cache[ysym]
    return sorted((iso, r) for iso, r in ent["splits"].items()
                  if start_excl < iso <= end_incl)


def trading_days(years=6):
    """Handelstage der letzten `years` Jahre als {yyyymmdd: meta} (SPY-Chart).

    Wirft RuntimeError, wenn Yahoo nicht antwortet – update.py schreibt dann
    nichts und der Lauf ist sichtbar rot, statt still alte Kurse zu liefern.
    """
    today = dt.date.today()
    start = (today - dt.timedelta(days=int(years * 365))).isoformat()
    got = _chart("SPY", start, today.isoformat(), events=False)
    if got is None:
        raise RuntimeError("Handelstage (SPY) konnten nicht geladen werden – Yahoo nicht erreichbar.")
    rows, _ = got
    out = {}
    for iso in sorted(rows):
        day = iso.replace("-", "")
        out[day] = {"link": day, "size": 0}
    return out
