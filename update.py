#!/usr/bin/env python3
"""
Pflegt data/prices.json aus der Yahoo-Finance-Chart-API (Ersatz für das
abgeschaltete IEX HIST, s. prices_close.py).

  python update.py                  # alle fehlenden Handelstage (max. 60, --max-days) nachtragen
  python update.py --month 2024-06  # Monatsschluss eines Monats nachtragen (für 5-Jahres-Chart)
  python update.py --backfill 60 --part 0/6   # Monatsschlüsse der letzten 60 Monate, Teil 1 von 6

Ticker stehen in tickers.txt (einer pro Zeile, z. B. GOOGL, BRK.B).
"""
import argparse, json, os, sys, urllib.request
from datetime import date, timedelta
from prices_close import scan, split_events, trading_days

SOURCE_TAG = "Yahoo Finance Chart-API – Schlusskurse der regulären Sitzung (s. prices_close.py)"

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "data", "prices.json")
PARTS = os.path.join(HERE, "parts")


def load_tickers():
    with open(os.path.join(HERE, "tickers.txt")) as f:
        t = [l.split("#")[0].strip().upper() for l in f]
    return [x for x in t if x]


def iex_syms(t):            # Aktiengattungen: beide Schreibweisen prüfen ("BRK.B" und "BRK B")
    return sorted({t, t.replace(".", " ").replace("-", " ")})


def load_listings():
    """Erstnotiz je Ticker: ältere Kurse stammen von einem anderen Wertpapier mit gleichem Kürzel."""
    fn, out = os.path.join(HERE, "listings.txt"), {}
    if os.path.exists(fn):
        for line in open(fn):
            p = line.split("#")[0].split()
            if len(p) >= 2: out[p[0].upper()] = p[1]
    return out


SPLIT_FACTORS = (2, 3, 4, 5, 10, 15, 20, 25, 50)


def load_splits():
    out = {}
    fn = os.path.join(HERE, "splits.txt")
    if os.path.exists(fn):
        for line in open(fn):
            p = line.split("#")[0].split()
            if len(p) == 3:
                out.setdefault(p[0].upper(), []).append([p[1], float(p[2])])
    return out


def merge_splits(*sets):
    out = {}
    for st in sets:
        for t, lst in (st or {}).items():
            have = {x[0]: x for x in out.get(t, [])}
            for x in lst:
                have[x[0]] = x
            out[t] = sorted(have.values())
    return out


def record_splits(db, t, events):
    for ev_date, ratio in events:
        db["splits"] = merge_splits(db.get("splits"), {t: [[ev_date, float(ratio)]]})


def traded_factor(t, iso, known_splits):
    """Yahoo liefert Kurse auf heutiger Split-Basis; prices.json erwartet die
    am Handelstag gehandelte Basis. Faktor = Produkt der Splits NACH iso."""
    f = 1.0
    for s_day, ratio in known_splits.get(t, []):
        if s_day > iso and ratio:
            f *= ratio
    return f


def detect_split(prev_close, close):
    """Kurssprung um einen glatten Faktor (±4 %) = wahrscheinlich Split."""
    if not prev_close or not close:
        return None
    r = prev_close / close
    for f in SPLIT_FACTORS:
        if abs(r / f - 1) < 0.04:
            return f
    return None


def hist_index():
    """Handelstage-Index {yyyymmdd: meta} (früher aus IEX HIST, jetzt Yahoo/SPY)."""
    return trading_days()


def load(path=None):
    path = path or OUT
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return {"source": SOURCE_TAG, "tickers": {}}


def save(db, path=None):
    path = path or db.get("_path") or OUT
    os.makedirs(os.path.dirname(path), exist_ok=True)
    db["updated"] = date.today().isoformat()
    db["source"] = SOURCE_TAG
    db["splits"] = merge_splits(db.get("splits"), load_splits())
    lst = load_listings()
    for t, v in db["tickers"].items():
        st = lst.get(t, "0000")
        v["daily"] = sorted({d[0]: d for d in v.get("daily", []) if d[0] >= st}.values())[-400:]
        v["monthly"] = sorted({m[0]: m for m in v.get("monthly", []) if (m[2] if len(m) > 2 else m[0] + "-31") >= st}.values())[-72:]
    out = {k: v for k, v in db.items() if k != "_path"}
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(out, f, separators=(",", ":"))
    os.replace(tmp, path)


def merge_into(db, part):
    db["splits"] = merge_splits(db.get("splits"), part.get("splits"))
    for t, v in part.get("tickers", {}).items():
        cur = db["tickers"].setdefault(t, {"daily": [], "monthly": []})
        have = {m[0]: m for m in cur.get("monthly", [])}
        for m in v.get("monthly", []):
            if m[0] not in have or have[m[0]][2] <= m[2]:
                have[m[0]] = m
        cur["monthly"] = list(have.values())
        days = {d[0]: d for d in cur.get("daily", [])}
        days.update({d[0]: d for d in v.get("daily", [])})
        cur["daily"] = list(days.values())


def merge_parts(files=None):
    """Teil-Ergebnisse (paralleler Backfill oder eigener Tageslauf) in prices.json übernehmen."""
    db = load()
    if files is None:
        files = [os.path.join(PARTS, f) for f in sorted(os.listdir(PARTS))] if os.path.isdir(PARTS) else []
    for fn in files:
        if fn.endswith(".json") and os.path.exists(fn):
            with open(fn) as f:
                merge_into(db, json.load(f))
            print(f"übernommen: {fn}", file=sys.stderr)
    save(db, OUT)


def process_day(db, day, meta, tickers, daily=True):
    syms = {v: t for t in tickers for v in iex_syms(t)}
    print(f"{day}:", file=sys.stderr, flush=True)
    res, _ = scan(meta["link"], day, list(syms))
    iso = f"{day[:4]}-{day[4:6]}-{day[6:]}"
    for t in tickers:
        found = [res[v] for v in iex_syms(t) if res[v]["last"] is not None]
        if not found:
            print(f"  {t}: kein Kurs an {iso}", file=sys.stderr)
            continue
        r = max(found, key=lambda x: x["n"])
        v = db["tickers"].setdefault(t, {"daily": [], "monthly": []})
        known = merge_splits(db.get("splits"), load_splits())
        if daily:
            prev = sorted((d for d in v["daily"] if d[0] < iso), key=lambda d: d[0])
            start_excl = prev[-1][0] if prev else (date.fromisoformat(iso) - timedelta(days=400)).isoformat()
            ev = split_events(t, start_excl, iso)
            if ev is None:      # Yahoo-Splitdaten nicht ladbar -> alte Heuristik als Rückfall
                f = detect_split(prev[-1][1] if prev else None, r["last"])
                if f:
                    print(f"  {t}: Split {f}:1 erkannt ({iso})", file=sys.stderr)
                    record_splits(db, t, [(iso, float(f))])
                    known = merge_splits(db.get("splits"), load_splits())
            elif ev:
                for ev_date, ratio in ev:
                    print(f"  {t}: Split {ratio:g}:1 ({ev_date})", file=sys.stderr)
                record_splits(db, t, ev)
                known = merge_splits(db.get("splits"), load_splits())
        f_traded = traded_factor(t, iso, known)
        last, hi, lo = r["last"] * f_traded, r["hi"] * f_traded, r["lo"] * f_traded
        if daily:
            v["daily"].append([iso, last, hi, lo, r["vol"]])
        # Monatsschluss: letzter bekannter Handelstag des Monats gewinnt
        ym = iso[:7]
        cur = [m for m in v["monthly"] if m[0] == ym]
        if not cur or cur[0][2] <= iso:
            v["monthly"] = [m for m in v["monthly"] if m[0] != ym] + [[ym, last, iso]]
    save(db)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--month")
    ap.add_argument("--backfill", type=int)
    ap.add_argument("--part", default="0/1")
    ap.add_argument("--max-days", type=int, default=60)
    ap.add_argument("--merge", action="store_true")
    ap.add_argument("--merge-file")
    a = ap.parse_args()
    if a.merge:
        return merge_parts()
    if a.merge_file:
        return merge_parts([a.merge_file])

    tickers = load_tickers()
    idx = {d: m for d, m in hist_index().items() if m}
    days = sorted(idx)
    db = load()

    if a.month or a.backfill:
        if a.month:
            months = [a.month]
        else:
            months = sorted({d[:4] + "-" + d[4:6] for d in days})[-a.backfill - 1:-1]
            k, n = map(int, a.part.split("/"))
            months = months[k::n]
            db = {"source": db["source"], "splits": db.get("splits", {}), "tickers": {}, "_path": os.path.join(PARTS, f"part_{k}.json")}
        for ym in months:
            last = [d for d in days if d.startswith(ym.replace("-", ""))]
            if last:
                process_day(db, last[-1], idx[last[-1]], tickers, daily=False)
        return

    have = {d[0] for v in db["tickers"].values() for d in v.get("daily", [])}
    iso_of = lambda d: f"{d[:4]}-{d[4:6]}-{d[6:]}"
    if have:      # Lücke ab dem letzten vorhandenen Tag von vorne schließen (bis max_days)
        last_have = max(have)
        todo = [d for d in days if iso_of(d) > last_have][:a.max_days]
    else:
        todo = days[-a.max_days:]
    # neue Ticker ohne Daten: letzten Handelstag sicher mitnehmen
    if not todo and any(t not in db["tickers"] for t in tickers):
        todo = [days[-1]]
    if todo:      # Splits im zu schließenden Fenster vorab komplett einlesen
        lo = max(have) if have else "1900-01-01"
        hi = iso_of(todo[-1])
        for t in tickers:
            ev = split_events(t, lo, hi)
            if ev:
                record_splits(db, t, ev)
    for d in todo:
        process_day(db, d, idx[d], tickers)
    if not todo:
        print("Nichts zu tun – alles aktuell.", file=sys.stderr)


if __name__ == "__main__":
    main()
