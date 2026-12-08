"""
TICKET-012 re-validation prototype (round 2, post-revision).

This is SCRATCH / proof-of-concept code only. It lives under
TICKETS/validation/TICKET-012/, not dyu_accounting/, and is not wired into
the real CLI. It implements just enough of the revised Design Notes to
exercise, end-to-end through beancount's own loader, the two pieces that
changed since the first validation round (2026-12-07):

  1. USD/FX exchange-gain math using an independently-captured
     `invoice_rate` transaction-metadata field (not a rate back-solved from
     the settlement itself).
  2. A concrete matching-tolerance formula (2% of invoiced amount, floored
     at Rs50, capped at Rs2000, per-client overridable) that decides
     whether a candidate deposit counts as a match at all - separate from
     where the residual/shortfall gets routed once matched.

The matching/disambiguation/multi-bank-scan/no-match machinery itself is
NOT the target of this round's validation (a prior round already proved
that sound, 9/9 tests) - functions below that touch it
(`find_candidates`) are deliberately minimal scaffolding, reused/adapted
only far enough to exercise the FX and tolerance math realistically
through on-disk fixtures and beancount.loader.load_file.
"""

import datetime
import glob
import os
from decimal import Decimal
from typing import List, Optional, Tuple

from beancount.core import data

from dyu_accounting.reconcile_account import _load_transactions, _write_entries

EXCHANGE_GAIN_ACCOUNT = "Assets:INR:ExchangeGain"
BANK_CHARGES_ACCOUNT = "Expenses:INR:BankCharges"

DEFAULT_TOLERANCE_PCT = Decimal("0.02")
DEFAULT_TOLERANCE_FLOOR = Decimal("50")
DEFAULT_TOLERANCE_CAP = Decimal("2000")


# ---------------------------------------------------------------------------
# Tolerance formula (Revision 2)
# ---------------------------------------------------------------------------

def compute_tolerance(
    invoiced_amount_inr: Decimal,
    pct: Decimal = DEFAULT_TOLERANCE_PCT,
    floor: Decimal = DEFAULT_TOLERANCE_FLOOR,
    cap: Decimal = DEFAULT_TOLERANCE_CAP,
) -> Decimal:
    """
    The ticket's Design Notes give three numbers (2% / floor Rs50 / cap
    Rs2000) but do not spell out how they combine. Chosen formula (flagged
    in the validation report as the ambiguous point):

        tolerance = max(floor, min(cap, pct * invoiced_amount_inr))

    i.e. the percentage figure is the primary driver, clamped into the
    [floor, cap] band at both ends. This is the standard "floored and
    capped percentage" shape (same idiom as a bank's own min/max fee
    schedule) and is the only reading of "floored at X, capped at Y" that
    keeps the band monotonic and avoids a floor that exceeds the cap on
    tiny invoices.
    """
    return max(floor, min(cap, pct * invoiced_amount_inr))


# ---------------------------------------------------------------------------
# Revision 1: USD/FX clearing using the *stored* invoice_rate
# ---------------------------------------------------------------------------

def post_ar_usd(ar_account: str, income_account: str, invoice_label: str,
                 date: datetime.date, invoiced_usd: Decimal,
                 invoice_rate: Decimal) -> data.Transaction:
    """
    Build the --post-ar-equivalent AR-booking transaction for a USD/foreign
    client: invoice_rate is transaction METADATA only, no INR posting.
    """
    meta = data.new_metadata("<reconcile_invoice_v3>", 0)
    meta["invoice_rate"] = invoice_rate
    postings = [
        data.Posting(ar_account, data.Amount(invoiced_usd, "USD"), None, None, None, None),
        data.Posting(income_account, data.Amount(-invoiced_usd, "USD"), None, None, None, None),
    ]
    return data.Transaction(meta, date, "*", None, invoice_label, frozenset(), frozenset(), postings)


def clear_usd_ar(ar_account: str, invoiced_usd: Decimal, invoice_rate: Decimal,
                  deposit_entry: data.Transaction) -> Tuple[data.Transaction, Decimal]:
    """
    Complete a single-leg bank deposit transaction clearing a USD AR
    account, using the given (already-known, independently-captured)
    invoice_rate - NOT a rate back-solved from the deposit itself.

    Mirrors reconcile_upwork.py's own pattern exactly: a priced posting
    converts the USD AR leg into INR at invoice_rate, and the
    ExchangeGain posting auto-balances to whatever's left over.

    Sign convention (inherited from reconcile_upwork.py): the ExchangeGain
    posting is expected_inr - actual_inr, i.e. POSITIVE when the deposit
    settled for LESS than expected (a loss), NEGATIVE when it settled for
    more (a gain) - the inverse of what the account's name suggests at a
    glance.
    """
    actual_inr = deposit_entry.postings[0].units.number
    expected_inr = invoiced_usd * invoice_rate
    new_postings = list(deposit_entry.postings) + [
        data.Posting(ar_account, data.Amount(-invoiced_usd, "USD"),
                     None, data.Amount(invoice_rate, "INR"), None, None),
        data.Posting(EXCHANGE_GAIN_ACCOUNT, None, None, None, None, None),
    ]
    completed = deposit_entry._replace(postings=new_postings)
    gain = expected_inr - actual_inr
    return completed, gain


def clear_usd_ar_BUGGY_backsolved_rate(
    ar_account: str, invoiced_usd: Decimal, deposit_entry: data.Transaction
) -> Tuple[data.Transaction, Decimal]:
    """
    NEGATIVE CONTROL ONLY - reproduces the pre-revision (2026-12-07) bug:
    deriving the clearing rate from actual_inr / invoiced_usd instead of
    reading the stored invoice_rate metadata. Used by
    test_v1_backsolved_rate_reproduces_old_bug to prove the old failure
    mode is real and that the new design (clear_usd_ar, above) is the fix.
    Never call this from real reconciliation logic.
    """
    actual_inr = deposit_entry.postings[0].units.number
    backsolved_rate = actual_inr / invoiced_usd
    new_postings = list(deposit_entry.postings) + [
        data.Posting(ar_account, data.Amount(-invoiced_usd, "USD"),
                     None, data.Amount(backsolved_rate, "INR"), None, None),
        data.Posting(EXCHANGE_GAIN_ACCOUNT, None, None, None, None, None),
    ]
    completed = deposit_entry._replace(postings=new_postings)
    expected_inr = invoiced_usd * backsolved_rate
    gain = expected_inr - actual_inr
    return completed, gain


# ---------------------------------------------------------------------------
# Domestic clearing (bank-fee shortfall -> Expenses:INR:BankCharges)
# ---------------------------------------------------------------------------

def clear_domestic_ar(ar_account: str, invoiced_inr: Decimal,
                       deposit_entry: data.Transaction) -> Tuple[data.Transaction, Decimal]:
    actual_inr = deposit_entry.postings[0].units.number
    new_postings = list(deposit_entry.postings) + [
        data.Posting(ar_account, data.Amount(-invoiced_inr, "INR"), None, None, None, None),
        data.Posting(BANK_CHARGES_ACCOUNT, None, None, None, None, None),
    ]
    completed = deposit_entry._replace(postings=new_postings)
    variance = invoiced_inr - actual_inr
    return completed, variance


# ---------------------------------------------------------------------------
# Minimal matching scaffolding (NOT the target of this validation round -
# the prior round already proved disambiguation/multi-bank-scan/no-match
# sound; this is reused only far enough to drive the tolerance tests
# end-to-end through real on-disk fixtures).
# ---------------------------------------------------------------------------

def find_candidates(entries_by_path: dict, expected_amount: Decimal, currency: str,
                     center_date: datetime.date, window_days: int,
                     tolerance: Decimal) -> List[Tuple[str, data.Transaction]]:
    """
    Scan every already-loaded intermediate ledger (entries_by_path: path ->
    list of Transaction, loaded exactly once by the caller so the returned
    entry objects are the SAME objects the caller will write back - a
    second independent load would hand back structurally-equal but
    identity-distinct Transaction objects, silently breaking any `is`-based
    replacement later) for an unresolved (single-posting) deposit whose
    date is within window_days of center_date and whose amount is within
    `tolerance` of expected_amount (either shortfall or overage - the
    tolerance check only gates whether a candidate counts as a match at
    all; where the residual is routed is decided separately, after a match
    is chosen).
    """
    out = []
    for path, entries in entries_by_path.items():
        for entry in entries:
            if len(entry.postings) != 1:
                continue
            posting = entry.postings[0]
            if posting.units is None or posting.units.currency != currency:
                continue
            if abs((entry.date - center_date).days) > window_days:
                continue
            if abs(posting.units.number - expected_amount) > tolerance:
                continue
            out.append((path, entry))
    return out


def reconcile_invoice(
    fy: str,
    invoice_entry: data.Transaction,
    ar_account: str,
    invoiced_amount: Decimal,
    is_usd: bool,
    due_date: datetime.date,
    window_days: int = 30,
    tolerance_pct: Decimal = DEFAULT_TOLERANCE_PCT,
    tolerance_floor: Decimal = DEFAULT_TOLERANCE_FLOOR,
    tolerance_cap: Decimal = DEFAULT_TOLERANCE_CAP,
) -> Optional[Tuple[str, Decimal]]:
    """
    End-to-end --reconcile-invoice-equivalent used by the Revision 2(d)
    test: finds a candidate INR deposit within tolerance of the expected
    INR value, then books the FULL residual (not a tolerance-trimmed
    residual) to ExchangeGain (USD) or BankCharges (domestic).

    Returns (written_path, gain_or_variance) or None if no unique match.
    """
    intermediate_dir = f"FY{fy}/intermediate"
    if is_usd:
        invoice_rate = Decimal(str(invoice_entry.meta["invoice_rate"]))
        expected_inr = invoiced_amount * invoice_rate
    else:
        expected_inr = invoiced_amount

    tolerance = compute_tolerance(expected_inr, tolerance_pct, tolerance_floor, tolerance_cap)
    paths = sorted(glob.glob(os.path.join(intermediate_dir, "*.beancount")))
    entries_by_path = {p: _load_transactions(p) for p in paths}
    candidates = find_candidates(entries_by_path, expected_inr, "INR", due_date, window_days, tolerance)
    if len(candidates) != 1:
        return None

    path, deposit_entry = candidates[0]
    entries = entries_by_path[path]

    if is_usd:
        completed, residual = clear_usd_ar(ar_account, invoiced_amount, invoice_rate, deposit_entry)
    else:
        completed, residual = clear_domestic_ar(ar_account, invoiced_amount, deposit_entry)

    new_entries = [completed if e is deposit_entry else e for e in entries]
    _write_entries(path, new_entries)
    return path, residual
