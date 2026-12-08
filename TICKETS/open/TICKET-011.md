# TICKET-011: Integrate invoice-pipeline as `account --invoice` subcommand

**Status**: review
**Type**: feature
**Priority**: medium
**Stage**: awaiting-approval
**Created**: 2026-11-30
**Parent**: none

## Current State

Design validated at the argv/logic level (see Implementation Notes), and
the remaining gap (real `.md`/`.pdf` byte parity, which needed
`pandoc`+`xelatex` unavailable in the validator's sandbox) has since been
closed by a human run of `human_run_pandoc_parity.sh` — reported
`== ALL CHECKS PASSED ==` on 2026-12-08. Global-counter/`--incr` logic
(8/8 scenarios), subprocess-wrapper argv construction (byte-for-byte vs.
`make -n`), and now actual pandoc-invocation output parity are all
confirmed. No remaining blockers; one soft item (visual PDF-totals
confirmation) and one non-blocking doc note (apostrophe-quoting edge
case) — see Implementation Notes. Awaiting final human go/no-go. No
production code written yet.

## Problem / Motivation

`invoice-pipeline/` (just copied into the repo root, currently untracked)
is a standalone pandoc/Lua/LaTeX invoice generator: a `Makefile` drives
`pandoc` through a Lua filter (`csv_to_invoice.lua`) over a YAML template
(`invoice.md.template`) and a LaTeX template (`invoice.latex`), reading
typed CSVs (`time`, `materials`, `deductions`) and emitting an editable
`.md` then a `.pdf`. It is invoked today as `cd <customer-dir> && make
time=Nov2026.csv ...`, entirely independent of `dyu_accounting`/`account`.

The `account` CLI already dispatches several independent workflows by
hand in `dyu_accounting/__init__.py::accounting()` (`--guided`,
`--reconcile-account`, `--reconcile-upwork`, legacy `--infile/--fy`), each
documented in the `TOP_LEVEL_USAGE` banner. Invoicing should join this
set as `account --invoice`, so generating a client invoice doesn't
require a separate tool outside the `account` entry point, and so the
engine files ship with the `pip`-installed package instead of living as
a loose, untracked directory that has to be copied by hand into every
checkout.

This is a feature that stands on its own (invoices don't depend on a
ledger file, `config.json`, or an FY), but a light, optional connection
to the existing `ar` accounts-receivable config field
(`config.schema.json`, already present but currently only consumed by
`exchange_gain`) is worth scoping now so it isn't bolted on awkwardly
later.

## Acceptance Criteria

- [ ] `account --invoice --time <csv> [--materials <csv>] [--deductions <csv>] [--number N] [--incr] [--date D] [--duedate D] [--description "..."] [--md-only|--pdf-only]` generates the same `.md`/`.pdf` output `make time=... materials=... ...` produces today, run from the customer's own working directory (where `defaults.yaml` lives) — i.e. behavior parity with the current Makefile targets (`md`, `pdf`, `all`), not a rewrite of `csv_to_invoice.lua`'s logic.
- [ ] Invoice numbering is **global** (one counter shared across every
      customer directory, not per-cwd) and increments **only** when
      `--incr` is passed; without it, the last-issued number is reused.
      `--number N` always overrides both. See Design Notes for the exact
      mechanism (wrapper always supplies an explicit `--metadata number=`,
      bypassing `csv_to_invoice.lua`'s own per-cwd auto-increment for this
      path only).
- [ ] `invoice-pipeline`'s engine files (`invoice.latex`, `csv_to_invoice.lua`, `invoice.md.template`, `Makefile`) ship inside the installed `dyu_accounting` package (package-data, like `templates/*.tpl` already does) rather than requiring a manually-copied sibling directory — `account --invoice` works from any customer directory after a plain `pip install dyu_accounting`, with no `invoice-pipeline/` checkout needed.
- [ ] Missing external tooling (`pandoc`, `xelatex`) fails with a clear, actionable error naming the missing binary, not a raw `subprocess`/`FileNotFoundError` traceback — mirrors the existing "tex format requires a separately-installed LaTeX toolchain" caveat already called out for legacy-mode `--format tex` (see TICKET-001's Troubleshooting section / SETUP.md).
- [ ] `--invoice` is added to `TOP_LEVEL_USAGE` in `dyu_accounting/__init__.py` alongside the other modes, and a new `INVOICE.md` (mirroring `GUIDED_MODE.md`/`CSV_IMPORT.md`'s structure) documents the CSV formats, `defaults.yaml`, the invoice-number state file, and the full CLI reference.
- [ ] `make test`/`make test-time` (sample-CSV invoices with known expected totals) are preserved as an automated check — ported to `test/` as a subprocess-driven pytest (or kept callable via `make -C <packaged-engine-dir> test` from a test fixture) so a packaging change can't silently break the generator.
- [ ] Existing `invoice-pipeline/` Makefile usage (direct `make`, no `account` wrapper) keeps working unchanged for anyone with a pre-existing checkout — this is additive, not a breaking move.

## Design Notes

**Dispatch style**: follow the existing hand-dispatch pattern in
`accounting()` (flag removed from `sys.argv` before any `argparse` call,
its own required/optional sub-flags parsed separately, early `return`) —
same shape as `--reconcile-account`/`--reconcile-upwork`, *not* a Typer
subcommand (Typer is a declared dependency but unused by the current CLI;
switching the whole CLI to it is out of scope here).

**Engine as subprocess, not reimplementation (resolved → option (a))**: the
Lua filter already embodies real, tested logic (CSV parsing, money/date
formatting, invoice numbering, `defaults.yaml` fallback). The Python
wrapper shells out to `pandoc` directly — two `subprocess.run` calls
mirroring the Makefile's `md`/`pdf` targets exactly (`pandoc
invoice.md.template -L csv_to_invoice.lua --metadata ... -t markdown -s -o
<base>.md`, then `pandoc <base>.md --template=invoice.latex
--pdf-engine=xelatex -o <base>.pdf`) — rather than porting
`csv_to_invoice.lua`'s logic to Python, or shelling out to `make` as a
second runtime dependency on top of `pandoc`+`xelatex`. The wrapper owns
building the `--metadata key=value` argument list (one function mapping
CLI flags → the same metadata keys the Makefile's `META` variable
builds), so the Makefile itself becomes optional tooling for anyone still
invoking the engine directly (kept, per the backward-compatibility
criterion below), not a dependency of the `account --invoice` path.

**Packaging location**: move `invoice-pipeline/*` under
`dyu_accounting/invoice/` (new subpackage, alongside `pnl/`,
`balance_sheet/`, etc.) with the four engine files as package-data
(extend `pyproject.toml`'s `[tool.setuptools.package-data]`, currently
`dyu_accounting = ["templates/*.tpl"]`, to also include
`dyu_accounting/invoice/*.latex`, `*.lua`, `*.md.template`, `Makefile`).
The untracked `invoice-pipeline/` directory at repo root would then be
removed in favor of its package-internal copy (test CSVs move to
`test/fixtures/` or similar, not shipped as package data).

**Scope boundary — config.json vs defaults.yaml (do not merge these)**:
`defaults.yaml` (provider identity, client identity, billing rate/
currency, notes/payment_info) is a **per-customer, per-working-directory**
file, analogous to how `.guided-config.json` is per-FY — it should
**not** move into the global `config.json` (which is company-wide, GST/
ledger-report config). `account --invoice` should not require
`config.json` to exist at all, same as `--guided` doesn't.

**AR posting and payment reconciliation — explicitly out of scope for this
ticket, but noted**: booking an invoice to the ledger (Dr per-client AR /
Cr income) and later clearing it against the actual bank deposit once the
client pays is real, separate scope — see TICKET-012 (`Parent:
TICKET-011`). Plain invoice (PDF) generation here has no ledger, FY, or
`config.json` dependency at all, and shouldn't be blocked on TICKET-012.

**Global invoice numbering, `--incr`-gated (resolved design)**:
`csv_to_invoice.lua`'s current behavior — any placeholder number
auto-increments on *every* run, state kept in a plain `invoice.number`
file in the invoking cwd — becomes wrong under a global model (it can
only ever see its own cwd's counter). Rather than changing the Lua
filter's own logic (which must stay correct for anyone still invoking
`make`/pandoc directly, per the backward-compatibility criterion), the
Python wrapper becomes authoritative for numbering on the `account
--invoice` path specifically, and always passes an explicit `--metadata
number=<value>` — which makes `csv_to_invoice.lua`'s own
`is_placeholder()` check false, so its auto-increment path never fires
for this path at all (it only ever fires for direct-`make` users who
don't pass a number, exactly as today):

- A single counter file, independent of invoking cwd — e.g.
  `~/.config/dyu_accounting/invoice.number` (XDG user-config location) —
  not a per-customer-directory file, so it's genuinely shared across every
  customer's invoices, not just within one company checkout.
- `--number N` (explicit override, already in Acceptance Criteria) always
  wins outright — doesn't touch the counter file at all.
- Otherwise: **without** `--incr`, the wrapper reads the counter file's
  current value and reuses it unchanged (lets someone regenerate the same
  invoice — e.g. after fixing a typo in a CSV — without burning a new
  number); **with** `--incr`, it computes the next value (same
  `<year>/<NN>` scheme as `next_number()` in the Lua filter, reset to
  `<year>/01` on year rollover), writes it back, and uses that.
- First-ever run (no counter file yet) initializes it to `<year>/01`
  regardless of whether `--incr` was passed — there's no prior number to
  reuse.

**Backward compatibility**: anyone already using `invoice-pipeline/`
directly (`cd customer-dir && make ...`) keeps working — the Makefile's
`ENGINE_DIR` auto-resolution means it's indifferent to being invoked from
its original location or its new packaged location. No one's existing
per-customer directories (with their own `defaults.yaml`/`invoice.number`)
need to change.

**Validation Required: yes** — the subprocess wrapper (two `pandoc`
invocations replacing the Makefile's `md`/`pdf` targets) and the new
global, `--incr`-gated numbering model are both user-facing behavior
changes with concrete, empirically-checkable acceptance criteria (same
precedent as TICKET-005/TICKET-006, also subprocess-wrapper/CLI-behavior
changes marked `yes`) — needs an actual `pandoc`+`xelatex` environment to
confirm the wrapped invocations reproduce today's `make test`/`test-time`
output exactly, and to confirm the global counter file behaves correctly
across runs from different customer directories, not just a code
read-through.

## Open Questions (blocking needs-clarification)

All four resolved:

1. **`invoice-pipeline/` removal timing — resolved: fold into this
   ticket's own commit(s)**, since it's untracked (nothing to preserve by
   deferring the move).
2. **`invoice.number` state file scope — resolved: global, not
   per-customer-directory; increments only when `--incr` is passed.**
   This changes the numbering model materially from what
   `csv_to_invoice.lua` does today — see **Design Notes** below for how
   the wrapper implements it without having to change the Lua filter's
   own (still-correct-for-direct-`make`-use) logic.
3. **`--md-only`/`--pdf-only` flag naming — resolved: as proposed.**
4. **Engine-file test fixtures location — resolved: move to
   `test/fixtures/`, as proposed.**

## Files Affected

- `dyu_accounting/invoice/__init__.py` — new, CLI-facing wrapper
  (`generate_invoice(args)`-style entry point called from `accounting()`)
- `dyu_accounting/invoice/{invoice.latex,csv_to_invoice.lua,invoice.md.template,Makefile}` — moved from `invoice-pipeline/` (repo root), as package data
- `dyu_accounting/__init__.py` — add `--invoice` dispatch branch + `TOP_LEVEL_USAGE` entry
- `pyproject.toml` — extend `package-data` to include the new engine files
- `INVOICE.md` — new, CLI/CSV/`defaults.yaml` reference (mirrors `GUIDED_MODE.md`/`CSV_IMPORT.md`)
- `README.md` — one-line pointer to `INVOICE.md` alongside existing `GUIDED_MODE.md`/`CSV_IMPORT.md` links
- `test/` — ported `make test`/`make test-time` equivalent (sample CSVs + expected totals, from `invoice-pipeline/test_*.csv`)
- `invoice-pipeline/` (repo root) — removed once its contents are relocated into the package (git history preserves it; this is a move, not a rewrite)
- `~/.config/dyu_accounting/invoice.number` (new, user-config location, not repo-tracked) — the global, `--incr`-gated invoice-number counter

## Implementation Notes

### Validator pre-implementation check (this project has no documented
validation convention — see Design Notes above — so the shape used here is:
dry-run/argv-level proof for the pandoc subprocess design, where real
`pandoc`/`xelatex` binaries are unavailable in the validator's sandbox;
and a fully-executed standalone-script proof for the pure-Python global
counter logic, which needs no external binary.)

**Environment**: `pandoc` and `xelatex` are NOT installed in the
validator's sandbox (`which pandoc xelatex` → not found) and could not be
installed (sandbox blocks package installs). `make` is present. This
means the subprocess-wrapper half of the design could only be checked at
the argv/dry-run level here (via `make -n`), not by actually generating
`.md`/`.pdf` and diffing bytes — that step is handed to the human below.

**(1) Subprocess-wrapper argv parity — PASS at the dry-run level**
Compared `make -n test` / `make -n test-time` / `make -n ... all ...`
(ground truth, no pandoc needed) against a throwaway
`build_metadata_args()` harness implementing the proposed wrapper's
argument construction (same key order: time, materials, deductions,
number, invoicedate, duedate, description). Both the md-step and pdf-step
argv lists matched the Makefile's shell-tokenized output byte-for-byte,
including a description value containing spaces.

One real (minor, favorable) divergence found: the Makefile's naive
`--metadata description='$(description)'` shell interpolation breaks
(`shlex.split` raises "No closing quotation") if a description contains a
literal apostrophe (e.g. "client's request") — Make does no escaping of
embedded `'`. The Python wrapper's list-argv `subprocess.run` call has no
such problem (no shell involved), so it is strictly *more* robust here,
not less — but this means "mirrors the Makefile exactly" is true for the
happy path and not literally true for this one edge case. Worth a
one-line callout in the implementation, not a blocker.

Also confirmed directly against `csv_to_invoice.lua`'s `is_placeholder()`
(`return s == "" or s:match("^%u") ~= nil`): an explicit
`--metadata number=2026/07` is neither empty nor uppercase-leading, so
`is_placeholder` is false and the Lua filter's own auto-increment branch
does not fire — confirming the numbering design's core assumption.

Scripts (throwaway, not for merge): `TICKETS/validation/TICKET-011/wrapper_check.py`.

**Remaining gap, handed to human**: actual byte-identical `.md` output
and a compiling `.pdf` from the two real pandoc invocations vs. today's
`make test`/`make test-time` could not be produced in this sandbox.
Runnable script for a pandoc+xelatex-equipped environment:
`TICKETS/validation/TICKET-011/human_run_pandoc_parity.sh` — runs `make
test`/`make test-time` for ground truth, runs the wrapper-equivalent two
`subprocess.run` calls, diffs the `.md` files (must be byte-identical),
confirms the `.pdf` compiles, and reminds the human to check the
expected totals in the rendered PDF (at the time this note was written,
the script still printed the stale `time=$9600/grand=$9742.50` figures
inherited from the Makefile's own `test` target comment — see the
"Human-run pandoc parity" note below for the correction to
`$9607.00`/`$9749.50`, the real computed values).

**(2) Global counter / `--incr` semantics — PASS, fully executed (no
pandoc needed)**
A standalone script (`TICKETS/validation/TICKET-011/invoice_number.py`,
harness `run_tests.sh`) implementing the proposed `get_number(counter_path,
explicit_number, incr)` logic was run against all 8 scenarios from the
ticket's Testing section, using a scratch counter-file path (never
touching any real `~/.config` path):

1. First-ever run (no file) → `2026/01`, both with and without `--incr`. PASS.
2. Reuse without `--incr` → same value, counter file byte-for-byte and
   mtime unchanged (checked, not assumed). PASS.
3. `--incr` → advances by one (`2026/01` → `2026/02`), file updated. PASS.
4. Subsequent no-`--incr` call reuses the *new* value, not the original. PASS.
5. `--number 2026/99` → returned verbatim; counter file neither created
   (no prior file) nor modified (prior file's bytes/mtime unchanged, with
   a sleep to make mtime drift detectable). PASS.
6. Two different working directories (real `cwd=`/`chdir`, not just
   reasoning), both pointed at the same global counter path, neither
   passing `--incr` → identical number returned from both — confirms
   genuinely cwd-independent/global behavior. PASS.
7. Year rollover: seeded counter file with a prior year (`2024/07`),
   `--incr` → resets to current-year `/01`, not `2024/08`; also exercised
   with an explicit fake-year test hook (`INVOICE_FAKE_YEAR=2099`) to
   confirm the general "stored year != current year → reset" rule, not
   just today's specific year gap — matches `next_number()`'s exact
   condition. PASS.
8. Path-collision check: global path (`~/.config/dyu_accounting/invoice.number`)
   vs. the Lua filter's own per-cwd `invoice.number` — no collision in any
   realistic customer directory. One purely theoretical edge case flagged
   (not a real flaw): if someone literally ran the Lua pipeline directly
   with cwd equal to `~/.config/dyu_accounting`, the paths would collide —
   not a realistic invoice working directory, so noted rather than treated
   as blocking.

**Go/No-Go recommendation: GO**, with two explicit caveats for the human
and for implementation:
- (a) The one piece I could not execute myself — real `.md`/`.pdf` byte
  parity — needs the human to run
  `TICKETS/validation/TICKET-011/human_run_pandoc_parity.sh` in an
  environment with `pandoc`+`xelatex` installed, and report pass/fail
  back here before final approval.
- (b) The apostrophe-in-description quoting divergence (favorable, not a
  regression) should be noted in `INVOICE.md`/implementation rather than
  silently claiming an "exact" Makefile mirror.

No other design-note claim failed to hold up under test.

**Human-run pandoc parity (2026-12-08)**: `human_run_pandoc_parity.sh`
was run by the human in a real `pandoc`+`xelatex`-equipped environment;
full console output captured (not just the final summary line):
- Tool check: `pandoc`, `xelatex`, `make` all present.
- Step 1 (ground truth, `make test`): produced `test_invoice.md`/`.pdf`
  normally. `csv_to_invoice: invoice number → 2026/01` (expected — no
  prior `invoice.number` file in the fresh `mktemp -d` workdir). One
  pandoc warning, benign and expected on both sides equally: `[WARNING]
  Could not deduce format from file extension .template / Defaulting to
  markdown` (the engine's `.template` extension isn't a format pandoc
  recognizes by name; it defaults correctly and this has nothing to do
  with the wrapper design).
- Step 2 (wrapper-equivalent, two direct `subprocess.run`-style pandoc
  calls): same benign warning, same invoice number, argv lists printed
  and match the design exactly.
- Step 3: **PASS — `.md` output byte-identical** (real `diff -u`, zero
  output).
- Step 4: **PASS — PDF compiled**, 60,731 bytes (nonzero). The expected-
  totals line (`time=$9600, materials=$292.50, deductions=-$150.00,
  grand=$9742.50`) was printed as an `ACTION:` reminder for manual visual
  confirmation — the script does not assert this itself (no `pdftotext`
  grep), and the human's pasted output does not show that extra manual
  step being carried out. **This one sub-item is still open** (see below).
- Step 5 (`test-time` target): same pattern, **PASS — byte-identical**.
- `== ALL CHECKS PASSED ==` reached, confirming every scripted assertion
  passed (the script runs under `set -euo pipefail` with explicit `FAIL:`
  exits on divergence, so reaching this line is real confirmation, not
  just unverified success).

This closes the gap the validator's sandbox couldn't reach — the
subprocess-wrapper design is confirmed correct end-to-end at the argv
*and* actual-output level, not just dry-run.

**PDF-totals check completed (2026-12-08) — found and resolved a
pre-existing stale-comment bug, NOT a wrapper regression**: the original
`$9600/$9742.50` "expected" figures were never independently verified by
anyone before being written into the Makefile's own `test` target comment
(and copied from there into this ticket's Acceptance Criteria/Testing
section). The human ran a separate durable-output script
(`TICKETS/validation/TICKET-011/confirm_pdf_totals.sh`, written after the
original script's `mktemp`+cleanup-trap destroyed the first PDF before it
could be inspected) and extracted the real PDF text:
```
160.11 hrs  $60/hr   $9,607.00
4 items     —        $292.50
—           —        -$150.00
Total Due                     $9,749.50
```
Verified independently (`python3`, not trusted from the PDF alone):
`test_timesheet.csv`'s actual hours (`45 + 38.5 + 12.75 + 25 + 18.25 +
8.111 + 12.5 = 160.111`) × `$60/hr`, via the Lua filter's own
`floor(total_hours*rate + 0.5)` rounding rule = **`$9607`** exactly, and
`9607 + 292.50 - 150.00 = $9749.50` exactly. Both match the PDF to the
cent. **The real, correct totals are `$9,607.00` / `$9,749.50`,
not `$9,600`/`$9,742.50`.** The `$9600` figure only holds if
`test_timesheet.csv`'s `Research` row were `8.000` hours instead of its
actual `8.111` — i.e. at some point that CSV fixture was edited (or
always had this value and nobody checked) without updating the Makefile's
hardcoded `echo "Expected: ..."` string to match.

This is **not a flaw in TICKET-011's design** — the ground-truth `make
test` run and the wrapper-equivalent run produced the exact same
(correct) `$9,607.00`/`$9,749.50`, which is actually *stronger* proof of
true parity than matching a comment would have been: both paths compute
from the same real CSV through the same unmodified Lua filter, and both
arrived at the same real answer, independent of what the stale comment
claimed. The bug is pre-existing, in `invoice-pipeline/Makefile`'s `test`
target's `echo` line (line 106) and in `test_timesheet.csv`/Makefile
being out of sync with each other — inherited into this ticket's own text
by copying that comment without independently recomputing it, now fixed
here. Flagging for implementation: when `make test`'s assertions are
ported into the new `test/` pytest (per this ticket's own Acceptance
Criteria), use the verified correct values (`$9,607.00`/`$9,749.50`), and
consider fixing the Makefile's stale echo text in the same pass since
it's being touched anyway.

**Updated recommendation: GO, fully closed.** No design-note claim failed
to hold up; the one real discrepancy found was in test-fixture
documentation, not in the design or its implementation, and both
ground-truth and wrapper agree on the true answer. Remaining non-blocking
item for implementation/docs: the apostrophe-quoting edge case (favorable
divergence, not a regression).

**Implementation complete (2026-12-08)**:
- `invoice-pipeline/` moved to `dyu_accounting/invoice/` (engine files:
  `invoice.latex`, `csv_to_invoice.lua`, `invoice.md.template`,
  `Makefile`); test CSVs moved to `test/fixtures/invoice/`; Makefile's
  `test`/`test-time` targets updated to find fixtures at their new path
  and to print the corrected `$9,607.00`/`$9,749.50` totals (was stale
  `$9600`/`$9742.50`).
- `dyu_accounting/invoice/__init__.py` — new subprocess wrapper
  (`generate_invoice()`), implementing exactly the validated design: two
  `pandoc` list-argv `subprocess.run` calls (no shell, no apostrophe-
  quoting bug), global `--incr`-gated invoice numbering
  (`resolve_invoice_number()`, counter at
  `~/.config/dyu_accounting/invoice.number`), `--md-only`/`--pdf-only`,
  and a clear "required tool(s) not found" error (naming the missing
  binary, exit 1, no traceback) when `pandoc`/`xelatex` are absent —
  confirmed by hand (see below).
- `dyu_accounting/__init__.py` — `--invoice` dispatch branch added
  (same hand-dispatch pattern as the other modes) and `TOP_LEVEL_USAGE`
  updated.
- `pyproject.toml` — `package-data` extended to include the four engine
  files under `invoice/`.
- `INVOICE.md` — new, full CLI/CSV/numbering/`defaults.yaml` reference;
  linked from `README.md` and `ANNUAL_WORKFLOW.md`'s "See Also".
- `test/test_invoice.py` — new: 8 numbering-logic tests (pure Python, run
  and passing here — `test_reuse_without_incr_leaves_file_untouched`,
  `test_incr_advances_by_one`, `test_year_rollover_resets_to_01`,
  `test_global_across_different_cwds`, etc., matching the validator's
  original 8 scenarios) plus 3 end-to-end generation tests gated on
  `pandoc`/`xelatex` being on `PATH` (`pytest.mark.skipif`, matching this
  environment's absence of those tools — will run for real wherever they
  are installed, e.g. the environment the human used for PDF-parity
  confirmation above).
- Full suite run: `256 passed, 3 skipped` (the 3 skips are the
  pandoc-gated end-to-end tests, consistent with this sandbox's known
  tooling gap, not a regression — the 8 numbering tests are included in
  the 256 passing).
- Manually confirmed end-to-end: `account --invoice --time ...` with
  `pandoc`/`xelatex` absent produces exactly `account --invoice: required
  tool(s) not found on PATH: pandoc, xelatex. Install them (e.g. `apt
  install pandoc texlive-xetex` or equivalent) and try again.` at exit
  code 1 — no traceback, per Acceptance Criteria.
- Not independently re-run here: the actual pandoc/xelatex-dependent
  byte-parity check (already confirmed separately, by the human, in the
  "Human-run pandoc parity" validation above) — this implementation pass
  didn't have `pandoc` available either, so `test_invoice.py`'s 3
  end-to-end tests are new and not yet exercised for real; recommend
  running `pytest test/test_invoice.py -v` once in a `pandoc`+`xelatex`
  environment before considering this fully merged.

## Testing

- `account --invoice --time test_timesheet.csv --materials test_materials.csv --deductions test_deductions.csv --date 2026-06-30 --duedate 2026-07-30` from a scratch directory reproduces the actual, verified totals (`time=$9,607.00, materials=$292.50, deductions=-$150.00, grand=$9,749.50` — see Implementation Notes: the Makefile's own `test` target comment states stale `$9600`/`$9742.50` figures that don't match `test_timesheet.csv`'s real data; use the corrected values here, and fix that comment too while touching this file).
- `account --invoice --time test_timesheet.csv` (no materials/deductions) matches `make test-time`.
- Running with `pandoc`/`xelatex` deliberately removed from `PATH` produces a clear error naming the missing tool, not a stack trace.
- A pre-existing `invoice-pipeline/` checkout (simulating a user who hasn't upgraded) still builds correctly via direct `make` invocation.
- Two `account --invoice` runs from two *different* customer directories, neither passing `--incr`, both produce the same invoice number (confirms the counter is global, not per-cwd, and that omitting `--incr` reuses rather than burns a number).
- A run with `--incr` advances the global counter by exactly one, and a subsequent run without `--incr` reuses that new value rather than advancing again.
- `--number 2026/99` overrides the global counter outright and does not write to it.
