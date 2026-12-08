# Invoice Generation (`account --invoice`)

Generates a client invoice (editable `.md`, then a compiled `.pdf`) from
typed CSVs, via a `pandoc`/Lua/XeLaTeX engine shipped inside this
package (`dyu_accounting/invoice/`). This is independent of the
ledger/reporting side of `dyu_accounting` — it needs no `config.json`,
ledger file, or financial year.

**Requires** `pandoc` and `xelatex` on `PATH` (e.g. `apt install pandoc
texlive-xetex` or your platform's equivalent). `account --invoice` fails
with a clear message naming whichever tool is missing, rather than a raw
traceback.

## Quick start

```
account --invoice --time Nov2026.csv
account --invoice --time Nov2026.csv --materials Nov2026_materials.csv
account --invoice --time Nov2026.csv --deductions Nov2026_deductions.csv
account --invoice --time Nov2026.csv --number 2026/47 --date 2026-11-30
```

Run from the customer's own working directory — the one holding that
client's `defaults.yaml` (provider/client identity, billing rate/currency,
notes — see below) and where the generated `.md`/`.pdf` land.

## CSV formats

| Flag | Columns | Notes |
|---|---|---|
| `--time` | `task,hours` | From ExpenseTracker's "Export Invoice CSV", or any CSV with those two columns |
| `--materials` | `item,qty,unit_price,amount` | Optional |
| `--deductions` | `item,amount` | Optional; negative amounts are credits |

## CLI reference

| Flag | Required | Description |
|---|---|---|
| `--time CSV` | Yes (unless `--pdf-only`) | Timesheet CSV |
| `--materials CSV` | No | Materials CSV |
| `--deductions CSV` | No | Deductions CSV |
| `--number N` | No | Explicit invoice number (e.g. `2026/47`) — overrides the global counter outright and does not read or write it |
| `--incr` | No | Advance the global invoice-number counter (see below); without it, the last-issued number is reused |
| `--date D` | No | Invoice date, `YYYY-MM-DD` |
| `--duedate D` | No | Due date, `YYYY-MM-DD` |
| `--description "..."` | No | Override the first line item's description |
| `--service-period "..."` | No | Override the displayed billing period (e.g. `"May - November 2026"`). Without it, the period is always a single `Month YYYY` derived from `--date` — even when `--time`'s data actually spans multiple months. |
| `--md-only` | No | Only generate the `.md`, skip PDF compilation |
| `--pdf-only` | No | Only compile an already-generated `.md` to PDF |

## `--post-ar` (book the invoice to `invoices.beancount`)

```
account --invoice --time Nov2026.csv --post-ar --incr
```

| Flag | Description |
|---|---|
| `--post-ar` | Also appends a Dr-AR/Cr-income transaction for this invoice |
| `--client` | Client name (defaults.yaml: `client_name`) |
| `--ar-account` | AR account to debit (defaults.yaml: `ar_account`; else derived, see above) |
| `--income-account` | Income account to credit (defaults.yaml: `income_account`; else derived) |
| `--currency` | `INR` or e.g. `USD` (defaults.yaml: `currency`; default `INR`) |
| `--fx-rate` | Invoice-time FX rate to INR (required for non-INR unless auto-fetched via `forex_python`) |
| `--rate` | Hourly billing rate used to compute the total (defaults.yaml: `rate`; default `60`) |
| `--invoices-file` | Path to the permanent invoices ledger (default: `invoices.beancount`) |
| `--accounts-file` | Chart-of-accounts file to sanity-check `ar_account`/`income_account` are open (warns, doesn't block) |

For a non-INR client, the invoice-time FX rate is stored as `invoice_rate`
metadata on the posted transaction — not converted to INR at invoice time
at all — so `account --reconcile-invoice` (TICKET-012) can later compute
a real exchange gain/loss against the actual settlement, rather than a
tautological always-zero result.

## Service-period inference (not the invoice date)

`--date` (the invoice date) is **never** inferred from the filename — it
defaults to *today* (the day the invoice is actually issued), via
`csv_to_invoice.lua`'s own fallback, unless you pass `--date` explicitly.

What *is* inferred from `--time`'s filename, if `--service-period` isn't
given, is the **displayed service period** — the work period the invoice
covers, which is a separate concept from when it was issued:

- `timesheet_2026-11-01_to_2026-11-30.csv` → infers `"November 2026"`
  (start and end fall in the same month).
- `timesheet_2026-05-01_to_2026-11-30.csv` (a multi-month span) → infers
  `"May - November 2026"` — both the first and last ISO dates found in
  the filename are used, not just one.
- `timesheet_2025-12-01_to_2026-01-31.csv` (spanning a year boundary) →
  infers `"December 2025 - January 2026"`.
- A filename with no recognizable date, or only one, falls back to the
  underlying Lua filter's own single-month derivation from `--date`
  (today's month, unless `--date` is given).

An explicit `--service-period "..."` always overrides inference outright.

## Invoice numbering

Numbering is **global** — one counter shared across every customer's
invoices (stored at `~/.config/dyu_accounting/invoice.number`), not a
separate counter per working directory — and it only **advances** when
you pass `--incr`:

- No `--number` and no `--incr`: reuses the last-issued number. Useful
  for regenerating the same invoice (e.g. after fixing a typo in a CSV)
  without burning a new number.
- No `--number`, with `--incr`: advances to the next number
  (`<year>/<NN>`, resetting to `<year>/01` on year rollover) and persists
  it.
- `--number N`: always wins outright; the counter file is neither read
  nor written.
- First-ever run (no counter file yet): initializes to `<year>/01`
  regardless of `--incr`.

## Two-step workflow (edit the `.md` before compiling)

```
account --invoice --time Nov2026.csv --md-only   # generates Nov2026.md
$EDITOR Nov2026.md                                # adjust notes, etc.
account --invoice --time Nov2026.csv --pdf-only   # compiles Nov2026.pdf
```

## `defaults.yaml`

Per-customer working directory, holding fallback values. Two layers read
it:

- `csv_to_invoice.lua` (the Lua filter) applies it to `payment_info` and
  `notes` when those are left as a placeholder in
  `invoice.md.template`'s front matter.
- `dyu_accounting/invoice/__init__.py` (the Python wrapper, for
  `--post-ar`) reads a different, flat set of keys:
  `client_name`, `currency`, `rate`, `ar_account`, `income_account`,
  `accounts_file`, `gst_applicable`.

Not a `dyu_accounting` config file; this is specific to the invoice
engine and unrelated to the ledger-side `config.json` (see CONFIG.md).

## One-time per-client setup: `account --invoice --add-client`

```
account --invoice --add-client AiNekko --currency USD \
  --accounts-file ../../chart.beancount
```

Run once per client, from that client's own working directory. Writes a
starter `defaults.yaml` there with the standard account-naming pattern
already filled in:

| Field | Value |
|---|---|
| `client_name` | the name you passed |
| `currency` | `--currency` or `INR` |
| `rate` | `--rate` or `60` |
| `ar_account` | `Assets:<CURRENCY>:AccountReceivable:<client_name>` |
| `income_account` | `Income:<CURRENCY>:<client_name>` |
| `gst_applicable` | `false` (zero-rated/export default) |
| `accounts_file` | `--accounts-file`, if given |

Refuses to overwrite an existing `defaults.yaml` unless you pass
`--force`. **Review the generated casing against your real chart of
accounts before first use** — beancount account names are case-sensitive
(e.g. the real account might be `AiNekko`, not `Ainekko`), and this is
derived from the name you typed, not looked up. If you pass
`--accounts-file`, it checks immediately and warns (doesn't block) if the
derived accounts aren't actually opened there yet — the same check also
runs automatically on every later `--post-ar` call if `accounts_file` is
set in `defaults.yaml` (or passed via `--accounts-file` again).

`--client`/`--ar-account`/`--income-account`/`--currency`/`--rate` on
`--invoice ... --post-ar` itself follow the same precedence: an explicit
CLI flag wins, then `defaults.yaml`, then — only for `ar_account`/
`income_account` — the standard derived pattern above.

## Direct engine usage (without `account`)

The underlying `pandoc`/Lua/`Makefile` engine lives at
`dyu_accounting/invoice/` inside the installed package and can still be
invoked directly for development/testing:

```
cd dyu_accounting/invoice
make test       # sample invoice from all three CSVs (fixtures under test/fixtures/invoice/)
make test-time  # sample invoice, timesheet only
```

This bypasses the global/`--incr` numbering model entirely — direct
`make`/`pandoc` invocations use `csv_to_invoice.lua`'s own per-cwd
`invoice.number` file and auto-increment-on-placeholder behavior,
unchanged from before `account --invoice` existed.
