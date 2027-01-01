#!/usr/bin/env python3
"""
DCF-Sync für USAktienHub: übertragen plausible Fair Values aus data/dcf.json nach WordPress.

Quelle:  data/dcf.json (wird vom Kurs-Workflow im selben Repo erzeugt; lokal im Checkout
         oder per Raw-URL von GitHub).
Ziel:    WP-Companies Meta usah_fv_bear / usah_fv_base / usah_fv_bull (Watchlist leitet
         daraus automatisch fv, Abschlag und Rating ab).

Sicherheitsregeln (bewusst streng, wie bei der manuellen Freigabe am 01.01.2027):
- Nur Firmen mit Status "ok", vollständigem Tripel bear < base < bull und
  Base/Kurs-Verhältnis zwischen 0,2 und 5 (extreme Modellwerte werden verworfen).
- Es wird NICHTS gelöscht: Firmen ohne plausiblen DCF behalten einen evtl.
  vorhandenen manuellen Fair Value.
- Es werden nur geänderte Werte gepatcht.

Umgebung: WP_USER + WP_APP_PW als GitHub-Secrets.
Aufruf:   python3 dcf_sync.py [--dry-run]
"""
import json, os, sys, urllib.request, urllib.error, base64

DCF_LOCAL = "data/dcf.json"
DCF_RAW = "https://raw.githubusercontent.com/falscherwiener1-svg/usah-kurse/main/data/dcf.json"
WP = "https://usaktienhub.de/wp-json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"

def load_dcf():
    if os.path.exists(DCF_LOCAL):
        print(f"Quelle: lokale Datei {DCF_LOCAL}")
        return json.load(open(DCF_LOCAL))
    print(f"Quelle: Raw-URL {DCF_RAW}")
    req = urllib.request.Request(DCF_RAW, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.loads(r.read().decode())

def normalize(raw):
    out = {}
    companies = raw.get("companies") if isinstance(raw, dict) else raw
    if isinstance(companies, dict):
        for k, v in companies.items():
            if isinstance(v, dict):
                out[(v.get("ticker") or k).replace("BRK-B", "BRK.B")] = v
    elif isinstance(companies, list):
        for v in companies:
            if isinstance(v, dict) and v.get("ticker"):
                out[v["ticker"].replace("BRK-B", "BRK.B")] = v
    return out

def plausible(c):
    """(ok, grund) – grund fürs Log bei Ablehnung."""
    if c.get("status") != "ok":
        return False, f"status={c.get('status')}"
    b, ba, bu, kur = c.get("bear"), c.get("base"), c.get("bull"), c.get("kurs")
    if None in (b, ba, bu, kur) or not kur:
        return False, "unvollstaendig"
    if not (b < ba < bu):
        return False, "tripel"
    if not (0.2 <= ba / kur <= 5.0):
        return False, "extremes verhaeltnis"
    return True, ""

def wp_companies(auth):
    mp = {}
    for page in (1, 2, 3):
        url = f"{WP}/wp/v2/usah-companies?per_page=100&page={page}&_fields=id,meta"
        req = urllib.request.Request(url, headers={"Authorization": auth, "User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                comps = json.loads(r.read().decode())
        except urllib.error.HTTPError:
            break
        if not isinstance(comps, list) or not comps:
            break
        for c in comps:
            tk = (c.get("meta") or {}).get("usah_ticker")
            if tk:
                mp[tk] = (c["id"], c.get("meta") or {})
    return mp

def wp_patch(auth, cid, meta):
    req = urllib.request.Request(
        f"{WP}/wp/v2/usah-companies/{cid}",
        data=json.dumps({"meta": meta}).encode(),
        headers={"Authorization": auth, "User-Agent": UA, "Content-Type": "application/json"},
        method="PATCH")
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())

def main():
    dry = "--dry-run" in sys.argv
    dcf = load_dcf()
    print(f"DCF generiert: {dcf.get('generated')}")
    cand = normalize(dcf)
    print(f"Firmen in dcf.json: {len(cand)}")
    user, pw = os.environ.get("WP_USER", ""), os.environ.get("WP_APP_PW", "")
    if not user or not pw:
        print("WP_USER/WP_APP_PW fehlen – nur Dry-Run-Anzeige möglich."); dry = True
    auth = "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode() if user else ""
    companies = wp_companies(auth) if auth else {}
    if companies:
        print(f"WP-Companies geladen: {len(companies)}")
    updated = unchanged = skipped = 0
    for tk, c in sorted(cand.items()):
        plaus, grund = plausible(c)
        if not plaus:
            skipped += 1
            print(f"SKIP {tk}: {grund}")
            continue
        if tk not in companies:
            skipped += 1
            print(f"SKIP {tk}: nicht in WP-Companies")
            continue
        cid, meta = companies[tk]
        new = {"usah_fv_bear": round(float(c["bear"]), 2),
               "usah_fv_base": round(float(c["base"]), 2),
               "usah_fv_bull": round(float(c["bull"]), 2)}
        alt = {k: (round(float(meta[k]), 2) if meta.get(k) not in (None, "") else None)
               for k in new}
        if alt == new:
            unchanged += 1
            continue
        if dry:
            print(f"DRY  {tk}: {alt} -> {new}")
            updated += 1
            continue
        res = wp_patch(auth, cid, new)
        m = res.get("meta") or {}
        ok = all(abs(float(m.get(k, -1)) - v) < 0.01 for k, v in new.items())
        print(f"{'OK' if ok else 'FEHLER'} {tk}: bear/base/bull = {new['usah_fv_bear']}/{new['usah_fv_base']}/{new['usah_fv_bull']}")
        updated += bool(ok)
    print(f"\nFertig: {updated} aktualisiert, {unchanged} unveraendert, {skipped} uebersprungen/abgelehnt")

if __name__ == "__main__":
    main()
