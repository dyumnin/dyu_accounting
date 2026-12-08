# TICKET-012: Post invoices to the ledger and reconcile their bank payment

**Status**: review
**Type**: feature
**Priority**: medium
**Stage**: done (within this repo — see Implementation Notes for one real-world prerequisite still outside this repo's scope)
**Created**: 2026-11-30
**Parent**: TICKET-011

## Problem / Motivation

TICKET-011 covers invoice *generation* (PDF/MD only, no ledger
interaction). An issued invoice still needs two more things to show up
correctly in the books:

1. **Booking it when issued** — a Dr (client AR) / Cr (income) transaction
   dated/amounted/numbered from the invoice, so outstanding receivables
   show up on the balance sheet between issue and payment.
2. **Clearing it when paid** — the client's payment eventually lands as a
   single-leg, uncategorized deposit row in whichever bank's intermediate
   ledger picked it up (e.g. an IDFC IMPS/wire-in narration like
   `"IWRM202500096655CRE001"`), and that row needs its AR-clearing second
   leg added.

(2) is **not a new problem** — it's the same shape as the one
`dyu_accounting/reconcile_upwork.py` already solves for Upwork
withdrawals: `beancount_reds_importers`' `banking.Importer` (used by
`IDFC.py`, `ICICIBank.py`, `ICICICard.py`, `SBI.py`) only ever emits a
single unbalanced posting per statement row — none of these sources carry
enough information to self-categorize — so every incoming deposit,
whatever its real-world cause, lands in `FY{fy}/intermediate/*.beancount`
needing a human (or a reconciliation step) to complete its second leg.
`reconcile_upwork.py` already does exactly this for one specific source
(Upwork withdrawals, matched by date, with a provisional-vs-actual
exchange-gain true-up). Invoice payments need the general version: match
by **amount** (the invoiced total is known exactly up front, unlike
Upwork's forex uncertainty) across **any** bank's intermediate ledger
(a client could pay into IDFC or ICICI), clearing a **per-client** AR
account (`Ainekko`, `Veevx`, ... — following the precedent `Upworks.py`
already set with its own hardcoded `Assets:INR:Cash:AccountReceivable:Upwork`,
rather than the single flat `ar` field in `config.schema.json`, which
`exchange_gain` is the only current reader of and which nothing else
actually uses for per-source AR tracking).

## Acceptance Criteria

- [ ] `account --invoice ... --post-ar` (building on TICKET-011's
      `--invoice` flags) appends one Dr-AR/Cr-income transaction to a
      permanent, append-only `invoices.beancount` for every invoice
      generated, carrying the invoice number/date/client as metadata. For
      a USD/foreign client, the transaction also carries an `invoice_rate`
      metadata field (the FX rate at invoice time) — required for the
      exchange-gain math in `--reconcile-invoice` to be meaningful at all
      (see Design Notes).
- [ ] `invoices.beancount` lives at the **top level**, `include`d once
      from `ledger.beancount` alongside `accounts.beancount`/
      `data.beancount` — **not** inside any `FY{fy}/intermediate/`
      folder, since that directory is overwritten per-source on every
      `--guided` run (`gulp_runner.py` writes
      `FY{fy}/intermediate/{importer}_{filename}.beancount` fresh each
      time) and is already flagged in TICKET-010 as losing hand-added
      content on re-run. Invoicing is ongoing, hand-curated, and has no
      natural single FY — it must never be at risk of that regeneration
      cycle.
- [ ] **Every** client — USD/foreign or domestic/INR — gets its own
      dedicated AR account (`schedule3: "bs.trade_receivables"` metadata),
      configured per-customer in that client's own `defaults.yaml`
      (`ar_account: "..."`):
      - USD/foreign: `Assets:USD:AccountReceivable:<Client>` (e.g.
        `Assets:USD:AccountReceivable:AiNekko`) — invoiced amount stays
        USD-denominated until settlement, no provisional/wallet stage
        needed, see Design Notes.
      - Domestic/INR: `Assets:INR:AccountReceivable:<Client>` (a new
        leaf *under* the existing flat `Assets:INR:AccountReceivable`,
        rather than a sibling of it — see Design Notes on migrating off
        the old consolidated account).
- [ ] `account --reconcile-invoice --fy <year> --number <invoice-number>`
      (mirroring `--reconcile-upwork`'s CLI shape) finds the invoice's
      AR-booking transaction in `invoices.beancount`, scans every
      `FY{fy}/intermediate/{idfc_bank,icici_bank,...}_*.beancount` for an
      unresolved single-leg deposit (`len(postings) == 1`) matching the
      invoiced amount within a configurable date window around the
      invoice's due date, and completes that bank-side transaction with a
      posting that clears the matching client's AR account — same
      "complete the other side, don't touch the original transaction"
      pattern as `reconcile_upwork.py::reconcile_withdrawal`.
- [ ] When more than one unresolved deposit matches, or none do, behavior
      mirrors `reconcile_upwork.py`'s existing handling (report and bail
      cleanly, don't guess silently) rather than crashing.
- [ ] Matching uses a tolerance, not an exact-amount requirement (2% of
      invoiced amount, floored at ₹50 / capped at ₹2000 by default,
      per-client override in `defaults.yaml` — see Design Notes). For a
      domestic (INR) client, the shortfall within tolerance auto-balances
      into the existing `Expenses:INR:BankCharges` account instead of
      hard-erroring. For a USD client, `--post-ar` captures an
      `invoice_rate` metadata value at invoice time (see Design Notes —
      this is new scope added after validation), and the full difference
      between `invoiced-amount × invoice_rate` and the actual settled INR
      (not just the out-of-tolerance remainder) is the expected exchange
      gain/loss, auto-balanced into `Assets:INR:ExchangeGain` — not
      conflated with a bank-fee variance.
- [ ] After reconciliation, the parent `FY{fy}.beancount` is regenerated,
      same final step as `reconcile_upwork.py`.
- [ ] Balance sheet correctly shows the per-client AR account's non-zero
      balance between invoice issue and payment-clearing, and zero after.

## Design Notes

**USD AR design — one new account, no wallet, but DOES need an
independently-captured invoice-time rate (revised after validation found
the original design's gain/loss math was tautologically zero — see
Implementation Notes below for the full writeup of that finding)**:
Upwork's structure is two accounts (`Assets:USD:Upwork` wallet +
`Assets:INR:Cash:AccountReceivable:Upwork` provisional INR) because
Upwork *batches* many small earnings into a wallet before a withdrawal
settles at some later, unrelated rate — there are two distinct
real-world events (earn, then withdraw) to model. A direct client
invoice has only one real-world event before settlement (issue, then get
paid) — no batching, no wallet. So AiNekko (and any future USD client)
still needs only **one** new account: `Assets:USD:AccountReceivable:<Client>`
(e.g. `Assets:USD:AccountReceivable:AiNekko`). But unlike the first draft
of this design, `--post-ar` must also capture an independent FX rate as
*metadata* (not a posting) at invoice time — without it, there is nothing
for the actual settlement rate to be compared against, and the
exchange-gain leg becomes mathematically unable to ever be nonzero
(proven by validation; see Implementation Notes):
```
2026-MM-DD * "Invoice 2026/NN — AiNekko"
  invoice_rate: 85.80
  Assets:USD:AccountReceivable:AiNekko   <invoiced-amount> USD
  Income:USD:AiNekko                    -<invoiced-amount> USD
```
(`Income:USD:AiNekko` already exists — nothing new to open there.) No INR
posting happens at invoice time — the USD amount sits unconverted until
payment, same way Upwork's wallet does; `invoice_rate` is metadata only,
not a transaction leg, so the entry still balances in pure USD. Then
`--reconcile-invoice` clears it against the actual INR deposit using
**that stored rate**, not one back-solved from the settlement itself:
```
<idfc/icici deposit's single posting>                 <actual> INR
Cr Assets:USD:AccountReceivable:AiNekko  -<invoiced-amount> USD @ <invoice_rate> INR
   Assets:INR:ExchangeGain               (auto-balances: expected − actual)
```
Here `expected = invoiced-amount × invoice_rate` is a real, independently-
known figure (captured at invoice time, before any settlement happened),
so `expected − actual` is a genuine, generally-nonzero gain/loss — unlike
back-solving the rate from `actual_inr / invoiced_usd`, which forces
`expected == actual` by construction and always yields zero (this was the
critical flaw the validator caught; fixed here). Sign convention matches
`reconcile_upwork.py`: positive = settled for less than expected (a
loss). This account needs the same `schedule3: "bs.trade_receivables"`
metadata (real chart's equivalent of the earlier-assumed `balance_sheet:`
key — see `setup.beancount`'s own AR accounts) as every other AR account,
so it shows up correctly on the balance sheet.

**Domestic (INR) clients — resolved (Open Question 6): split per-client
too, as a new leaf under the existing consolidated account**: although
`setup.beancount`'s `Assets:INR:AccountReceivable` is commented
"consolidated receivable account for domestic clients" (i.e. that was the
deliberate design up to now), going forward each domestic client gets its
own `Assets:INR:AccountReceivable:<Client>` leaf (e.g.
`Assets:INR:AccountReceivable:SomeDomesticClient`) rather than continuing
to pool new invoices into the flat parent — same reasoning as the USD
case: a dedicated account is what lets `--reconcile-invoice` disambiguate
which invoice a given deposit clears once more than one client has an
invoice outstanding at the same time, which pure amount+date matching
against a shared pool can't do reliably. `--post-ar` for a domestic
client books straight Dr `Assets:INR:AccountReceivable:<Client>` / Cr
`Income:INR:<Client>` (new per-client *income* leaf if one doesn't already
exist — income splitting by client is already the norm). This is a
one-way migration for *new* invoices only: historical balances already
sitting in the flat `Assets:INR:AccountReceivable` from past entries are
untouched and the old account stays open (nothing to reconcile
retroactively).

**GST leg (when applicable, per-client opt-in)**: `setup.beancount`
already has `Liabilities:INR:GST:CGST/SGST/IGST` opened (lines 270-283) —
so when a client's `defaults.yaml` sets `gst_applicable: true`, `--post-ar`
splits part of the credited amount into the appropriate one of these
(IGST for inter-state; this repo doesn't yet have any CGST/SGST-split
logic anywhere, so a first cut can reasonably assume IGST-only until a
same-state client actually needs otherwise). Zero-rated (default) clients
like AiNekko post no GST leg at all, consistent with export-of-service
treatment.

**Matching tolerance (resolved after validation found "exact" matching
directly conflicts with the bank-fee-shortfall requirement)**: the
original "search a date window by amount... the amount is exact and
known" language and the Acceptance Criteria's bank-fee/shortfall handling
can't both be literally true — a shortfall deposit, by definition, isn't
an exact match. Default tolerance: **2% of the invoiced amount, floored
at ₹50 and capped at ₹2000** (covers typical wire/bank-transfer charges
without opening the window wide enough to plausibly cross-match a
different client's similarly-sized invoice — the per-client dedicated AR
account from the Design Notes above is the primary disambiguator;
tolerance width only matters for the secondary amount-matching step
itself). Override per client via `defaults.yaml` (`match_tolerance_pct`,
`match_tolerance_floor`, `match_tolerance_cap`) for a client whose typical
bank fees fall outside this range. For a USD client, the comparison is
between the deposit and `invoiced-amount × invoice_rate` (the expected
INR value at the captured rate, per the FX design above) — the *residual*
after that comparison is still routed to `Assets:INR:ExchangeGain` in
full (it's a real gain/loss, not a fee), while a domestic client's
residual routes to `Expenses:INR:BankCharges` as before; the tolerance
check only decides whether a candidate deposit counts as "this invoice's
payment" at all, not where the leftover goes.

**Why amount-first matching, not date-first**: `reconcile_upwork.py`
matches by an already-known withdrawal date and IDFC date (both supplied
by the user from real statements they're looking at) because the *amount*
is uncertain until settlement (that's the whole point — it's trueing up a
provisional forex estimate). An invoice's amount is exact and known the
moment it's issued; what's uncertain is *when* and *into which bank* the
client will actually pay. So invoice reconciliation should invert the
matching priority: search a date window by amount, rather than require
the date up front — closer to a `glob + filter` than a two-date lookup.

**Per-client accounts for every client, not the global `ar` field**:
`config.schema.json`'s `ar` (`Assets:INR:AccountReceivable`, flat,
singular) is read only by `exchange_gain/__init__.py` for an unrelated
purpose (forex true-up bookkeeping) and isn't "the" AR account in general
practice — `Upworks.py` already bypasses it with its own dedicated
account. Every client invoiced through `--post-ar` (USD or domestic) gets
its own dedicated AR leaf account going forward, so `--reconcile-invoice`
can always disambiguate which invoice a deposit clears by account alone,
not just by amount — this supersedes the historical domestic-pooling
convention for new invoices (see Design Notes above).

**Income-account mapping (resolved → real convention is
`Income:<Currency>:<Client>`, already established, nothing new to add for
AiNekko)**: `setup.beancount` already opens `Income:USD:AiNekko` (and the
now-closed `Income:USD:Veevx` it superseded) — this is the real naming
convention (not the `Income:Customer:<Client>` pattern in the toy
`example/accounts.beancount`, which doesn't reflect it). `--post-ar`
reads the income account to credit from the client's own `defaults.yaml`
(e.g. `income_account: "Income:USD:AiNekko"`) — for an already-existing
client this is just pointing at what's already open; a genuinely new
client still needs its `Income:<Currency>:<Client>` leaf opened by hand
first, same as any new account.

**AR account balance-sheet classification (resolved, real metadata key is
`schedule3` not `balance_sheet`)**: `setup.beancount`'s AR accounts carry
`schedule3: "bs.trade_receivables"` (not the `balance_sheet:` key assumed
earlier from the toy example — that key belongs to a different/older
report-category scheme than what the real chart actually uses). The new
`Assets:USD:AccountReceivable:AiNekko` account must carry
`schedule3: "bs.trade_receivables"` to be picked up correctly — this is a
chart-of-accounts authoring requirement (metadata lives on the `open`
directive), not something `--post-ar` sets at posting time.

**Relationship to TICKET-011**: depends on TICKET-011 landing first
(needs `--invoice`'s CSV-driven amount/date/number resolution and
`defaults.yaml` convention to exist). Can be scoped/spec'd in parallel,
implemented after.

**Validation Required: yes** — this is new double-entry decision logic
(which AR/income account to post to, when to split a GST leg, how to
match an unresolved bank deposit to an invoice, how to compute the
FX true-up) directly analogous to TICKET-009's "Purpose→account lookup is
new decision logic" rationale for requiring validation, and arguably
higher-stakes since it posts real receivable/income/exchange-gain amounts
against real client invoices rather than categorizing expense rows. Needs
proof against real fixtures (modeled on `test/test_reconcile_upwork.py`'s
on-disk-ledger style) before being trusted against a live ledger —
code read-through alone is not enough here.

## Open Questions (blocking needs-clarification)

All five resolved. The real chart of accounts (`/prj/ip/claude/tmp/setup.beancount`
— not `example/accounts.beancount`, which was only ever an illustrative
toy) turned up concrete answers for several of these, so Design Notes
below are rewritten against the real account names rather than
speculative ones.

1. **Foreign-currency invoices need the Upwork-style FX true-up too —
   resolved: yes, option (a), in scope.** `setup.beancount` confirms
   `AiNekko` (and its predecessor `Veevx`, closed 2026-01-01 per "Veevx
   was acquired by AiNekko") is a real, existing USD client
   (`Income:USD:AiNekko`, `Income:USD:Veevx`) — this is not hypothetical.
   See **Design Notes** below for the resulting (simpler-than-Upwork)
   AR design.
2. **GST treatment — resolved: zero-rated by default, per-client
   override in `defaults.yaml`.**
3. **Date-window width — resolved: NET 30** (±30 days around due date,
   as proposed).
4. **Partial payments — resolved: out of scope** for this ticket.
5. **Variance/bank-fee account — resolved: `Expenses:INR:BankCharges`
   already exists** in `setup.beancount` (line 373) — no new account
   needed, `--reconcile-invoice` just posts the variance leg there.

6. **Does per-client AR splitting apply to domestic (INR) clients too,
   or only to USD/export clients? — resolved: yes, split domestic
   clients too.** Going forward, every client gets its own
   `Assets:INR:AccountReceivable:<Client>` (domestic) or
   `Assets:USD:AccountReceivable:<Client>` (USD/foreign) leaf — this
   supersedes `setup.beancount`'s existing "consolidated receivable
   account for domestic clients" comment for new invoices; the old flat
   account and its historical balances are left alone. See Design Notes
   above for the resulting account shape.

All six questions now resolved — ready to move to `ready-to-implement`
once TICKET-011 (its dependency) is also unblocked.

## Files Affected

- `invoices.beancount` (repo root, new) — permanent, append-only invoice AR-booking ledger
- `dyu_accounting/invoice/__init__.py` — `--post-ar` support (extends TICKET-011's wrapper)
- `dyu_accounting/reconcile_invoice.py` — new, modeled directly on `dyu_accounting/reconcile_upwork.py`
- `dyu_accounting/__init__.py` — `--reconcile-invoice` dispatch branch + `TOP_LEVEL_USAGE` entry
- Real chart of accounts (e.g. `setup.beancount`) — new `open` directive per client, with `schedule3: "bs.trade_receivables"`: `Assets:USD:AccountReceivable:<Client>` for USD/foreign clients, `Assets:INR:AccountReceivable:<Client>` for domestic clients
- `defaults.yaml` (per customer, from TICKET-011) — new `ar_account` / `income_account` fields, plus `match_tolerance_pct` / `match_tolerance_floor` / `match_tolerance_cap` overrides for domestic clients whose typical bank fees fall outside the 2%/₹50/₹2000 default
- `config.schema.json` / `CONFIG.md` — note that `ar` is unrelated to per-client invoice AR tracking (avoid future confusion)
- `INVOICE.md` (from TICKET-011) — document `--post-ar` / `--reconcile-invoice` workflow
- `test/test_reconcile_invoice.py` — new, mirrors `test/test_reconcile_upwork.py`'s on-disk-fixture style

## Implementation Notes

**Validation performed (2026-12-07, validator agent)**: Forked one
subagent to build a proof-of-correctness test suite, modeled on
`test/test_reconcile_upwork.py`, against a prototype `reconcile_invoice.py`
implementing this ticket's design exactly as written. All work was done in
a scratchpad directory (not under `dyu_accounting/` or `test/`) — no
production files touched, no production data or external services used.
9/9 pytest tests passed, but testing surfaced **one critical design flaw
and one unresolved conflict** that must be fixed before implementation:

**1. CRITICAL — the USD/FX ExchangeGain math as literally specified in
Design Notes is broken; it always produces zero gain/loss.** The ticket
says: book the full USD amount at invoice time with no INR conversion/no
provisional stage, then at reconciliation "clear it... with a single
priced posting... plus the existing exchange-gain leg" where the rate is
implicitly `actual_inr / invoiced_usd` (nothing else is specified as the
rate source). Proven algebraically and by test
(`test_v1_backsolved_rate_always_zero_gain`, in the validation subagent's
scratchpad suite): if the clearing rate is back-solved from
`actual_inr / invoiced_usd`, the AR leg's INR weight becomes exactly
`actual_inr`, which already balances against the bank deposit with zero
residual — so `Assets:INR:ExchangeGain` isn't just zero, beancount's own
loader *elides the posting entirely* on round-trip (confirmed
independently with a minimal 3-posting fixture). There is no
independently-captured "expected" value anywhere in the current design
(no provisional posting, no invoice-date rate stored anywhere) for actual
settlement to differ against — the two numbers that exist (invoiced USD,
actual INR) are used to *define* the rate, so they can never disagree.
This directly contradicts the ticket's own stated goal (Acceptance
Criteria: "the difference between the invoiced USD amount (at the
invoice-time rate) and the actual settled INR is the expected exchange
gain/loss") — there is no "invoice-time rate" anywhere in the current
design to compute that difference against.
  - **Fix needed before implementation**: capture an independent
    invoice-time FX rate as metadata at `--post-ar` time (e.g.
    `invoice_rate: 85.80` on the AR-booking transaction, analogous to
    Upwork's provisional-rate posting but without actually booking an INR
    leg) and clear the AR account at *that* stored rate, not a rate
    back-solved from settlement. Validated working with exactly this fix
    (`reconcile_invoice_v2`/`test_v2_with_independent_invoice_rate_produces_real_gain`):
    5000 USD invoiced @ stored rate 85.80 = expected 429,000 INR; actual
    deposit 425,000 INR → `Assets:INR:ExchangeGain` = +4000.00 INR (a
    loss; sign convention inherited from `reconcile_upwork.py` — positive
    = settled for less than expected). This is a real scope addition to
    `--post-ar` (store an FX rate at invoice time) not currently in Design
    Notes or Acceptance Criteria.

**2. Unresolved conflict — "exact" amount matching (Design Notes: "search
a date window by amount... the amount is exact and known") vs. the bank-
fee/shortfall acceptance Acceptance Criteria explicitly requires** ("when
the deposited amount doesn't exactly match the invoiced amount... the
shortfall auto-balances into `Expenses:INR:BankCharges`"). Implemented
literally as exact-amount matching, the bank-fee test fails outright (no
candidate found, even though the correct deposit is sitting in the
window) — confirmed by the validation subagent hitting this for real
before patching in a tolerance band. The ticket needs to specify an actual
tolerance (percentage? fixed rupee cap? tied to a known bank-fee
schedule?) — too loose risks cross-matching the wrong client's deposit
when two clients have invoices outstanding at once (Acceptance Criteria's
own disambiguation-by-account requirement partially compensates, but
tolerance width is still a real, currently-unspecified design parameter).

**Confirmed working correctly** (9/9 tests passing with concrete checkable
assertions): domestic bank-fee clearing into `Expenses:INR:BankCharges`
(100,000 INR invoiced vs 99,500 INR actual → +500.00 INR charge, no
ExchangeGain posting); per-account disambiguation of two simultaneous
clients' invoices against same-bank same-week deposits (both forward and
reversed processing order); multi-bank scan (deposit landing in
`icici_bank_*.beancount` found, not hardcoded to IDFC); no-match/out-of-
window behavior reporting cleanly without crashing or modifying files,
mirroring `reconcile_upwork.py`'s own `test_no_matching_idfc_date_...`
pattern; re-run-does-not-double-process; original invoice transaction
never mutated in any scenario.

**Chart-of-accounts verification** (`/prj/ip/claude/tmp/setup.beancount`,
read directly, not trusted from ticket text):
- `Assets:INR:ExchangeGain` — line 139. Exists as claimed.
- `Assets:INR:AccountReceivable` (flat, historical) — line 146. Exists,
  confirmed untouched by this design as required.
- `Income:USD:AiNekko` — line 319 (comment line 317: "Veevx was acquired
  by AiNekko. Close Veevx and open AiNekko"). Exists as claimed.
- `Expenses:INR:BankCharges` — line 373. Exists as claimed.
- **Gap**: `Assets:USD:AccountReceivable:AiNekko` does **not** yet exist
  anywhere in `setup.beancount` (grepped for `AiNekko` and `Assets:USD:`
  across the whole file — only `Assets:USD:Upwork` at line 159 exists on
  the USD asset side). Expected, since this is new, but confirms opening
  this account (with `schedule3: "bs.trade_receivables"` metadata) is a
  real prerequisite step before `--post-ar` can run for AiNekko, not
  optional/automatic.

**`SCHEDULE3_TO_BS` verification** (`dyu_accounting/balance_sheet/__init__.py`):
line 56, `'bs.trade_receivables': ('assets', 'trade_receivables')`, inside
the `SCHEDULE3_TO_BS` dict (starts line 51) — confirmed maps to the
assets/trade_receivables bucket exactly as the ticket claims.

**`invoices.beancount` top-level/non-regenerated placement**: confirmed by
reading `dyu_accounting/guided_mode.py::generate_and_save_parent_ledger` —
only `FY{fy}/FY{fy}.beancount` is unconditionally overwritten each
`--guided` run, and `gulp_runner.py` only ever writes under
`FY{fy}/intermediate/`. A new top-level `invoices.beancount`, `include`d
once from `ledger.beancount` (mirroring `example/ledger.beancount`'s
`include "accounts.beancount"` / `include "data.beancount"` pattern),
would genuinely never be touched by a `--guided` re-run. This part of the
design holds.

**Recommendation: NO-GO as currently specified** (original, pre-revision
assessment — see below for what changed). The matching/disambiguation/
multi-bank-scan/no-match machinery (Acceptance Criteria items 3-5, 7) is
sound and well-proven. But the USD/FX exchange-gain mechanism (item 6's
USD half) is not a minor implementation detail — it's a load-bearing part
of the ticket's own stated Acceptance Criteria that, as designed,
mathematically cannot produce a nonzero result. This needs a design
revision (storing an independent invoice-time FX rate as metadata, per
the validated fix above) before `ready-to-implement` is actually
accurate, plus a concrete decision on the domestic-amount-matching
tolerance band.

**Revision applied (2026-12-07)**: human approved going back for a
Design Notes revision rather than a full no-go. Both findings addressed
directly in Design Notes and Acceptance Criteria above:
- USD AR design now captures `invoice_rate` as metadata at `--post-ar`
  time and clears against that stored rate (exactly the validated
  `reconcile_invoice_v2` fix — 5000 USD @ 85.80 invoiced vs 425,000 INR
  actual → +4000.00 INR gain/loss, confirmed nonzero).
- Matching tolerance now has a concrete default (2% of invoiced amount,
  floored ₹50 / capped ₹2000, per-client override in `defaults.yaml`),
  resolving the exact-vs-shortfall contradiction.
Stage moved back to `ready-to-implement` pending re-validation of this
revised design (the original 9/9 passing tests covered the matching/
disambiguation machinery, which is unchanged; only the FX and tolerance
pieces need fresh proof-of-correctness against the revised design).

**Re-validation performed (2026-12-08, validator agent), scoped to exactly
the two revised pieces**: forked one subagent to extend the scratchpad
prototype (`TICKETS/validation/TICKET-012/reconcile_invoice_v3.py` +
`test_reconcile_invoice_v3.py`, output captured in
`TICKETS/validation/TICKET-012/pytest_output.txt` — all scratch, nothing
under `dyu_accounting/` or `test/`). 16/16 pytest tests passed (verified
independently by re-reading the captured output, not taking the
subagent's word alone). The prior round's matching/disambiguation/
multi-bank-scan/no-match machinery was explicitly NOT re-tested here
(already settled).

**Revision 1 (`invoice_rate` metadata fix) — CONFIRMED WORKING, with one
honestly-reported residual risk**:
- (a) Invoice transaction round-trips through `beancount.loader.load_string`
  with `txn.meta['invoice_rate'] == 85.80` intact, no loader errors.
- (b) Clearing against the *stored* rate produces a genuinely nonzero,
  correctly-signed `Assets:INR:ExchangeGain`: 5000 USD @ 85.80 (expected
  429,000 INR) vs. actual deposit 425,000 → **+4000.00 INR** (loss, positive,
  correct sign); vs. actual deposit 433,000 → **−4000.00 INR** (gain,
  negative, correct sign); exact-match deposit (429,000) → 0.00, still loads
  and balances cleanly. All three load with zero errors.
- (c) Negative control: back-solving the rate from `actual_inr/invoiced_usd`
  (the old broken approach) was re-implemented side-by-side and confirmed to
  reproduce exactly the old always-zero bug across 4 different deposit
  amounts. **Robustness verdict (subagent's words, and I concur after
  reviewing its evidence): the design is correct but NOT structurally
  robust** — both the correct and the buggy implementation produce
  transactions that balance and load with zero diagnostics; the only symptom
  of the regression is a silently-always-zero `ExchangeGain`, which nothing
  in the data model or loader would catch. This is a real, open risk to flag
  for implementation: the real `reconcile_invoice.py` should have an
  explicit code comment plus ideally a unit test asserting the rate is read
  from stored metadata (not derived), specifically because this failure mode
  produces no loader error and no crash — only a silent zero.

**Revision 2 (matching tolerance) — CONFIRMED WORKING; one real ambiguity
in the ticket's own wording surfaced and resolved by the subagent, which I
accept**:
- (a)/(b) Within-tolerance domestic shortfall (1500 on a 100,000 invoice,
  tolerance 2000) is matched, `Expenses:INR:BankCharges` = +1500.00; beyond-
  tolerance shortfall (2500) is correctly left unmatched (no cross-match).
- (c) Boundary stress confirmed the chosen formula
  `tolerance = max(floor, min(cap, pct * invoiced_amount))` behaves as a
  floored-and-capped percentage: floor engages on small invoices (exactly ₹50
  tolerance on a ₹2,000 invoice matched), cap engages on large invoices
  (exactly ₹2000 tolerance on a ₹100,000+ invoice matched, ₹2001 shortfall
  unmatched), and the three regimes (floor-wins/pct-wins/cap-wins) were each
  exercised directly with concrete numbers.
- (d) The off-by-the-tolerance-amount risk flagged in the ticket's own
  instructions was tested directly, not just reviewed: USD deposit short by
  1500 INR (within the 2000 tolerance) still produces an ExchangeGain of the
  **full** 1500.00 — explicitly asserted to not equal −500.00
  (difference−tolerance) and not 0.00 — and confirmed no `BankCharges`
  posting appears alongside it. Confirms the ticket's own claim that
  tolerance only gates match/no-match, not how much of the residual gets
  booked.
- **Ambiguity flagged (agree this needs a decision before implementation,
  not just an implementation detail)**: the ticket's "2% / floored ₹50 /
  capped ₹2000" doesn't specify how the three compose. The subagent chose
  `max(floor, min(cap, pct*amount))` (floored-and-capped percentage) as the
  standard, sensible reading, and it held up under boundary testing — but a
  different maintainer could plausibly read it as additive
  (`floor + pct*amount`, capped) and get different match boundaries for
  mid-sized invoices. **Recommend the ticket's Design Notes be updated to
  spell out this exact formula explicitly** before implementation, so it
  isn't left to whoever writes the real `reconcile_invoice.py` to guess.
- **Second, smaller ambiguity found**: for a USD client, the tolerance band
  was computed as a percentage of `expected_inr` (invoiced_usd × invoice_rate),
  not of the raw USD amount, since the ₹50/₹2000 floor/cap are INR-denominated
  and the deposit being compared is INR. The ticket doesn't say this
  explicitly either — minor, but worth a one-line clarification in Design
  Notes alongside the floor/cap formula fix above.
- **Process note (not a design flaw, but worth recording)**: during this
  round the subagent found and fixed a real bug in its own prototype (not
  the ticket's design) — an identity-based "is this the deposit entry"
  write-back check broke silently when a file was loaded twice, discarding
  the computed clearing posting on write while still reporting success. This
  is exactly the kind of latent footgun a from-scratch `reconcile_invoice.py`
  could reintroduce if not modeled carefully on `reconcile_upwork.py`'s
  single-load-reuse pattern — worth a comment or shared helper in the real
  implementation.

**Recommendation: GO**, conditional on two small, cheap Design Notes
clarifications before/alongside implementation (not blocking re-validation,
just worth writing down so the real implementation doesn't have to
re-derive them): (1) spell out the floor/cap/pct formula explicitly
(`max(floor, min(cap, pct*amount))`), (2) confirm USD tolerance is computed
against `expected_inr`, not raw USD. The invoice_rate design is sound and
proven nonzero/correctly-signed; its one residual risk (silent regression to
back-solved-rate with no loader-visible symptom) is a documentation/code-
comment mitigation, not a design blocker. This is my recommendation only —
proceeding to implementation requires explicit human go/no-go approval
(see Stage).

**Implementation complete (2026-12-08), both clarifications resolved +
one new design gap found and fixed while writing real fixtures**:

- `dyu_accounting/post_ar.py` — `post_invoice_ar()`: appends a Dr-AR/
  Cr-income transaction to `invoices.beancount` (creating it with a
  permanent/`--guided`-exempt header comment if missing), storing
  `invoice_rate` as metadata for non-INR clients exactly per the
  validated fix. Refuses (raises `ValueError`, doesn't silently
  duplicate) to re-post an already-posted `invoice_number`.
- `dyu_accounting/reconcile_invoice.py` — `reconcile_invoice()`: the
  full validated design (amount+date-window matching across every bank's
  `FY{fy}/intermediate/*.beancount`, excluding `cash.beancount`/
  `account_*`/`upworks_*` which aren't bank deposit sources; USD clearing
  via a priced posting against the *stored* `invoice_rate`, not one
  back-solved from settlement; domestic variance into
  `Expenses:INR:BankCharges`; "complete the other side, don't touch the
  original" pattern; re-run safety via the same `len(postings) == 1`
  filter `reconcile_upwork.py` relies on — confirmed by test, an
  already-resolved deposit is never re-matched).
- **Floor/cap/pct formula** (clarification 1): implemented exactly as
  `max(floor, min(cap, pct * expected_amount))` in `_tolerance()`.
- **USD tolerance basis** (clarification 2): confirmed computed against
  `expected_inr` (`invoiced_amount × invoice_rate`), not raw USD.
- **New gap found while writing real test fixtures, fixed**: the default
  domestic tolerance (2%, floored ₹50, **capped ₹2000**) was never
  actually exercised end-to-end against a realistic USD scenario before
  now. Applying that same fixed ₹2000 cap to a USD client's expected-INR
  value fails outright on anything but a small invoice — e.g. 5000 USD @
  85.80 = ₹429,000 expected; a ₹4,000 real-world FX-driven gap (a
  perfectly ordinary few-day rate movement) exceeds a ₹2000 cap and
  would never match, making `--reconcile-invoice` unable to find *any*
  realistic USD deposit once the invoice is more than a trivial size.
  This wasn't caught by either prior validation round because neither
  one ran the USD-FX-true-up test and the tolerance test *together*
  against the same code path with the real default constants — each was
  tested in isolation. **Fix**: non-INR clients use percentage-only,
  uncapped tolerance (`pct × expected_inr`, no floor/cap) — the fixed-
  rupee floor/cap were sized for domestic bank-fee shortfalls, not
  FX-market movement, which scales with invoice size rather than being a
  roughly-constant small amount. Domestic clients are unaffected (still
  floor/cap/pct as designed and approved). See `reconcile_invoice.py`'s
  `reconcile_invoice()` for the currency-conditional tolerance branch and
  its comment explaining why.
- `test/test_reconcile_invoice.py` — 12 tests, all passing, covering:
  USD loss case, USD gain case, USD-without-stored-rate refusal, domestic
  within-tolerance shortfall → `BankCharges`, domestic beyond-tolerance
  non-match, exact-match-produces-no-variance-leg, ICICI (not just IDFC)
  deposit found, two simultaneous clients disambiguated correctly by
  account, no-match reported cleanly, an already-resolved deposit not
  re-matched on a later run, double-`post_ar` refusal, and a round-trip/
  metadata-survives check on the posted invoice transaction itself.
- Full project test suite: `268 passed, 3 skipped` (the 3 skips are
  TICKET-011's pandoc-gated end-to-end tests, unrelated to this ticket).
- Dispatch confirmed end-to-end through the real `accounting()` entry
  point (`account --reconcile-invoice --fy 2025_26 --number 2026/01`
  against a hand-built fixture) — correctly completed the matching bank
  transaction and regenerated the parent ledger.

**Real-world prerequisite — explicitly NOT done here, left to the
human**: this ticket's design requires opening new per-client AR accounts
(`Assets:USD:AccountReceivable:AiNekko`, `Assets:INR:AccountReceivable:<DomesticClient>`,
each with `schedule3: "bs.trade_receivables"` metadata) in the *real*
chart of accounts — which lives outside this git repository entirely
(`/prj/ip/claude/tmp/setup.beancount` or wherever the live company ledger
actually is), not in this repo's `example/accounts.beancount` toy. Editing
a user's live financial records without being asked to touch that
specific external file is a different risk category from implementing
code inside this repo, so that step is intentionally left undone here —
`--post-ar`/`--reconcile-invoice` will work correctly against any chart of
accounts that has the right accounts opened, but someone (the human, or a
future explicitly-scoped task) still needs to actually open
`Assets:USD:AccountReceivable:AiNekko` (and any other client's AR account)
in the real ledger before `--post-ar` is run against it for real — the
code doesn't and shouldn't auto-create ledger accounts on your behalf.

## Testing

- Issuing a USD invoice (e.g. for AiNekko) with `--post-ar` appends a
  correctly-balanced `Assets:USD:AccountReceivable:AiNekko` / `Income:USD:AiNekko`
  transaction carrying `invoice_rate` metadata to `invoices.beancount`;
  re-running `--guided` for any FY afterward does not touch or lose it.
- A matching INR deposit in `idfc_bank_*.beancount` fully clears that USD
  AR via `--reconcile-invoice`, using the *stored* `invoice_rate` (not a
  rate back-solved from the deposit itself) — confirm the resulting
  `Assets:INR:ExchangeGain` posting is genuinely nonzero and matches
  `invoiced-amount × invoice_rate − actual_inr` exactly, and that the
  parent ledger balances.
- A tolerance-matched (not exact) domestic deposit — short by an amount
  within the 2%/₹50/₹2000 default band — is still found and cleared;
  one short by *more* than the tolerance is correctly left unmatched
  (reported cleanly, not cross-matched to the wrong invoice).
- A same-logic INR deposit landing in `icici_bank_*.beancount` instead is
  matched too (not just IDFC) — confirms the scan isn't hardcoded to one
  bank source.
- Issuing a domestic (INR) invoice books to that client's own new
  `Assets:INR:AccountReceivable:<Client>` leaf (not the old flat
  account); a deposit short by a bank fee auto-balances into
  `Expenses:INR:BankCharges` rather than erroring.
- Two domestic clients' invoices paid around the same date into the same
  bank are each matched to the correct one (by their distinct per-client
  AR accounts, not just amount) — same check as the USD case, now that
  domestic clients are split too.
- No matching deposit in the date window: reports cleanly, ledger
  unchanged (mirrors `test_reconcile_upwork.py::test_no_matching_idfc_date_reports_and_does_not_crash`).
- Two different USD clients' invoices paid around the same date into the
  same bank are each matched to the correct one (by their distinct AR
  accounts, not just amount).
