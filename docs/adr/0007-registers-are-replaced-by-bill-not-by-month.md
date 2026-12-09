# ADR-0007: ERP registers are replaced by bill, not by month

**Status:** Accepted, 2026-12-02

## Context

Phase 2 ingests the client's ERP billing registers alongside the existing
sell-through files: a purchase register (what the brand dispatched to Soul
India) and a sales register (what Soul India dispatched to retailers).
Re-uploading has to be idempotent, so every load needs a *correction unit* --
the scope that a new upload deletes and replaces.

ADR-0002 chose `(store, month)` for `fact_sales`, because sell-through
corrections arrive as whole store-month re-exports. The obvious move is to
reuse it as `(party, month)`. The real files rule that out.

Measured on Killer's `15-OCT TO 30-OCT PURCHASE.xlsx`:

- The register is filtered by **goods-receipt date** -- its voucher numbers
  run `PU-2026-10-15-1`, `PU-2026-10-16-1`, and so on.
- The date on each line is the supplier's **bill date**, which runs from
  30 Sep to 18 Oct. **806 of the 1,100 lines carry a September bill date.**
- Every bill has exactly one party and one date: 13 bills in the purchase
  register, 420 in the sales register, no exceptions.

A file's date range and its lines' dates therefore never line up. Under a
`(party, bill-date month)` rule, a later register covering September receipts
would replace the September slice and **delete goods that arrived in
October**. Half-month files make it worse: a 1-14 Oct file would wipe out the
15-30 Oct lines already loaded.

## Decision

1. The correction unit for a register is the **bill**: `(brand, party,
   bill_no)`. Loading a batch deletes every row already loaded for each bill
   the batch contains, then inserts the batch's lines, in one transaction.
2. Bills absent from an upload are never touched, whatever date range the
   file covers.
3. Replacing a bill that is already loaded is an alteration of existing data
   under ADR-0003: gated by `ingestion.alter_existing_data` and audited
   whether allowed or blocked. A fresh bill is never gated.
4. There is still no natural key on individual lines (ADR-0002's reasoning
   holds -- real files contain legitimate duplicate lines). The bill is
   replaced whole.
5. Report furniture -- the bill subtotals, branch totals and grand totals the
   export interleaves with real lines -- is skipped before validation, and
   counted. A row is furniture only when every configured identity field
   (EAN and party) is blank, so a genuine line missing just its EAN still
   reaches the error report.

## Consequences

- Any upload order is safe: partial, overlapping and out-of-order files all
  converge on the same data.
- **A bill deleted in the ERP is not deleted here.** If a re-export simply
  omits a cancelled bill, its old lines stay. This is the price of never
  deleting anything a file does not mention, and the right trade for data
  that arrives in arbitrary date windows. A cancelled bill has to be removed
  deliberately.
- Monthly purchase totals are by **bill date**, because the client's
  requirements ask for a Bill Date filter. They will not match the ERP
  register's own receipt-date totals for the same period -- a register
  labelled "15-30 Oct" contains mostly September bills. That is expected,
  and worth saying when the numbers are first compared.
- Deleting by bill has no date predicate, so it cannot use partition
  pruning. At register volumes -- tens of thousands of lines a year -- the
  `(party_id, bill_no, product_id)` index makes this immaterial. Revisit if
  register volume approaches the sales table's.
- Report furniture is genuinely dangerous if missed: the purchase register
  sums to 44,010 units with its grand total and 22,005 without; the sales
  register 99,432 against a true 24,858.

## Alternatives considered

- **`(party, bill-date month)`, mirroring ADR-0002** -- rejected; deletes
  data from adjacent files, as measured above.
- **Replace by the file's date range** (delete everything for the brand
  between the earliest and latest bill date, then insert) -- rejected; the
  file's filter is on receipt date, not bill date, so the range derived from
  the lines is not the range the file is complete for.
- **Replace by upload batch** -- rejected; the same bill re-exported in a
  different file would be loaded twice.

## Amendment, 2026-12-09: a bill is identified across the brands a file carries

The correction unit was `(brand, party, bill_no)`. That breaks when the
rule that assigns a line's brand changes between uploads. Pepe's sales
moved from a gender rule to the client's invoice-series rule (SIPS / SIPSR
men's, SIPKS / SIPKSR boys'). Re-uploading then re-filed 2,332 SIPS lines
from Pepe Kids to Pepe. The old Pepe Kids copies were never deleted, so
they were counted twice. `DimParty` rows are per brand, so the same
retailer's bill under two brands also has two party ids.

A bill is now **(party name, bill_no), under any brand the upload's config
can carry**: the upload's brand plus every brand its `brand_from` rules
name (Killer files carry Junior Killer, Pepe's carry Pepe Kids). Loading a
batch deletes every row of each of its bills across those brands, then
inserts. The ADR-0003 conflict check matches the same way. Everything else
in this decision stands.
