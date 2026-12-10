"""Fetch PM2.5 history from OpenAQ v3 for a bounding box (daily means) and the
stations nearest a point (hourly). Resumable: progress is saved after each station.

    OPENAQ_KEY=... python tools/openaq_fetch.py --bbox 74,8,84.5,19 --days 1095 \
        --near LAT,LON --near-count 10 --near-hours 8760 --out history.json

Data comes from OpenAQ (attribution required) and keeps each provider's licence.
Requests stay under the free tier (about 1 per second).
"""
import argparse, json, math, os, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

BASE = "https://api.openaq.org/v3"
_last = [0.0]


def get(key, path, **params):
    for attempt in range(8):
        wait = 1.05 - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        req = urllib.request.Request(f"{BASE}{path}?{urllib.parse.urlencode(params)}",
                                     headers={"X-API-Key": key, "User-Agent": "csn-history-fetch/0.1"})
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(60); continue
            if e.code >= 500:
                time.sleep(5 * (attempt + 1)); continue
            raise
        except (urllib.error.URLError, TimeoutError):
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"giving up on {path}")


def paged(key, path, **params):
    page, out = 1, []
    while True:
        d = get(key, path, limit=1000, page=page, **params)
        res = d.get("results") or []
        out += res
        if len(res) < 1000:
            return out
        page += 1


def km(a, b, c, d):
    return math.hypot((d - b) * 111.32 * math.cos(math.radians((a + c) / 2)), (c - a) * 110.57)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bbox", required=True, help="minLon,minLat,maxLon,maxLat")
    ap.add_argument("--days", type=int, default=1095)
    ap.add_argument("--near", help="LAT,LON for the hourly set")
    ap.add_argument("--near-count", type=int, default=10)
    ap.add_argument("--near-hours", type=int, default=8760)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    key = os.environ["OPENAQ_KEY"]
    now = datetime.now(timezone.utc)
    state = json.load(open(a.out)) if os.path.exists(a.out) else {"source": "OpenAQ (api.openaq.org/v3)", "stations": {}}
    state["generated_at"] = now.isoformat()

    locs = paged(key, "/locations", bbox=a.bbox)
    sensors = []
    for L in locs:
        c = L.get("coordinates") or {}
        for s in L.get("sensors", []):
            if (s.get("parameter") or {}).get("name") == "pm25" and c.get("latitude") is not None:
                sensors.append({"sensor": s["id"], "name": L.get("name"), "locality": L.get("locality"),
                                "provider": (L.get("provider") or {}).get("name"), "lat": c["latitude"], "lon": c["longitude"],
                                "last": ((L.get("datetimeLast") or {}).get("utc")) or ""})
    since_days = (now - timedelta(days=a.days)).isoformat()
    sensors = [s for s in sensors if s["last"] >= since_days]
    print(f"locations {len(locs)}, pm25 sensors active in window {len(sensors)}", flush=True)

    near = set()
    if a.near:
        lat, lon = (float(x) for x in a.near.split(","))
        near = {s["sensor"] for s in sorted(sensors, key=lambda s: km(lat, lon, s["lat"], s["lon"]))[:a.near_count]}

    for i, s in enumerate(sensors, 1):
        rec = state["stations"].setdefault(str(s["sensor"]), {**{k: s[k] for k in ("name", "locality", "provider", "lat", "lon")}})
        if "daily" not in rec:
            days = paged(key, f"/sensors/{s['sensor']}/days", datetime_from=since_days, datetime_to=now.isoformat())
            rec["daily"] = [[(r.get("period") or {}).get("datetimeFrom", {}).get("local", "")[:10], r.get("value")]
                            for r in days if r.get("value") is not None]
        if s["sensor"] in near and "hourly" not in rec:
            hrs = paged(key, f"/sensors/{s['sensor']}/hours", datetime_from=(now - timedelta(hours=a.near_hours)).isoformat(),
                        datetime_to=now.isoformat())
            rec["hourly"] = [[(r.get("period") or {}).get("datetimeFrom", {}).get("utc"), r.get("value")]
                             for r in hrs if r.get("value") is not None]
        json.dump(state, open(a.out + ".tmp", "w")); os.replace(a.out + ".tmp", a.out)
        if i % 10 == 0:
            print(f"{i}/{len(sensors)}", flush=True)
    n_d = sum(len(v.get("daily", [])) for v in state["stations"].values())
    n_h = sum(len(v.get("hourly", [])) for v in state["stations"].values())
    print(f"done: {len(state['stations'])} stations, {n_d} daily values, {n_h} hourly values", flush=True)


if __name__ == "__main__":
    main()
