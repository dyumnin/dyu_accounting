#!/usr/bin/env bash
# TICKET-011 validation: run this in an environment that actually has
# `pandoc` and `xelatex` installed (this sandbox does not — confirmed via
# `which pandoc xelatex` returning nothing — so this step could not be
# executed by the validator agent itself).
#
# Purpose: prove that a wrapper built as two `subprocess.run(["pandoc", ...])`
# list-argv calls (mirroring the Makefile's `md`/`pdf` targets, per
# TICKET-011's Design Notes) produces output IDENTICAL to today's
# `make test` / `make test-time`, not just "same argv" (already proven via
# `make -n` dry-run comparison in wrapper_check.py — this script closes the
# remaining gap: actual byte-for-byte .md output, and that the .pdf compiles).
#
# Usage: run from the repo root:
#   bash TICKETS/validation/TICKET-011/human_run_pandoc_parity.sh
#
# Exits non-zero and prints a clear failure point if anything diverges.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
ENGINE_DIR="$REPO_ROOT/invoice-pipeline"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

echo "== Checking required tools =="
for bin in pandoc xelatex make; do
  if ! command -v "$bin" >/dev/null 2>&1; then
    echo "FAIL: '$bin' not found on PATH. This script needs pandoc+xelatex to run; install them and re-run." >&2
    exit 1
  fi
done
echo "OK: pandoc, xelatex, make all present."

echo
echo "== Step 1: ground truth via 'make test' (today's behavior) =="
GT="$WORK/ground_truth"
mkdir -p "$GT"
cp "$ENGINE_DIR"/test_*.csv "$GT/"
( cd "$GT" && make -f "$ENGINE_DIR/Makefile" test )
echo "Ground truth produced: $GT/test_invoice.md, $GT/test_invoice.pdf"

echo
echo "== Step 2: wrapper-equivalent via two direct subprocess-style pandoc calls =="
WR="$WORK/wrapper"
mkdir -p "$WR"
python3 - "$ENGINE_DIR" "$WR" <<'PYEOF'
import subprocess, sys, os

engine_dir, outdir = sys.argv[1], sys.argv[2]
base_md   = os.path.join(engine_dir, "invoice.md.template")
filter_lua = os.path.join(engine_dir, "csv_to_invoice.lua")
template  = os.path.join(engine_dir, "invoice.latex")

meta = [
    ("time", os.path.join(engine_dir, "test_timesheet.csv")),
    ("materials", os.path.join(engine_dir, "test_materials.csv")),
    ("deductions", os.path.join(engine_dir, "test_deductions.csv")),
    ("invoicedate", "2026-06-30"),
    ("duedate", "2026-07-30"),
]
meta_args = []
for k, v in meta:
    meta_args += ["--metadata", f"{k}={v}"]

out_md = os.path.join(outdir, "test_invoice.md")
out_pdf = os.path.join(outdir, "test_invoice.pdf")

md_argv = ["pandoc", base_md, "-L", filter_lua] + meta_args + ["-t", "markdown", "-s", "-o", out_md]
pdf_argv = ["pandoc", out_md, f"--template={template}", "--pdf-engine=xelatex", "-o", out_pdf]

print("MD argv:", md_argv)
subprocess.run(md_argv, check=True, cwd=outdir)
print("PDF argv:", pdf_argv)
subprocess.run(pdf_argv, check=True, cwd=outdir)
PYEOF
echo "Wrapper-equivalent produced: $WR/test_invoice.md, $WR/test_invoice.pdf"

echo
echo "== Step 3: diff MD output (must be byte-identical) =="
if diff -u "$GT/test_invoice.md" "$WR/test_invoice.md"; then
  echo "PASS: .md output is byte-identical."
else
  echo "FAIL: .md output diverged — see diff above. Design claim 'mirrors the Makefile exactly' does NOT hold as-is." >&2
  exit 1
fi

echo
echo "== Step 4: confirm PDF compiled and report expected totals =="
if [ -s "$WR/test_invoice.pdf" ]; then
  echo "PASS: PDF compiled, size=$(stat -c%s "$WR/test_invoice.pdf") bytes."
else
  echo "FAIL: PDF did not compile or is empty." >&2
  exit 1
fi
echo "Expected totals (per Makefile 'test' target and TICKET-011 Testing section):"
echo "  time=\$9600, materials=\$292.50, deductions=-\$150.00, grand=\$9742.50"
echo "ACTION: manually open $WR/test_invoice.pdf (or extract text, e.g. 'pdftotext $WR/test_invoice.pdf -') and confirm these totals appear."

echo
echo "== Step 5: same check for 'make test-time' (time-only invoice) =="
GT2="$WORK/ground_truth_time"
mkdir -p "$GT2"
cp "$ENGINE_DIR"/test_*.csv "$GT2/"
( cd "$GT2" && make -f "$ENGINE_DIR/Makefile" test-time )

WR2="$WORK/wrapper_time"
mkdir -p "$WR2"
python3 - "$ENGINE_DIR" "$WR2" <<'PYEOF'
import subprocess, sys, os
engine_dir, outdir = sys.argv[1], sys.argv[2]
base_md   = os.path.join(engine_dir, "invoice.md.template")
filter_lua = os.path.join(engine_dir, "csv_to_invoice.lua")
template  = os.path.join(engine_dir, "invoice.latex")
meta_args = ["--metadata", f"time={os.path.join(engine_dir, 'test_timesheet.csv')}",
             "--metadata", "invoicedate=2026-06-30"]
out_md = os.path.join(outdir, "test_invoice_time_only.md")
out_pdf = os.path.join(outdir, "test_invoice_time_only.pdf")
md_argv = ["pandoc", base_md, "-L", filter_lua] + meta_args + ["-t", "markdown", "-s", "-o", out_md]
pdf_argv = ["pandoc", out_md, f"--template={template}", "--pdf-engine=xelatex", "-o", out_pdf]
subprocess.run(md_argv, check=True, cwd=outdir)
subprocess.run(pdf_argv, check=True, cwd=outdir)
PYEOF

if diff -u "$GT2/test_invoice_time_only.md" "$WR2/test_invoice_time_only.md"; then
  echo "PASS: test-time .md output is byte-identical."
else
  echo "FAIL: test-time .md output diverged." >&2
  exit 1
fi

echo
echo "== ALL CHECKS PASSED =="
echo "Report these results (pass/fail + any diffs) back on TICKET-011 before go/no-go."
