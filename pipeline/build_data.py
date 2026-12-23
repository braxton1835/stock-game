#!/usr/bin/env python3
"""Build data/companies.js: one dated snapshot of every S&P 500 company.

Run it from the repo root:

    python3 pipeline/build_data.py            # fetch fresh numbers, check them, write the data file
    python3 pipeline/build_data.py --offline  # rebuild from the last download (e.g. after editing explainers)
    python3 pipeline/build_data.py --todo     # list companies that still need an explainer, with Yahoo's description

It needs only Python 3.9+ and no packages. Where each piece comes from:

  Company list, GICS sector, HQ city   Wikipedia's "List of S&P 500 companies", via the
                                       github.com/datasets/s-and-p-500-companies mirror (a CSV)
  Price, market cap, earnings, dividends   Yahoo Finance (the same JSON its own web pages use)
  HQ map coordinates                   github.com/kelvins/US-Cities-Database, plus overrides.json
  Two-sentence explainers              pipeline/explainers.json, written by hand
  Names, aliases, fixes                pipeline/overrides.json, written by hand

The game is meant to use a saved file, not a live feed, so this script runs only when you
want a new snapshot. It never runs in a player's browser.

Every run writes pipeline/check-report.md. Problems come in two levels:
  error    the data is unusable (missing price, unknown sector, no map location). The script
           refuses to write companies.js until it is fixed, unless you pass --force.
  check    the number is possible but unusual. Look at it, and fix it in overrides.json if it's wrong.
"""

import argparse
import csv
import datetime as dt
import http.cookiejar
import io
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

import answer_schedule  # lives next to this file

try:
    from zoneinfo import ZoneInfo
    NEW_YORK = ZoneInfo("America/New_York")
except Exception:  # Windows without tzdata: close enough for picking a trading date
    NEW_YORK = dt.timezone(dt.timedelta(hours=-5))

ROOT = Path(__file__).resolve().parent.parent
PIPE = ROOT / "pipeline"
CACHE = PIPE / "cache"  # raw downloads, git-ignored
OUT = ROOT / "data" / "companies.js"
SCHEDULE = ROOT / "data" / "schedule.js"

CONSTITUENTS_URL = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"
CITIES_URL = "https://raw.githubusercontent.com/kelvins/US-Cities-Database/main/csv/us_cities.csv"
YAHOO_COOKIE_URL = "https://fc.yahoo.com"
YAHOO_CRUMB_URL = "https://query1.finance.yahoo.com/v1/test/getcrumb"
YAHOO_QUOTE_URL = "https://query1.finance.yahoo.com/v7/finance/quote?symbols={symbols}&crumb={crumb}"
YAHOO_PROFILE_URL = "https://query2.finance.yahoo.com/v10/finance/quoteSummary/{symbol}?modules=assetProfile&crumb={crumb}"
# Yahoo turns away requests that don't look like a browser.
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"

# The game shows a short sector label on each tile (FULL in game.js maps it back).
SECTOR_SHORT = {
    "Information Technology": "Tech", "Communication Services": "Comm Svcs",
    "Consumer Discretionary": "Cons Disc", "Consumer Staples": "Cons Staples",
    "Financials": "Finance", "Industrials": "Industry", "Materials": "Basic Matls",
    "Utilities": "Utility", "Health Care": "Health Care", "Energy": "Energy", "Real Estate": "Real Estate",
}

STATES = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA", "Colorado": "CO",
    "Connecticut": "CT", "Delaware": "DE", "Florida": "FL", "Georgia": "GA", "Hawaii": "HI", "Idaho": "ID",
    "Illinois": "IL", "Indiana": "IN", "Iowa": "IA", "Kansas": "KS", "Kentucky": "KY", "Louisiana": "LA",
    "Maine": "ME", "Maryland": "MD", "Massachusetts": "MA", "Michigan": "MI", "Minnesota": "MN",
    "Mississippi": "MS", "Missouri": "MO", "Montana": "MT", "Nebraska": "NE", "Nevada": "NV",
    "New Hampshire": "NH", "New Jersey": "NJ", "New Mexico": "NM", "New York": "NY", "North Carolina": "NC",
    "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK", "Oregon": "OR", "Pennsylvania": "PA",
    "Rhode Island": "RI", "South Carolina": "SC", "South Dakota": "SD", "Tennessee": "TN", "Texas": "TX",
    "Utah": "UT", "Vermont": "VT", "Virginia": "VA", "Washington": "WA", "West Virginia": "WV",
    "Wisconsin": "WI", "Wyoming": "WY", "D.C.": "DC", "District of Columbia": "DC",
}
# Companies based outside the US get a three-letter country code, so they can never collide
# with a state code (Canada as "CA" would otherwise match California).
COUNTRIES = {
    "Ireland": "IRL", "United Kingdom": "GBR", "Switzerland": "CHE", "Bermuda": "BMU",
    "Netherlands": "NLD", "Canada": "CAN", "Bahamas": "BHS", "Jersey": "JEY", "Israel": "ISR",
    "Singapore": "SGP", "Luxembourg": "LUX", "Germany": "DEU", "France": "FRA",
}


HEADER = """// Company data for the game. The game reads window.GAME_DATA.
// GENERATED by pipeline/build_data.py. Don't edit this file by hand: change pipeline/explainers.json
// or pipeline/overrides.json and run the script again.
//
// Fields per company:
//   ticker, name, sector (short label, see FULL in game.js), marketCapB (US$ billions),
//   pe (price / last 12 months of earnings; null = the company lost money),
//   dividendYield (percent, e.g. 2.5 = 2.5%), city, state (2-letter US code, or 3-letter
//   country code for companies based abroad), lat, lon (HQ coordinates),
//   explainer (two sentences shown at the end), aliases (extra search words, space separated).
//
// The daily answers are in data/schedule.js, so the order of this list doesn't matter.
"""


# ---------------------------------------------------------------- downloading

class Web:
    """A tiny HTTP client that keeps Yahoo's cookie and retries when rate-limited."""

    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.opener.addheaders = [("User-Agent", USER_AGENT), ("Accept", "*/*")]
        self.crumb = None

    def get(self, url, tries=5):
        for attempt in range(tries):
            try:
                with self.opener.open(url, timeout=30) as r:
                    return r.read()
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503) and attempt < tries - 1:
                    wait = 2 ** attempt * 3
                    print(f"  {e.code} from {urllib.parse.urlparse(url).netloc}, waiting {wait}s")
                    time.sleep(wait)
                    continue
                raise

    def yahoo_login(self):
        # Yahoo's JSON needs a cookie plus a matching "crumb" token. fc.yahoo.com answers 404
        # but still sets the cookie, so the error is expected.
        try:
            self.get(YAHOO_COOKIE_URL, tries=1)
        except urllib.error.HTTPError:
            pass
        self.crumb = self.get(YAHOO_CRUMB_URL).decode().strip()
        if not self.crumb or "<" in self.crumb:
            sys.exit("Yahoo did not hand out a crumb token. Try again in a few minutes.")

    def quotes(self, symbols):
        out = {}
        for i in range(0, len(symbols), 50):
            batch = symbols[i:i + 50]
            url = YAHOO_QUOTE_URL.format(symbols=",".join(batch), crumb=urllib.parse.quote(self.crumb))
            data = json.loads(self.get(url))
            for q in data["quoteResponse"]["result"]:
                out[q["symbol"]] = q
            print(f"  quotes {min(i + 50, len(symbols))}/{len(symbols)}")
            time.sleep(1)
        return out

    def profile(self, symbol):
        url = YAHOO_PROFILE_URL.format(symbol=symbol, crumb=urllib.parse.quote(self.crumb))
        try:
            data = json.loads(self.get(url))
            return data["quoteSummary"]["result"][0].get("assetProfile", {})
        except (urllib.error.HTTPError, KeyError, IndexError, TypeError):
            return {}


def cached(name, fetch, refresh):
    """Return cache/<name>.json, calling fetch() to create it when missing or when refresh is set."""
    path = CACHE / f"{name}.json"
    if path.exists() and not refresh:
        return json.loads(path.read_text())
    data = fetch()
    CACHE.mkdir(exist_ok=True)
    path.write_text(json.dumps(data, indent=1))
    return data


def yahoo_symbol(ticker):
    return ticker.replace(".", "-")  # BRK.B on Wikipedia is BRK-B on Yahoo


# ---------------------------------------------------------------- cleaning

def clean_name(security):
    name = re.sub(r"\s*\(Class [A-Z]\)", "", security)
    m = re.match(r"^(.*) \(The\)$", name)  # "Home Depot (The)" -> "Home Depot"
    if m:
        name = m.group(1)
    name = re.sub(r" & (Company|Co\.)$", "", name)  # "Deere & Company" -> "Deere"
    name = re.sub(r",? (Inc\.|Incorporated|Corporation|Corp\.|Ltd\.|Limited|plc|Company)$", "", name)
    return name.strip()


def parse_hq(text):
    """'Saint Paul, Minnesota' -> ('Saint Paul', 'MN'). Returns (city, None) when unknown."""
    text = re.sub(r"\[\d+\]", "", text).strip()  # Wikipedia footnote markers like [2]
    parts = [p.strip() for p in text.split(",")]
    city, place = parts[0], parts[-1]
    if city == "New York City":
        city = "New York"
    code = STATES.get(place) or COUNTRIES.get(place)
    return city, code


def load_cities(refresh):
    def fetch():
        text = urllib.request.urlopen(CITIES_URL, timeout=60).read().decode()
        table = {}
        for row in csv.DictReader(io.StringIO(text)):
            key = f"{row['CITY'].lower()}|{row['STATE_CODE']}"
            table.setdefault(key, [round(float(row["LATITUDE"]), 2), round(float(row["LONGITUDE"]), 2)])
        return table
    return cached("us_cities", fetch, refresh)


# ---------------------------------------------------------------- checks

class Report:
    def __init__(self):
        self.items = []

    def error(self, ticker, text):
        self.items.append(("error", ticker, text))

    def check(self, ticker, text):
        self.items.append(("check", ticker, text))

    @property
    def errors(self):
        return [i for i in self.items if i[0] == "error"]

    def write(self, path, header):
        lines = [header, ""]
        for level in ("error", "check"):
            rows = [i for i in self.items if i[0] == level]
            title = "Errors (must fix before the file is written)" if level == "error" else "Worth a look"
            lines += [f"## {title}: {len(rows)}", ""]
            lines += [f"- **{t}** {msg}" for _, t, msg in sorted(rows, key=lambda r: r[1])] or ["None."]
            lines.append("")
        path.write_text("\n".join(lines))


def sentence_count(text, name=""):
    # Count sentence ends. First hide the company's own name ("Yum!"), initials ("A. O. Smith",
    # "U.S.") and abbreviations ("Inc.", "St."), whose dots and marks don't end a sentence.
    t = text.strip().replace(name, "X") if name else text.strip()
    t = re.sub(r"\b[A-Z]\.", "X", t)
    t = re.sub(r"\b(?:Inc|Co|St|Corp|Ltd|vs|Mr|Dr|No|Jr|Sr)\.", "X", t)
    return len(re.findall(r"[.!?][\"\u201d]?(?=\s+[A-Z\"(0-9]|$)", t))


def check_explainer(t, text, name, report):
    if not text:
        report.error(t, "has no explainer (run with --todo to see what's missing)")
        return
    n = sentence_count(text, name)
    if n != 2:
        report.check(t, f"explainer should be two sentences, looks like {n}")
    if "\u2014" in text or "\u2013" in text:
        report.check(t, "explainer has a dash; the copy rules say no em or en dashes")
    if len(text) > 300:
        report.check(t, f"explainer is long ({len(text)} characters); aim for under 300")
    if re.search(r"\b(leading|leader|innovative|cutting-edge|world-class|renowned|premier|iconic|"
                 r"robust|seamless|empower|solutions provider)\b", text, re.I):
        report.check(t, "explainer uses a hype word; say the concrete thing instead")
    if re.search(r"\bnot (just|only|merely)\b", text, re.I):
        report.check(t, "explainer uses a 'not just X' construction")


# ---------------------------------------------------------------- main build

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--offline", action="store_true", help="reuse the last download in pipeline/cache")
    ap.add_argument("--refresh-profiles", action="store_true", help="re-download Yahoo company profiles")
    ap.add_argument("--force", action="store_true", help="write companies.js even if there are errors")
    ap.add_argument("--todo", action="store_true", help="print companies without an explainer, then stop")
    args = ap.parse_args()

    overrides = json.loads((PIPE / "overrides.json").read_text())
    explainers = json.loads((PIPE / "explainers.json").read_text())
    explainers.pop("_about", None)
    report = Report()
    web = Web()

    # 1. Who is in the index.
    print("Reading the S&P 500 list")
    rows = cached("constituents", lambda: list(csv.DictReader(io.StringIO(
        urllib.request.urlopen(CONSTITUENTS_URL, timeout=60).read().decode()))), not args.offline)
    if not 495 <= len(rows) <= 510:
        report.error("ALL", f"the list has {len(rows)} rows; the index has about 503 share classes")

    # Alphabet, Fox and News Corp have two share classes in the index. The game wants one entry
    # per company, so keep the first class listed and fold the others into its market cap.
    by_cik = defaultdict(list)
    for r in rows:
        by_cik[r["CIK"]].append(r["Symbol"])
    companies, other_classes = [], {}
    for r in rows:
        group = by_cik[r["CIK"]]
        if r["Symbol"] != group[0]:
            continue
        other_classes[r["Symbol"]] = group[1:]
        companies.append(r)
    symbols = [yahoo_symbol(s) for r in rows for s in [r["Symbol"]]]

    # 2. Market numbers.
    if not args.offline or args.todo:
        print("Signing in to Yahoo Finance")
        web.yahoo_login()
    quotes = cached("quotes", lambda: web.quotes(symbols), not args.offline)
    profiles = {}
    if not args.offline or args.refresh_profiles or args.todo:
        def fetch_profiles():
            out = {}
            for i, s in enumerate(symbols):
                p = web.profile(s)
                out[s] = {k: p.get(k) for k in ("address1", "city", "state", "country", "longBusinessSummary", "industry")}
                if i % 50 == 49:
                    print(f"  profiles {i + 1}/{len(symbols)}")
                time.sleep(0.3)
            return out
        profiles = cached("profiles", fetch_profiles, args.refresh_profiles)
    elif (CACHE / "profiles.json").exists():
        profiles = json.loads((CACHE / "profiles.json").read_text())

    if args.todo:
        missing = [r for r in companies if r["Symbol"] not in explainers]
        for r in missing:
            p = profiles.get(yahoo_symbol(r["Symbol"]), {})
            print(f"\n{r['Symbol']} {clean_name(r['Security'])} ({r['GICS Sector']})\n  {p.get('longBusinessSummary') or 'no description on Yahoo'}")
        print(f"\n{len(missing)} companies need an explainer in pipeline/explainers.json")
        return

    cities = load_cities(not args.offline)

    # 3. Previous file, to catch big jumps between snapshots.
    previous = {}
    if OUT.exists():
        s = OUT.read_text()
        try:
            prev = json.loads(s[s.index("{", s.index("GAME_DATA")):s.rindex("}") + 1])
            previous = {c["ticker"]: c for c in prev["companies"]}
        except (ValueError, KeyError):
            pass

    # 4. Build one record per company, checking as we go.
    out, snapshot, quote_dates = [], [], Counter()
    for r in companies:
        t = r["Symbol"]
        q = quotes.get(yahoo_symbol(t))
        if not q:
            report.error(t, "Yahoo returned no quote")
            continue
        price = q.get("regularMarketPrice")
        if q.get("currency") != "USD":
            report.error(t, f"quote is in {q.get('currency')}, not USD")
        if q.get("regularMarketTime"):
            quote_dates[dt.datetime.fromtimestamp(q["regularMarketTime"], NEW_YORK).date()] += 1

        # Market cap, in US$ billions. Add the other share classes for Alphabet, Fox, News Corp.
        cap = q.get("marketCap")
        shares = q.get("sharesOutstanding")
        if not cap or not price:
            report.error(t, "missing price or market cap")
            continue
        if shares and other_classes[t] and abs(cap - price * shares) / cap < 0.02:
            # Yahoo counted only this class, so add the rest.
            for o in other_classes[t]:
                oq = quotes.get(yahoo_symbol(o), {})
                if oq.get("marketCap"):
                    cap += oq["marketCap"]
                else:
                    report.error(t, f"no quote for its other share class {o}")
        elif shares and not other_classes[t] and abs(cap - price * shares) / cap > 0.15:
            report.check(t, f"Yahoo's market cap ${cap/1e9:,.0f}B differs from price x listed shares "
                            f"(${price*shares/1e9:,.0f}B). Usually fine: Yahoo counts every share class, "
                            "including ones that don't trade or aren't in the index")
        cap_b = cap / 1e9

        # P/E = price / earnings per share over the last 12 months. A loss gives no meaningful
        # P/E, so the game stores null and shows "loss".
        eps = q.get("epsTrailingTwelveMonths")
        if eps is None:
            pe = None
            report.check(t, "Yahoo has no trailing earnings, so P/E is set to loss; confirm the company really lost money")
        elif eps <= 0:
            pe = None
        else:
            pe = price / eps
            ypa = q.get("trailingPE")
            if ypa and abs(ypa - pe) / pe > 0.05:
                report.check(t, f"P/E {pe:.1f} from price/EPS differs from Yahoo's own {ypa:.1f}")
            if pe > 150:
                report.check(t, f"P/E is {pe:.0f}; real but extreme, usually from earnings near zero")
            if pe < 4:
                report.check(t, f"P/E is {pe:.1f}; unusually low, often a one-time gain")

        # Dividend yield = yearly dividend per share / price, as a percent. Use the current
        # (forward) rate when Yahoo has it, and the last 12 months of payments otherwise.
        fwd, trail = q.get("dividendRate"), q.get("trailingAnnualDividendRate")
        basis = overrides["dividend_basis"].get(t, {}).get("use")
        rate = trail or 0 if basis == "trailing" else fwd if fwd is not None else (trail or 0)
        dy = rate / price * 100
        if fwd is not None and trail and abs(fwd - trail) / price * 100 > 1 and not basis:
            report.check(t, f"forward yield {fwd/price*100:.2f}% vs trailing {trail/price*100:.2f}%; "
                            "a dividend cut, raise or special payout")
        if dy > 8:
            report.check(t, f"dividend yield is {dy:.1f}%; high yields often mean a cut is expected")

        # Headquarters.
        hq = overrides["hq"].get(t, r["Headquarters Location"])
        city, st = parse_hq(hq)
        if not st:
            report.error(t, f"can't read a state or country from HQ '{hq}'; add it to overrides.json hq")
            continue
        lookup = re.sub(r"^St\. ", "Saint ", city).lower()  # the cities list spells out Saint
        coords = overrides["coords"].get(f"{city}, {st}") or cities.get(f"{lookup}|{st}")
        if not coords:
            report.error(t, f"no map location for {city}, {st}; add it to overrides.json coords")
            continue
        p = profiles.get(yahoo_symbol(t)) or {}
        if p.get("country") == "United States" and p.get("state") and p["state"] != st and t not in overrides["hq"]:
            report.check(t, f"Wikipedia says HQ is {city}, {st}; Yahoo says {p.get('city')}, {p.get('state')}")

        # Does Yahoo's name for this ticker look like the same company? Catches renamed tickers
        # and mistakes in the list.
        skip = {"inc", "the", "corp", "corporation", "company", "co", "group", "holdings", "plc", "ltd",
                "limited", "international", "companies", "of", "and"}
        words = lambda s: {w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if w not in skip}
        if not words(r["Security"]) & words(q.get("longName") or q.get("shortName")) and t not in overrides["names"]:
            report.check(t, f"the S&P list calls it {r['Security']}, Yahoo calls it {q.get('longName')}")

        # Compare with the previous snapshot.
        old = previous.get(t)
        if old and old.get("marketCapB"):
            ratio = cap_b / old["marketCapB"]
            if ratio > 2 or ratio < 0.5:
                report.check(t, f"market cap moved from ${old['marketCapB']:,.0f}B to ${cap_b:,.0f}B since the last file")

        rec = {
            "ticker": t,
            "name": overrides["names"].get(t, clean_name(r["Security"])),
            "sector": SECTOR_SHORT.get(r["GICS Sector"]),
            "marketCapB": round(cap_b) if cap_b >= 100 else round(cap_b, 1),
            "pe": None if pe is None else round(pe, 1),
            "dividendYield": round(dy, 2),
            "city": city, "state": st, "lat": coords[0], "lon": coords[1],
            "explainer": explainers.get(t, ""),
            "aliases": overrides["aliases"].get(t, ""),
        }
        if not rec["sector"]:
            report.error(t, f"unknown sector '{r['GICS Sector']}'")
        check_explainer(t, rec["explainer"], rec["name"], report)
        out.append(rec)
        snapshot.append({"ticker": t, "price": price, "sharesOutstanding": shares, "marketCap": cap,
                         "epsTTM": eps, "yahooPE": q.get("trailingPE"), "dividendRateForward": fwd,
                         "dividendRateTrailing": trail, "quoteTime": q.get("regularMarketTime")})

    names = Counter(c["name"].lower() for c in out)
    for c in out:
        if names[c["name"].lower()] > 1:
            report.error(c["ticker"], f"two companies share the name '{c['name']}'")
    for t in explainers:
        if t not in {c["ticker"] for c in out}:
            report.check(t, "has an explainer but is no longer in the index; delete it from explainers.json")

    # 5. The snapshot date is the trading day most quotes came from.
    as_of = quote_dates.most_common(1)[0][0] if quote_dates else dt.date.today()
    stale = sum(n for d, n in quote_dates.items() if (as_of - d).days > 4)
    if stale:
        report.check("ALL", f"{stale} quotes are more than four days older than the rest")
    built = dt.date.today()
    fmt = lambda d: d.strftime("%b %-d, %Y") if sys.platform != "win32" else d.strftime("%b %#d, %Y")

    # 5b. The daily answer list (see answer_schedule.py for the rules).
    schedule_text = answer_schedule.update(SCHEDULE, out, overrides, report)

    report.write(PIPE / "check-report.md",
                 f"# Data check, {fmt(built)}\n\nPrices from the {fmt(as_of)} close. {len(out)} companies.")
    print(f"\n{len(out)} companies, prices from {fmt(as_of)}. "
          f"{len(report.errors)} errors, {len(report.items) - len(report.errors)} things worth a look. "
          "See pipeline/check-report.md")
    if report.errors and not args.force:
        sys.exit("Not writing data/companies.js because of the errors above. Fix them, or pass --force.")

    # 6. Write the files. Alphabetical by ticker, so a refresh only moves companies that
    # joined or left the index.
    out.sort(key=lambda c: c["ticker"])
    with open(PIPE / "snapshot.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(snapshot[0]))
        w.writeheader()
        w.writerows(sorted(snapshot, key=lambda s: s["ticker"]))
    body = ",\n".join("    " + json.dumps(c, ensure_ascii=False, separators=(",", ":")) for c in out)
    meta = {"asOf": fmt(as_of), "compiled": fmt(built),
            "source": "Prices, earnings and dividends from Yahoo Finance. Company list, sectors and headquarters from Wikipedia."}
    OUT.write_text(HEADER + "window.GAME_DATA = {\n"
                   + "".join(f"  {json.dumps(k)}: {json.dumps(v)},\n" for k, v in meta.items())
                   + '  "companies": [\n' + body + "\n  ]\n};\n")
    SCHEDULE.write_text(schedule_text)
    print(f"Wrote {OUT.relative_to(ROOT)} and {SCHEDULE.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
