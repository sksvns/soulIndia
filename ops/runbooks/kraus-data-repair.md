# Outstanding: Kraus production data repair

**Status: not done. The code fixes are merged; production data is still
wrong and the client can see it.**

Two separate defects corrupted Kraus data in production. Both are fixed
in code, but neither fix repairs data already loaded — that needs the
steps at the bottom, which have **not** been run.

Measured on production 2026-10-18. Re-measure before acting; a later
upload will have moved these numbers.

## Defect 1 — stores fractured into one per invoice

Some Kraus exports swap two columns: the `KRA-x` tier code arrives under
`STORE NAME` and an unrelated per-invoice reference under `STORE CODE`.
Taking `STORE CODE` at face value turns one real shop into hundreds of
fake ones, which is what the Stores page shows.

`apps.ingestion.derivations.apply_store_identity_overrides` prevents
this at ingest, but it reads its lookup table from the brand's upload
config **in the database**. That config had never been re-seeded after
the table was added, so the function returned early on every row and the
fix has been inert in production since it shipped.

`KRA-4 / PAHNAWA` — a real 4th retailer, first seen in the September
2026 export — was also missing from the table.

| | |
|---|---|
| Correct store rows | 4 (KRA-1 PANKH, KRA-2 DAFTARI TEXTILES PVT LTD, KRA-3 THE BOMBAY FASHION, KRA-4 PAHNAWA) |
| Fake store rows | 1086 |
| Sales rows behind them | 1882 |

## Defect 2 — dates read month-first

Kraus's `CORRECTED DATE` mixes real datetimes with `DD-MM-YYYY` strings
(47 of 225 rows in the September file). pandas guessed month-first, so
`01-09-2026` loaded as 9 January rather than 1 September.

It misreads only the first twelve days of a month and handles the 13th
onward correctly, so the damage hides inside data that still looks
healthy.

Re-parsing the two source files still in S3, with the fix:

| Month | Loaded in production | Correct |
|---|---|---|
| Jan | 69 | 65 |
| Feb | 94 | 92 |
| Mar | 59 | 58 |
| Apr | 112 | 112 |
| May | 119 | 116 |
| Jun | 276 | 275 |
| Jul | 446 | 446 |
| Aug | 496 | 494 |
| Sep | 204 | **225** |
| Oct | 1 | **0** |
| Nov | 2 | **0** |
| Dec | 5 | **0** |

28 rows sit in the wrong month: 21 from batch 60, 7 from batch 58. The
Oct–Dec rows are the obvious tell — a file ending in August cannot
contain December sales.

**Kraus only.** Killer and Junior Killer take `sale_date` from `NEW
DATE`, an Excel serial integer; Pepe and Pepe Kids supply datetimes.
Checked, not assumed. (Killer's `INVOICE DATE` does hold month-first
strings, but it is never date-cast — see the comment in
`apps.ingestion.coercion.to_excel_date`.)

## Why re-uploading is not enough on its own

`fact_sales` replace is scoped by `(store_id, year, month)`. The bad
rows belong to **fake** stores, so a re-upload resolving to the real
ones writes a different slice and leaves the old rows untouched.
Nothing would clear the Oct–Dec orphans either, since no source file
covers those months.

## Do not upload Kraus again before step 3

This is the part that bites. Deploying the fixes without repairing the
data makes the **next** Kraus upload double-count: the corrected rows
land under the real stores while the old rows stay under the fake ones,
and both are counted.

Verified, not assumed —
`tests/test_kraus_reupload_duplication.py` reproduces it end to end: one
sale, uploaded once before the fix and once after, ends up as two
`fact_sales` rows, one under each store.

So the order matters. Either run the repair before the next Kraus file
arrives, or hold Kraus uploads until it is done. A brand-new month that
has never been uploaded is unaffected and loads cleanly.

**This cannot recur after the repair.** The fracturing is what made the
two store ids differ in the first place, and
`store_identity_code_pattern` now stops a tier code the override table
has never seen from fracturing at all: it resolves to one store keyed by
its own code, named by that code until the real name is configured.
Adding the real name later updates that same store rather than moving
its rows, so a re-upload replaces its own slice normally. The next new
retailer therefore costs a cosmetic wrong name on one store, not a data
repair.

## The repair, in order

Nothing below has been run. Steps 1–2 are prerequisites — without step 2
the override stays inert and step 3 would report "nothing to repair"
over a database full of fractured stores (it now refuses to run instead).

1. Deploy the merged fixes, and back up first:
   `python manage.py backup_database`
2. **Re-seed the configs** — this is the step that was missed:
   `python manage.py seed_upload_configs`
3. Merge the fake stores:
   `python manage.py fix_kraus_store_identity` (dry run), then `--yes`
4. Delete all Kraus sales and re-ingest both source files from S3, which
   is what actually corrects the dates. Both are still in the bucket:
   - `uploads/kraus/womenswear/20261014T113800839679_..._KRAUS - SALE REPORT  JAN 26 TO AUG 26.xlsx`
   - `uploads/kraus/womenswear/20261013T111844150125_..._KRAUS - SALE REPORT  JAN 26 TO SEPT 26.xlsx`

   Re-parsed with the fixes they give 225 September rows across the 4
   real stores with zero errors, and the AUG file's 1883 rows land
   entirely within January–September.
5. `refresh_all()` and bust the brand's analytics cache — step 3 does
   both; re-ingestion does too.

Kraus is ~1,889 rows, so a full delete and re-ingest is quick and far
easier to verify than a partial repair.

## Worth raising with the client separately

The export keeps changing shape, and each change has cost a round of
repair:

- Sheet name moves (`SALE REPORT`, then `SEPT`). The configured name is
  `SALE REPORT`; a miss falls back to the first sheet and logs a
  warning. It happens to land correctly today.
- `STORE NAME` and `STORE CODE` swap between files.
- `CORRECTED DATE` mixes datetimes and `DD-MM-YYYY` text in one column.
- The file named "JAN 26 TO AUG 26" contains September sales.

A stable export would remove a recurring class of bug here.
