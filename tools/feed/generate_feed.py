#!/usr/bin/env python3
"""Tarkibti daily match-feed generator.

Sources (no signup / no API key):
  * ESPN public scoreboard JSON per league slug (fixtures, scores, live
    clock, venue, team crest URLs). Unofficial endpoint - see README for
    the risk note and the key-ready fallback plan.
  * TheSportsDB free test key "123" for the Egyptian Premier League
    (league 4829), which ESPN does not carry. Test key caps results
    (observed <=3 events/day for the league); a free personal key can be
    dropped in via THESPORTSDB_KEY env var later without code changes.

Our own layer: rights.json (league -> broadcasting channels per
satellite) and teams_ar.json (Arabic team names). Commentator is never
invented: neither source provides it, so the field is omitted.

Output: matches.json in the app's existing schema, meta.sample=false,
with generatedAt + source attribution. Times are Africa/Cairo local,
dayOffset is relative to the Cairo date at generation time.

Usage: generate_feed.py [--out PATH] [--date YYYY-MM-DD]
Cron / GitHub Action friendly: stdlib only, exit non-zero on failure,
never writes a partial/empty feed over a good one.
"""
import argparse
import json
import os
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
CAIRO = ZoneInfo("Africa/Cairo")
UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36",
      "Accept": "application/json", "Accept-Encoding": "identity"}

# code, ESPN slug, Arabic name
ESPN_LEAGUES = [
    ("PL", "eng.1", "الدوري الإنجليزي"),
    ("PD", "esp.1", "الدوري الإسباني"),
    ("SA", "ita.1", "الدوري الإيطالي"),
    ("BL", "ger.1", "الدوري الألماني"),
    ("FL1", "fra.1", "الدوري الفرنسي"),
    ("CL", "uefa.champions", "دوري أبطال أوروبا"),
    ("EL", "uefa.europa", "الدوري الأوروبي"),
    ("ECL", "uefa.europa.conf", "دوري المؤتمر الأوروبي"),
    ("CAF_CL", "caf.champions", "دوري أبطال أفريقيا"),
    ("CAF_CC", "caf.confederation", "كأس الكونفدرالية الأفريقية"),
    ("KSA", "ksa.1", "الدوري السعودي"),
    ("TUR", "tur.1", "الدوري التركي"),
    ("NED", "ned.1", "الدوري الهولندي"),
    ("POR", "por.1", "الدوري البرتغالي"),
    ("FAC", "eng.fa", "كأس إنجلترا"),
    ("CDR", "esp.copa_del_rey", "كأس ملك إسبانيا"),
    ("CIT", "ita.coppa_italia", "كأس إيطاليا"),
    ("DFB", "ger.dfb_pokal", "كأس ألمانيا"),
    ("CDF", "fra.coupe_de_france", "كأس فرنسا"),
]
EGYPT_TSDB_ID = 4829


def fetch_json(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def load_json(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


TEAMS_AR = load_json("teams_ar.json")
RIGHTS = load_json("rights.json")
# Bundled crest keys already in the app (assets/logos/team_<key>.png)
CREST_KEYS = {
    "الأهلي": "al_ahly", "الزمالك": "zamalek", "بيراميدز": "pyramids",
    "المصري": "al_masry", "الإسماعيلي": "ismaily",
    "الاتحاد السكندري": "ittihad_alex", "أرسنال": "arsenal",
    "تشيلسي": "chelsea", "ليفربول": "liverpool",
    "مانشستر سيتي": "man_city", "ريال مدريد": "real_madrid",
    "برشلونة": "barcelona", "أتلتيكو مدريد": "atletico_madrid",
    "إشبيلية": "sevilla", "إنتر": "inter", "يوفنتوس": "juventus",
    "بايرن ميونخ": "bayern", "بوروسيا دورتموند": "dortmund",
    "باير ليفركوزن": "leverkusen", "باريس سان جيرمان": "psg",
}


_crest_keys_file = HERE / "teams_crest_keys.json"
BUNDLED_CRESTS = (json.loads(_crest_keys_file.read_text(encoding="utf-8"))
                  if _crest_keys_file.exists() else {})


def team_obj(name_en, crest_url=""):
    name_ar = TEAMS_AR.get(name_en, name_en)
    obj = {"name": name_ar, "nameEn": name_en,
           "crest": CREST_KEYS.get(name_ar) or BUNDLED_CRESTS.get(name_en, "")}
    if crest_url:
        obj["crestUrl"] = crest_url
    return obj


def broadcast_for(code):
    keys = RIGHTS["leagues"].get(code, [])
    return [dict(RIGHTS["channels"][k]) for k in keys if k in RIGHTS["channels"]]


def espn_matches(code, slug, name_ar, day, today):
    url = (f"https://site.api.espn.com/apis/site/v2/sports/soccer/"
           f"{slug}/scoreboard?dates={day:%Y%m%d}")
    data = fetch_json(url)
    out = []
    for e in data.get("events", []):
        comp = (e.get("competitions") or [{}])[0]
        comps = comp.get("competitors") or []
        home = next((c for c in comps if c.get("homeAway") == "home"), None)
        away = next((c for c in comps if c.get("homeAway") == "away"), None)
        if not home or not away:
            continue
        kickoff_utc = datetime.fromisoformat(
            e["date"].replace("Z", "+00:00"))
        kickoff = kickoff_utc.astimezone(CAIRO)
        st = (comp.get("status") or e.get("status") or {})
        state = (st.get("type") or {}).get("state", "pre")
        status = {"pre": "upcoming", "in": "live", "post": "finished"}.get(
            state, "upcoming")
        m = {
            "id": int(e["id"]) if str(e.get("id", "")).isdigit() else abs(hash(e["id"])) % 10**9,
            "dayOffset": (kickoff.date() - today).days,
            "date": kickoff.strftime("%Y-%m-%d"),
            "time": kickoff.strftime("%H:%M"),
            "status": status,
            "competition": {"code": code, "name": name_ar},
            "homeTeam": team_obj(home["team"]["displayName"],
                                 home["team"].get("logo", "")),
            "awayTeam": team_obj(away["team"]["displayName"],
                                 away["team"].get("logo", "")),
            "stadium": (comp.get("venue") or {}).get("fullName", ""),
            "broadcast": broadcast_for(code),
            "source": "espn",
        }
        if status in ("live", "finished"):
            m["score"] = f"{home.get('score', '')} - {away.get('score', '')}"
        if status == "live":
            clock = st.get("displayClock", "")
            if clock:
                m["minute"] = clock if clock.endswith("'") else clock + "'"
        out.append(m)
    return out


def egypt_matches(day, today):
    key = os.environ.get("THESPORTSDB_KEY", "123")
    url = (f"https://www.thesportsdb.com/api/v1/json/{key}/eventsday.php"
           f"?d={day:%Y-%m-%d}&l={EGYPT_TSDB_ID}")
    data = fetch_json(url)
    out = []
    for e in data.get("events") or []:
        ts = e.get("strTimestamp") or ""
        if ts:
            kickoff = datetime.fromisoformat(
                ts.replace("Z", "+00:00")).astimezone(CAIRO)
        else:
            kickoff = datetime.combine(
                day, datetime.strptime(e.get("strTime") or "00:00:00",
                                       "%H:%M:%S").time(),
                tzinfo=timezone.utc).astimezone(CAIRO)
        raw_status = (e.get("strStatus") or "NS").upper()
        status = ("finished" if raw_status in ("FT", "AET", "PEN")
                  else "live" if raw_status not in ("NS", "TBD", "PST", "CANC")
                  else "upcoming")
        m = {
            "id": int(e["idEvent"]),
            "dayOffset": (kickoff.date() - today).days,
            "date": kickoff.strftime("%Y-%m-%d"),
            "time": kickoff.strftime("%H:%M"),
            "status": status,
            "competition": {"code": "EGY", "name": "الدوري المصري"},
            "homeTeam": team_obj(e.get("strHomeTeam", ""),
                                 e.get("strHomeTeamBadge", "") or ""),
            "awayTeam": team_obj(e.get("strAwayTeam", ""),
                                 e.get("strAwayTeamBadge", "") or ""),
            "stadium": e.get("strVenue", "") or "",
            "broadcast": broadcast_for("EGY"),
            "source": "thesportsdb",
        }
        hs, as_ = e.get("intHomeScore"), e.get("intAwayScore")
        if status in ("live", "finished") and hs is not None and as_ is not None:
            m["score"] = f"{hs} - {as_}"
        if status == "live" and e.get("strProgress"):
            m["minute"] = str(e["strProgress"]) + "'"
        out.append(m)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE.parent.parent / "feed" / "matches.json"))
    ap.add_argument("--date", help="Cairo 'today' override YYYY-MM-DD")
    args = ap.parse_args()

    today = (datetime.strptime(args.date, "%Y-%m-%d").date()
             if args.date else datetime.now(CAIRO).date())
    days = [today - timedelta(days=1), today, today + timedelta(days=1)]

    matches, errors = [], []
    jobs = [(f"espn {slug} {day}",
             lambda c=code, s=slug, n=name_ar, d=day:
             espn_matches(c, s, n, d, today))
            for code, slug, name_ar in ESPN_LEAGUES for day in days]
    jobs += [(f"thesportsdb egypt {day}",
              lambda d=day: egypt_matches(d, today)) for day in days]
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(fn): label for label, fn in jobs}
        for fut, label in futures.items():
            try:
                matches += fut.result()
            except Exception as exc:  # keep going; report at the end
                errors.append(f"{label}: {exc}")

    # De-dupe (same event can appear on adjacent scoreboard days in UTC),
    # keep only the -1/0/+1 Cairo window, sort by day then kick-off.
    seen, unique = set(), []
    for m in matches:
        k = (m["competition"]["code"], m["id"])
        if k in seen or m["dayOffset"] not in (-1, 0, 1):
            continue
        seen.add(k)
        unique.append(m)
    unique.sort(key=lambda m: (m["dayOffset"], m["time"],
                               m["competition"]["name"]))

    if not unique:
        print("ERROR: no matches fetched; refusing to write empty feed",
              file=sys.stderr)
        for e in errors:
            print(" ", e, file=sys.stderr)
        return 1

    feed = {
        "meta": {
            "sample": False,
            "generatedAt": datetime.now(CAIRO).isoformat(timespec="seconds"),
            "timezone": "Africa/Cairo",
            "source": "ESPN scoreboard (per-league) + TheSportsDB (Egyptian PL); "
                      "broadcast channels: Tarkibti curated rights mapping",
            "note": "مباريات حقيقية — القنوات الناقلة حسب حقوق البث المعتادة لكل بطولة، ورقم قناة beIN الدقيق بيعلنه الناقل قبل الماتش.",
            "schema": "football-data.org-like + broadcast[] curated layer",
            "errors": errors,
        },
        "matches": unique,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(feed, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    tmp.replace(out)
    by_day = {d: sum(1 for m in unique if m["dayOffset"] == d)
              for d in (-1, 0, 1)}
    by_league = {}
    for m in unique:
        by_league[m["competition"]["name"]] = \
            by_league.get(m["competition"]["name"], 0) + 1
    print(f"wrote {out}: {len(unique)} matches, by day {by_day}")
    print("by league:", json.dumps(by_league, ensure_ascii=False))
    if errors:
        print(f"warnings ({len(errors)}):", *errors, sep="\n  ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
