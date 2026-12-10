# What a contributor publishes

Every contributor publishes the same three things: **records**, grouped into
**daily bundles**, each with a **signed manifest**. Viewers reject anything
that doesn't match. Machine-readable rules: [`schema/record.schema.json`](schema/record.schema.json).
Reference checker: `csn.schema.validate_record` and `csn.bundle.verify_directory`.

## 1. Record (`csn-record/1`)

One averaged reading for one grid cell over one time bucket. One JSON object
per line.

| Field | Type | Required | Rule |
|---|---|---|---|
| `kind` | string | yes | `"stationary"` (fixed sensor) or `"portable"` (moving sensor) |
| `time` | string | yes | Start of the bucket, UTC, `YYYY-MM-DDTHH:MM:00Z`, aligned to `bucket_minutes` |
| `bucket_minutes` | integer | yes | Averaging window, 1–1440, must divide 1440 (e.g. 10, 60) |
| `lat`, `lon` | number | yes | **Centre of the grid cell**, never the sensor's position |
| `grid_km` | number | yes | Cell size, at least 1 km (5 km recommended) |
| `n` | integer | yes | How many raw readings were averaged |
| `trip` | string | portable only | Per-trip ID: an HMAC under your secret, `[0-9a-z_-]{1,64}` |
| `sensor` | string | stationary only | Your own short ID for the sensor, `[0-9a-z_-]{1,64}`, not a model or place |
| `pm1`, `pm25`, `pm10` | number | at least one measurement | µg/m³ |
| `temperature` | number | optional | °C |
| `humidity` | number | optional | % RH |
| `pressure` | number | optional | hPa |

**Rejected outright:**
- Any other field: battery, GPS accuracy, VOC index, device name, labels.
- Coordinates that aren't a grid-cell centre.
- A grid finer than 1 km.
- Misaligned times and out-of-range values.

These rules are the privacy guarantee: a publisher can't leak an exact
position or a device fingerprint, even by mistake, because every viewer
refuses it.

Portable example:

```json
{"bucket_minutes":10,"grid_km":5.0,"kind":"portable","lat":12.29519,"lon":76.58127,"n":12,"pm10":40.2,"pm25":31.5,"time":"2026-12-01T10:10:00Z","trip":"a1b2c3d4e5f60718"}
```

Stationary example:

```json
{"bucket_minutes":60,"grid_km":5.0,"kind":"stationary","lat":12.29519,"lon":76.58127,"n":60,"pm25":12.0,"sensor":"station","time":"2026-12-01T10:00:00Z"}
```

Grid centres come from `csn.release.snap_to_grid(lat, lon, grid_km)`: rows
`grid_km` tall from −90°, each row's cells `grid_km` wide at the row's centre
latitude, rounded to 5 decimals.

## 2. Daily bundle

For each publisher and day, two files in that publisher's folder:

```
<publisher-id>/
  2026-12-01.ndjson          records for that UTC day, canonical JSON, one per line, sorted
  2026-12-01.manifest.json   the signed manifest below
```

Canonical JSON means sorted keys, no spaces, UTF-8, `\n` line endings. Records
are sorted by (`time`, `trip`/`sensor`, `lat`, `lon`). Days are append-only: a
past day is never rewritten. The newest day may be replaced while it is still
the current UTC day (hourly updates); nothing links to it until the next day
exists, so the chain is unaffected.

## 3. Manifest (`csn-bundle/1`)

| Field | Meaning |
|---|---|
| `format` | `"csn-bundle/1"` |
| `record_schema` | `"csn-record/1"` |
| `publisher` | `{"ed25519": hex public key, "mldsa65": base64 public key}` |
| `date` | `YYYY-MM-DD` |
| `data_sha256` | SHA-256 of the `.ndjson` file's bytes |
| `count` | number of records |
| `prev` | SHA-256 of the previous day's **complete** manifest (signatures included), or `null` for the first day |
| `created` | UTC time the bundle was made |
| `sigs` | `{"ed25519": base64, "mldsa65": base64}` over the canonical JSON of every field above |

**Both signatures must verify.** That's what makes it post-quantum: Ed25519
plus ML-DSA-65 (FIPS 204). The publisher ID is the first 32 hex characters of
SHA-256 over the canonical `publisher` object.

## Identities

- **Fixed sensor:** one long-lived identity. It builds a track record.
- **Portable sensor:** a new identity per trip, derived from your secret, so
  trips can't be linked to each other or to your fixed sensor.

Identities have **no names or labels in published data**. Viewers show only
the kind and the publisher ID.
