#!/usr/bin/env bash
# TICKET-011: standalone totals check for the wrapper-equivalent PDF.
#
# Unlike human_run_pandoc_parity.sh, this writes to a durable directory
# (no mktemp + cleanup trap) so the PDF survives after the script exits,
# and greps its extracted text for the expected dollar figures instead of
# asking you to open it in a viewer.
#
# Requires: pandoc, xelatex, pdftotext (poppler-utils) on PATH.
#
# Usage: bash TICKETS/validation/TICKET-011/confirm_pdf_totals.sh

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
ENGINE_DIR="$REPO_ROOT/invoice-pipeline"
OUT_DIR="/tmp/ticket011_pdf_check"

for bin in pandoc xelatex pdftotext; do
  if ! command -v "$bin" >/dev/null 2>&1; then
    echo "FAIL: '$bin' not found on PATH." >&2
    exit 1
  fi
done

mkdir -p "$OUT_DIR"
cd "$OUT_DIR"

pandoc "$ENGINE_DIR/invoice.md.template" -L "$ENGINE_DIR/csv_to_invoice.lua" \
  --metadata time="$ENGINE_DIR/test_timesheet.csv" \
  --metadata materials="$ENGINE_DIR/test_materials.csv" \
  --metadata deductions="$ENGINE_DIR/test_deductions.csv" \
  --metadata invoicedate='2026-06-30' \
  --metadata duedate='2026-07-30' \
  -t markdown -s -o test_invoice.md

pandoc test_invoice.md --template="$ENGINE_DIR/invoice.latex" --pdf-engine=xelatex -o test_invoice.pdf

echo
echo "PDF written to: $OUT_DIR/test_invoice.pdf (not cleaned up — inspect it directly if you like)"
echo
echo "Expected: time=\$9600, materials=\$292.50, deductions=-\$150.00, grand=\$9742.50"
echo "Extracted PDF text matching those figures:"
pdftotext test_invoice.pdf - | grep -iE 'amount due|9,?600|292\.50|150\.00|9,?742\.50' || {
  echo "No matching lines found — inspect $OUT_DIR/test_invoice.pdf manually." >&2
  exit 1
}
