"""
Independent computation of an invoice's grand total, for ledger-posting
purposes (--post-ar) - NOT a reimplementation of csv_to_invoice.lua's
rendering/formatting logic, just the arithmetic (sum hours * rate,
materials total, deductions total) that --post-ar needs as a precise
Decimal rather than a currency-formatted string. Mirrors the Lua filter's
column-name aliasing and rounding rule exactly (see parse_time_csv /
parse_items_csv / the `time_amount` line in csv_to_invoice.lua) so the
posted AR amount always matches what the rendered invoice shows.
"""
import csv
from decimal import Decimal, ROUND_HALF_UP

TASK_NAMES = {"task", "taskname", "task_name", "task name"}
HOURS_NAMES = {"hours", "hoursdecimal", "hours_decimal", "hours (decimal)", "duration"}
ITEM_NAMES = {"item", "description"}
AMOUNT_NAMES = {"amount", "total"}


def _normalize_header(h):
    return h.strip().lower().replace(" ", "").replace("_", "")


def _find_column(headers, names):
    normalized_names = {n.replace(" ", "").replace("_", "") for n in names}
    for i, h in enumerate(headers):
        if _normalize_header(h) in normalized_names:
            return i
    return None


def parse_time_csv(path):
    """Returns total_hours as a Decimal."""
    total = Decimal("0")
    with open(path, newline="") as f:
        reader = csv.reader(f)
        headers = next(reader, [])
        task_idx = _find_column(headers, TASK_NAMES) or 0
        hours_idx = _find_column(headers, HOURS_NAMES)
        if hours_idx is None:
            hours_idx = 1
        for row in reader:
            if not row or not any(c.strip() for c in row):
                continue
            task = row[task_idx].strip() if task_idx < len(row) else ""
            if not task or task.lower().startswith("total"):
                continue
            try:
                hours = Decimal(row[hours_idx].strip())
            except Exception:
                continue
            total += hours
    return total


def parse_items_csv(path):
    """Returns the summed `amount` column as a Decimal."""
    total = Decimal("0")
    with open(path, newline="") as f:
        reader = csv.reader(f)
        headers = next(reader, [])
        item_idx = _find_column(headers, ITEM_NAMES)
        if item_idx is None:
            item_idx = 0
        amt_idx = _find_column(headers, AMOUNT_NAMES)
        if amt_idx is None:
            amt_idx = len(headers) - 1
        for row in reader:
            if not row or not any(c.strip() for c in row):
                continue
            item = row[item_idx].strip() if item_idx < len(row) else ""
            if not item:
                continue
            try:
                amt = Decimal(row[amt_idx].strip())
            except Exception:
                amt = Decimal("0")
            total += amt
    return total


def compute_invoice_total(time_csv, materials_csv=None, deductions_csv=None, rate=Decimal("60")):
    """
    Returns (grand_total, total_hours) as Decimals, using the same rounding
    rule as csv_to_invoice.lua: time_amount = floor(total_hours*rate + 0.5)
    (i.e. round-half-up to the nearest whole currency unit), then summed
    with the raw (unrounded) materials/deductions totals.
    """
    rate = Decimal(str(rate))
    total_hours = parse_time_csv(time_csv)
    time_amount = (total_hours * rate).to_integral_value(rounding=ROUND_HALF_UP)

    grand = time_amount
    if materials_csv:
        grand += parse_items_csv(materials_csv)
    if deductions_csv:
        grand += parse_items_csv(deductions_csv)
    return grand, total_hours
