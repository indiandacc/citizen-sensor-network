"""Minimal publisher: filter your readings, sign daily bundles, verify them, build the map.

Uses only this repository's code. Run from the repo root:

    python examples/publish_example.py <output-dir>

It uses synthetic readings around an arbitrary point. Replace `my_readings()`
with your own data: a list of dicts with a timezone-aware `ts`, `lat`/`lon`
(portable sensors only) and the measurements you have.
"""

from __future__ import annotations

import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from csn import bundle, viewer  # noqa: E402
from csn.release import Reading, ReleasePolicy, release_portable, release_stationary  # noqa: E402

ORIGIN = (12.30, 76.60)  # arbitrary; use your own data instead


def my_readings(now: datetime) -> tuple[list[dict], list[dict]]:
    """Synthetic data: a fixed sensor every minute for 6 days, and one walk."""
    fixed = [{"ts": now - timedelta(days=6) + timedelta(minutes=m),
              "pm25": 20 + 10 * math.sin(m / 180), "pm10": 30 + 12 * math.sin(m / 180)}
             for m in range(6 * 24 * 60)]
    walk, start = [], now - timedelta(days=5)
    # 2 h at one place, a 20 km walk east at 5 km/h, 2 h at another place.
    for k in range(240):
        walk.append({"ts": start + timedelta(seconds=30 * k), "lat": ORIGIN[0], "lon": ORIGIN[1], "pm25": 25.0})
    for k in range(1, 481):
        km = 20 * k / 480
        walk.append({"ts": start + timedelta(hours=2, seconds=30 * k), "lat": ORIGIN[0],
                     "lon": ORIGIN[1] + km / (111.32 * math.cos(math.radians(ORIGIN[0]))), "pm25": 40.0 + k % 7})
    end_lon = walk[-1]["lon"]
    for k in range(240):
        walk.append({"ts": start + timedelta(hours=6, seconds=30 * k), "lat": ORIGIN[0], "lon": end_lon, "pm25": 25.0})
    return fixed, walk


def as_reading(d: dict) -> Reading:
    metrics = {k: v for k, v in d.items() if k not in ("ts", "lat", "lon", "gps_accuracy")}
    return Reading(ts=d["ts"], lat=d.get("lat"), lon=d.get("lon"), gps_accuracy=d.get("gps_accuracy"), metrics=metrics)


def sign_days(records: list[dict], key: bundle.PublisherKey, folder: Path) -> None:
    """One bundle per UTC day, each linked to the previous one."""
    by_day: dict[str, list[dict]] = {}
    for r in records:
        by_day.setdefault(r["time"][:10], []).append(r)
    prev = bundle.latest_manifest(folder) if folder.exists() else None
    for day in sorted(by_day):
        if (folder / f"{day}.manifest.json").exists():
            continue  # past days are final
        data, manifest = bundle.build_bundle(by_day[day], day=day, key=key, prev_manifest=prev)
        bundle.write_bundle(folder, data, manifest)
        prev = manifest


def main(out: Path) -> int:
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    secret = b"replace-with-32-random-bytes-kept-only-on-your-machine"  # e.g. secrets.token_hex(32), stored privately
    fixed_raw, walk_raw = my_readings(now)
    bundles = out / "bundles"

    # Fixed sensor: hourly means at a public point you CHOOSE (e.g. a town centre), never from GPS.
    fixed = release_stationary([as_reading(d) for d in fixed_raw], public_lat=ORIGIN[0], public_lon=ORIGIN[1],
                               sensor_id="station", now=now, policy=ReleasePolicy(hold_days=0))
    key = bundle.derive_key(secret, "station")
    sign_days(fixed.records, key, bundles / bundle.publisher_id(key.public()))
    print(f"fixed sensor: {fixed.stats.get('released_readings', 0)} readings -> {len(fixed.records)} hourly records")

    # Portable sensor: default rules (stays removed, 5 km grid, 4-day hold); one identity per trip.
    portable = release_portable([as_reading(d) for d in walk_raw], secret=secret, now=now)
    by_trip: dict[str, list[dict]] = {}
    for r in portable.records:
        by_trip.setdefault(r["trip"], []).append(r)
    for trip, recs in by_trip.items():
        tkey = bundle.derive_key(secret, f"trip:{trip}")
        sign_days(recs, tkey, bundles / bundle.publisher_id(tkey.public()))
    print(f"portable: {len(walk_raw)} raw readings -> {len(portable.records)} records in {len(by_trip)} trip(s); "
          f"dropped near stays: {portable.stats.get('dropped_near_stay', 0)}")

    # Verify everything exactly as a viewer would, then build the page.
    for folder in sorted(p for p in bundles.iterdir() if p.is_dir()):
        report = bundle.verify_directory(folder)
        print(f"verify {folder.name[:8]}: {'ok' if report.ok else 'FAILED'} ({len(report.days)} days, {report.records} records)")
    data = viewer.build(bundles, out / "index.html")
    print(f"map: {out / 'index.html'} ({len(data['identities'])} identities, {len(data['failures'])} rejected)")
    return 0 if not data["failures"] else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        raise SystemExit(2)
    raise SystemExit(main(Path(sys.argv[1])))
