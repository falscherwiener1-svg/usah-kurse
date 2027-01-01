#!/usr/bin/env python3
"""
Earnings-Kalender Auto-Update für USAktienHub (usaktienhub.de).

Quelle: Taylored Finance News Earnings Calendar (Yahoo-Finance-Konsens, täglich aktualisiert).
Weg:    Tages-Tabelle parsen -> WP-Companies (usah_earn_date / usah_earn_eps / usah_earn_time)
        per REST aktualisieren. Nur Zukunftstermine, nur Änderungen werden gepatcht.

Umgebung: WP_USER + WP_APP_PW (Anwendungspasswort, in GitHub Actions als Secrets gesetzt).
Aufruf:   python3 earnings_calendar.py [--dry-run]
"""
import json, os, re, sys, urllib.request, urllib.parse, urllib.error
from datetime import date, datetime

SRC = "https://tayloredfinancenews.com/earnings-calendar"
WP = "https://usaktienhub.de/wp-json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"
AMC = {"MSFT","META","AAPL","GOOGL","AMZN","NVDA","NFLX","TSLA","INTC","AMD","QCOM","AVGO","ORCL",
       "ADBE","CRM","NOW","PANW","CRWD","INTU","MRVL","CSCO","AMAT","LRCX","KLAC","WDC","SNDK",
       "DIS","PLTR","ABNB","UBER","ISRG","TXN","IBM","V","GILD","BKNG","DELL","COST","MU","ADI",
       "PYPL","AMGN","BRK.B"}

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "ignore")

def parse_calendar(html):
    cells = [re.sub(r"<[^>]+>", "", c).strip()
             for c in re.findall(r"<td[^>]*>(.*?)</td>", html, re.S)]
    out = {}
    for i in range(0, len(cells) - 3, 4):
        name, ticker, dstr, eps = cells[i:i+4]
        ticker = ticker.replace("BRK-B", "BRK.B").upper()
        m = re.match(r"([A-Za-z]{3}) (\d{1,2}) ([A-Za-z]{3}) (\d{4})", dstr)
        e = re.match(r"(-?\$?[\d.]+)", eps.replace(",", ""))
        if not (m and e and re.fullmatch(r"[A-Z.]{1,6}", ticker)):
            continue
        try:
            d = datetime.strptime(f"{m.group(2)} {m.group(3)} {m.group(4)}", "%d %b %Y").date()
        except ValueError:
            continue
        out[ticker] = (d.isoformat(), e.group(1).replace("$", ""))
    return out

def wp_list_companies(auth):
    mp = {}
    for page in (1, 2, 3):
        url = f"{WP}/wp/v2/usah-companies?per_page=100&page={page}&_fields=id,meta"
        req = urllib.request.Request(url, headers={"Authorization": auth, "User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                comps = json.loads(r.read().decode())
        except urllib.error.HTTPError:
            break  # ungültige Seite (400), wenn weniger als 200 Companies existieren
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
    today = date.today().isoformat()
    cal = parse_calendar(fetch(SRC))
    print(f"Kalender geparst: {len(cal)} Termine (Quelle Yahoo via Taylored)")
    if len(cal) < 50:
        print("FEHLER: Zu wenige Termine geparst – Abbruch ohne Schreibzugriff."); sys.exit(1)
    user, pw = os.environ.get("WP_USER", ""), os.environ.get("WP_APP_PW", "")
    if not user or not pw:
        print("WP_USER/WP_APP_PW fehlen – nur Dry-Run-Anzeige möglich."); dry = True
    auth = ""
    companies = {}
    if not dry or (user and pw):
        import base64
        auth = "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()
        companies = wp_list_companies(auth)
        print(f"WP-Companies geladen: {len(companies)}")
    changed = unchanged = skipped = 0
    for tk, (dt, eps) in sorted(cal.items(), key=lambda x: x[1][0]):
        if dt < today:
            skipped += 1; continue
        if tk not in companies:
            skipped += 1; continue
        cid, meta = companies[tk]
        new = {"usah_earn_date": dt, "usah_earn_eps": eps}
        if meta.get("usah_earn_date") != dt:
            new["usah_earn_time"] = "amc" if tk in AMC else "bmo"
        if meta.get("usah_earn_date") == dt and meta.get("usah_earn_eps") == eps:
            unchanged += 1; continue
        if dry:
            print(f"DRY  {tk}: {meta.get('usah_earn_date')}->{dt} EPS {meta.get('usah_earn_eps')}->{eps}")
            changed += 1; continue
        res = wp_patch(auth, cid, new)
        m = res.get("meta") or {}
        status = "OK" if m.get("usah_earn_date") == dt and m.get("usah_earn_eps") == eps else "FEHLER"
        print(f"{status} {tk}: {dt} EPS {eps}")
        changed += status == "OK"
    print(f"\nFertig: {changed} aktualisiert, {unchanged} unveraendert, {skipped} uebersprungen (vergangen/nicht in Watchlist)")

if __name__ == "__main__":
    main()
