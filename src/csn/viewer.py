"""Build a single-file map page from bundle folders.

Verifies every publisher's bundles (both signatures, hashes, chain) and writes
one self-contained HTML file (template: viewer_page.html): an India map with
each record drawn as its grid cell, coloured by India's NAQI PM2.5 bands, a
time slider with playback, an hourly timeline, and daily/weekly patterns for
the fixed station. Only bundles that verify are drawn; failures are listed.

    python -m csn.viewer <bundles dir> <out.html> [third-party snapshot.json | -] [history.json]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from . import bundle as b
from .schema import FIELDS, RECORD_SCHEMA


def anonymous_label(kind: str, publisher: str) -> str:
    """The only name a viewer shows: what kind of sensor, and its key ID. No places or devices."""
    return f"{'Fixed sensor' if kind == 'stationary' else 'Mobile trip'} · {publisher[:8]}"


def collect(root: Path) -> dict:
    root = Path(root)
    index = json.loads((root / "index.json").read_text("utf-8")) if (root / "index.json").exists() else []
    meta_by_pid = {row["publisher"]: row for row in index}
    identities, failures = [], []
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        report = b.verify_directory(folder)
        meta = meta_by_pid.get(folder.name, {})
        if not report.ok or report.publisher != folder.name:
            failures.append({"publisher": folder.name, "label": anonymous_label(meta.get("kind", "?"), folder.name),
                             "errors": report.errors or ["folder name does not match publisher"]})
            continue
        records = []
        for day in report.days:
            for line in (folder / f"{day}.ndjson").read_bytes().splitlines():
                records.append(json.loads(line))
        kind = records[0].get("kind") if records else "?"
        identities.append({
            "publisher": folder.name, "label": anonymous_label(kind, folder.name),
            "kind": kind,
            "profile": meta.get("profile", "public"), "days": len(report.days),
            "first": report.days[0], "last": report.days[-1], "records": records,
        })
    schema = [{"field": k, "type": v[0].__name__, "required": v[1], "range": list(v[2]) if v[2] else None,
               "rule": v[3]} for k, v in FIELDS.items()]
    return {"identities": identities, "failures": failures, "schema": {"id": RECORD_SCHEMA, "fields": schema}}


PAGE = Path(__file__).with_name("viewer_page.html").read_text(encoding="utf-8")


def build(root: Path, out: Path, others: Path | None = None, history: Path | None = None) -> dict:
    """``others``: optional third-party snapshot (mugilu index.json) embedded as a fallback.
    ``history``: optional hourly third-party history (OpenAQ export) for playback. Private
    builds only until each provider's redistribution terms are checked."""
    data = collect(root)
    payload = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    other = "null"
    if others and Path(others).exists():
        snap = json.loads(Path(others).read_text("utf-8"))
        keep = ("name", "city", "provider", "lat", "lon", "pollutants", "aqi", "band", "ts")
        slim = {"generated_at": snap.get("generated_at"),
                "stations": [{k: st.get(k) for k in keep} for st in snap.get("stations", [])]}
        other = json.dumps(slim, separators=(",", ":")).replace("</", "<\\/")
    hist = "null"
    if history and Path(history).exists():
        from datetime import datetime
        h = json.loads(Path(history).read_text("utf-8"))
        def hour(iso):
            return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() // 3600)
        def ist_day(date_str):  # 'YYYY-MM-DD' (local IST date) -> days since epoch in IST
            return int(datetime.fromisoformat(date_str + "T00:00:00+05:30").timestamp() // 86400 + (5.5 / 24) // 1)

        def ok(val):
            return val is not None and 0 <= float(val) < 2000

        raw = h.get("stations", [])
        raw = list(raw.values()) if isinstance(raw, dict) else raw   # multi-year format is keyed by sensor id
        stations = []
        for st in raw:
            if st.get("lat") is None or st.get("lon") is None:
                continue
            hourly = st.get("series") or st.get("hourly") or []
            pts = sorted((hour(t), round(float(val), 1)) for t, val in hourly if t and ok(val))
            days = sorted((int(datetime.fromisoformat(d + "T12:00:00+05:30").timestamp() // 86400), round(float(val), 1))
                          for d, val in st.get("daily", []) if d and ok(val))
            if not pts and not days:
                continue
            stations.append({"n": st.get("name") or "", "c": st.get("locality") or "", "p": st.get("provider") or "",
                             "lat": st["lat"], "lon": st["lon"], "h": [p[0] for p in pts], "v": [p[1] for p in pts],
                             "d": [x[0] for x in days], "dv": [x[1] for x in days]})
        hist = json.dumps({"source": h.get("source"), "since": h.get("since"), "stations": stations},
                          separators=(",", ":")).replace("</", "<\\/")
    Path(out).write_text(PAGE.replace("__DATA__", payload).replace("__OTHERS__", other).replace("__HISTORY__", hist),
                         encoding="utf-8")
    return data


def main(argv=None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if len(argv) not in (2, 3, 4):
        print(__doc__)
        return 2
    data = build(Path(argv[0]), Path(argv[1]), Path(argv[2]) if len(argv) >= 3 and argv[2] != "-" else None,
                 Path(argv[3]) if len(argv) == 4 else None)
    print(f"verified identities: {len(data['identities'])}, rejected: {len(data['failures'])}")
    for f in data["failures"]:
        print("  REJECTED", f["label"], f["errors"][:3])
    return 0 if not data["failures"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
