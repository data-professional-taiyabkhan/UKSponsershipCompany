# Sponsor register snapshots

The Home Office republishes the [Register of licensed sponsors: workers](https://www.gov.uk/government/publications/register-of-licensed-sponsors-workers)
on most working days. **There is no official archive of it** — not on data.gov.uk,
not anywhere else. The asset URL contains an opaque hash that changes on every
publish, and the filename convention has already changed once.

So the only way to have a history is to keep one. That is what this does.

## Running it

```bash
pip install pandas
python snapshot/fetch_register.py     # daily; safe to run repeatedly
python snapshot/report.py --days 7    # what changed this week
python snapshot/reconcile.py --days 30   # removals vs moves/renames, A->B downgrades
python -m pytest tests -q                # needs: pip install pytest
```

`fetch_register.py` resolves the current CSV through the gov.uk Content API
(never a hardcoded asset URL), hashes it, and exits early if the file is
byte-identical to the last run.

## Storage design

A full snapshot is ~4.3 MB gzipped (organisation names are near-unique, so they
compress poorly). Committing one every day would add ~1.5 GB to the repo in a
year. Instead:

```
snapshots/
  baselines/YYYY-MM-DD.csv.gz   full state, written on the 1st of each month
  diffs/YYYY-MM-DD.json         that day's added / removed / rating changes
  manifest.jsonl                one line per fetch: source URL, sha256, outcome
```

Any past day is reconstructed by `lib.replay_state()` — newest baseline, then
replay the diffs. ~50 MB a year against ~1.5 GB, fully reproducible, and every
row traceable to the exact file it came from via the manifest.

Measured on the first real diff: 4 Sep -> 8 Sep 2026 was 146 licences added,
92 removed, 3 rating changes — a 56 KB JSON file against a 4.3 MB snapshot.

## Keys and normalisation

The published file is dirty: leading and trailing whitespace in names and
towns, inconsistent casing, an often-empty County. An organisation appears
**once per route it holds**, so the identity key is
`normalised(name) | normalised(town) | route` — not the name alone.

## Reading the diffs honestly

**A sponsor disappearing from the register is not a revocation.** It can be a
voluntary surrender, an expiry, a merger, or a rename. The Home Office does not
publish a revocations list for the worker routes; only aggregate counts of
"action taken against sponsors" in the quarterly
[sponsorship transparency data](https://www.gov.uk/government/statistical-data-sets/migration-transparency-data).
Label these rows **"removed from register"** and nothing stronger. Asserting a
revocation from a diff would be defamatory if wrong.

Newly added licences carry no such ambiguity and are the useful signal.

### Moves and renames are not removals

Because the key includes the town, a sponsor whose registered town changes, or
whose name the Home Office re-types ("Devenish Nutrition" -> "Devenish
Nutrition Limited"), shows up as one row removed and one row added on the same
day. `reconcile.py` pairs those up within each diff:

| label    | rule                                                        | confidence |
|----------|-------------------------------------------------------------|------------|
| reworded | same route and town, same name after stripping case, punctuation, legal suffixes and "trading as" | high |
| moved    | same route and name, different town                         | high (medium for names under 8 characters) |
| renamed  | same route and town, name similarity >= 0.88 (typo fixes)   | medium |

On the 55 diffs from 4 Sep to 12 Dec 2026: 5,373 rows were "removed", and
1,209 of them (23%) paired with an addition the same day (1,150 moved,
43 reworded, 16 renamed). 4,164 remain as removed from register.

Limits: pairing only happens inside one diff, and nothing is checked against
Companies House, so two different companies with the same common name could
in rare cases be paired. It also reports A -> B rating downgrades and whether
each was later reversed.

### Monthly baselines (fixed Dec 2026)

A baseline used to be written only when the run happened on the 1st and the
file had changed. In 2026 that skipped November (file unchanged on 1 Nov) and
December (no run on 1 Dec), and the 1 Oct baseline run wrote no diff, so that
day's changes never reached the reports. Now the first run in any month that
has no baseline writes one, and every run that has a previous state also
writes that day's diff.

## Licence

Register data is © Crown copyright, published under the
[Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/).
