# Set up your own publisher

There's no packaged contributor kit yet. What exists is the set of building
blocks the first publisher uses, all in `src/csn`. This page shows how to put
them together. Read [PRIVACY.md](PRIVACY.md) first.

**Outside contributors' data won't be shown by default yet.** The map shows
publishers it trusts. Until there's a way to check calibration and vouch for
sensors without costing contributors their privacy, a new publisher's data
stays off the default view. You can still run all of this for yourself and
build your own map.

## The building blocks

| Step | Function |
|---|---|
| Filter a portable sensor's readings | `csn.release.release_portable(readings, secret=..., now=...)` |
| Hourly means for a fixed sensor at a point you choose | `csn.release.release_stationary(readings, public_lat=..., public_lon=..., sensor_id=..., now=...)` |
| Check a record against the schema | `csn.schema.validate_record(record)` |
| An identity (Ed25519 + ML-DSA-65 keys) from your secret | `csn.bundle.derive_key(secret, label)` |
| Sign one day | `csn.bundle.build_bundle(records, day=..., key=..., prev_manifest=...)` |
| Write it, never overwriting a past day | `csn.bundle.write_bundle(folder, data, manifest)` |
| Verify a publisher's folder as a viewer would | `csn.bundle.verify_directory(folder)` |
| Build the map page from bundle folders | `csn.viewer.build(bundles_dir, "index.html")` |

## A runnable example

[`examples/publish_example.py`](examples/publish_example.py) does the whole
thing with synthetic data:
1. filters a fixed sensor and a walk
2. signs daily bundles, with one identity for the fixed sensor and one per trip
3. verifies every folder
4. builds the page

```
pip install -e .
python examples/publish_example.py /tmp/csn-example
```

Output:

```
fixed sensor: 8640 readings -> 144 hourly records
portable: 960 raw readings -> 14 records in 1 trip(s); dropped near stays: 721
verify 7344fee1: ok (7 days, 144 records)
verify e917ef9b: ok (1 days, 14 records)
map: /tmp/csn-example/index.html (2 identities, 0 rejected)
```

The key IDs differ if you change the secret. To use your own data, replace
`my_readings()` with readings shaped like:

```python
{"ts": datetime(..., tzinfo=timezone.utc), "lat": 12.3, "lon": 76.6, "pm25": 31.5, "pm10": 40.2}
```

`lat`/`lon` are for portable sensors only. A fixed sensor's position is the
public point you pass in, never its GPS.

Set your secret once, e.g. `secrets.token_hex(32)`. Store it outside every
repository, readable only by you, and never change it: it's what keeps your
identities stable.

## Hosting

The pattern the first publisher uses:

1. **A publishing-only account** at a git host, with a separate email. It
   holds two public repositories: one for code, if you fork it, and one static
   site, for example a GitHub Pages user site.
2. **A deploy key scoped to the site repository only**, generated on the
   machine that publishes. Its private half never leaves that machine. A leaked
   key can then change only the site, nothing else.
3. **A fresh history.** Never transfer a repository from a personal account.
4. **An hourly job** that filters, signs, verifies, rebuilds the page, and
   commits and pushes with the project-only identity and UTC timestamps.
   - **On Windows, run it windowless** (`pythonw`, and `CREATE_NO_WINDOW` for
     any subprocess). Console programs started from a scheduled task can be
     handed to a terminal app that stays open in the background.
5. **Line endings:** put `* -text` in the site repository's `.gitattributes`,
   and set `git config core.autocrlf false` in the clone. Otherwise git may
   rewrite the signed files and every verification fails.
6. **Today's bundle can change; past days can't.** Each hourly run signs new
   past days once and replaces only the current UTC day's bundle. Nothing links
   to that bundle until the next day exists, so the chain stays intact.
7. **Look before the first push.** Build the page locally and check it shows
   only what you mean to publish (see the checklist in PRIVACY.md).

## Not built yet

- A contributor kit (an app or a small installable publisher)
- Publishing over Tor
- Mirrors on IPFS and Nostr announcements
- Calibration against reference stations
- Curation (who vouches for whom)

Help with any of these is welcome. Open an issue first, so the privacy side
can be discussed before code is written.
