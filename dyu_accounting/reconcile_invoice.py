"""
Clear one invoice's AR posting (from invoices.beancount, see post_ar.py)
against its matching bank deposit, once the client actually pays.

This generalizes dyu_accounting/reconcile_upwork.py's pattern: every bank
importer (IDFC.py, ICICIBank.py, ...) only ever emits a single unbalanced
posting per statement row, so an incoming deposit - whatever its
real-world cause - needs a human or a reconciliation step to complete its
second leg. reconcile_upwork.py does this for one specific source
(Upwork withdrawals), matched by an already-known date, with a
provisional-vs-actual exchange-gain true-up. An invoice's amount is known
exactly up front (unlike Upwork's forex uncertainty); what's unknown is
when and into which bank the client will actually pay - so this module
inverts the matching priority: search a date window by amount (within a
tolerance band, not requiring an exact match, to allow for bank fees),
across every bank's intermediate ledger for the FY, not a single named
source.
"""
import datetime
import glob
import os
from decimal import Decimal
from typing import Optional

from beancount.core import data

from dyu_accounting.reconcile_account import _load_transactions, _write_entries

EXCHANGE_GAIN_ACCOUNT = "Assets:INR:ExchangeGain"
BANK_CHARGES_ACCOUNT = "Expenses:INR:BankCharges"

# Default matching tolerance: max(floor, min(cap, pct * invoiced_amount)).
# Covers typical wire/bank-transfer charges without opening the match
# window wide enough to plausibly cross-match a different client's
# similarly-sized invoice - the per-client dedicated AR account is the
# primary disambiguator; this only decides match/no-match, not where the
# residual is booked. Override per client via defaults.yaml.
DEFAULT_TOLERANCE_PCT = Decimal("0.02")
DEFAULT_TOLERANCE_FLOOR = Decimal("50")
DEFAULT_TOLERANCE_CAP = Decimal("2000")
DEFAULT_WINDOW_DAYS = 30  # NET 30 default terms


def _tolerance(expected_amount, pct=None, floor=None, cap=None):
    pct = Decimal(str(pct)) if pct is not None else DEFAULT_TOLERANCE_PCT
    floor = Decimal(str(floor)) if floor is not None else DEFAULT_TOLERANCE_FLOOR
    cap = Decimal(str(cap)) if cap is not None else DEFAULT_TOLERANCE_CAP
    return max(floor, min(cap, pct * expected_amount))


def _find_invoice(invoices_path, invoice_number):
    for e in _load_transactions(invoices_path):
        if e.meta.get("invoice_number") == invoice_number:
            return e
    return None


def _ar_posting(invoice_txn):
    # The AR leg is the positive-amount (Dr) posting; Cr-income is always
    # the negative one (see post_ar.py: amount / -amount).
    for p in invoice_txn.postings:
        if p.units.number > 0:
            return p
    return None


def reconcile_invoice(
    fy: str,
    invoice_number: str,
    invoices_path: str = "invoices.beancount",
    window_days: int = DEFAULT_WINDOW_DAYS,
    tolerance_pct: Optional[Decimal] = None,
    tolerance_floor: Optional[Decimal] = None,
    tolerance_cap: Optional[Decimal] = None,
) -> None:
    if not os.path.isfile(invoices_path):
        print(f"No {invoices_path} found - nothing to reconcile.")
        return

    invoice_txn = _find_invoice(invoices_path, invoice_number)
    if invoice_txn is None:
        print(f"No invoice {invoice_number} found in {invoices_path}.")
        return

    ar_posting = _ar_posting(invoice_txn)
    if ar_posting is None:
        print(f"Invoice {invoice_number} has no AR posting to clear - nothing to do.")
        return

    ar_account = ar_posting.account
    invoiced_amount = ar_posting.units.number
    currency = ar_posting.units.currency
    invoice_rate_raw = invoice_txn.meta.get("invoice_rate")
    invoice_rate = Decimal(str(invoice_rate_raw)) if invoice_rate_raw else None

    if currency != "INR" and invoice_rate is None:
        print(
            f"Invoice {invoice_number} is denominated in {currency} but has no "
            "invoice_rate metadata - cannot clear without an independently-"
            "captured invoice-time FX rate (see TICKET-012 Design Notes)."
        )
        return

    expected_inr = invoiced_amount * invoice_rate if invoice_rate is not None else invoiced_amount
    if currency == "INR":
        tol = _tolerance(expected_inr, tolerance_pct, tolerance_floor, tolerance_cap)
    else:
        # The floor/cap in _tolerance() were sized for domestic bank-fee
        # shortfalls (a few hundred to a couple thousand rupees), not FX
        # market movement between invoice and settlement date, which
        # scales with invoice size, not a fixed rupee amount - a cap tight
        # enough for a bank-fee check would make it impossible to ever
        # find a real USD deposit once the rate has moved more than the
        # cap allows. Use percentage-only, uncapped, for non-INR clients.
        pct = Decimal(str(tolerance_pct)) if tolerance_pct is not None else DEFAULT_TOLERANCE_PCT
        tol = pct * expected_inr

    intermediate_dir = f"FY{fy}/intermediate"
    bank_paths = sorted(
        p
        for p in glob.glob(os.path.join(intermediate_dir, "*.beancount"))
        if os.path.basename(p) != "cash.beancount"
        and not os.path.basename(p).startswith(("account_", "upworks_"))
    )
    if not bank_paths:
        print(f"No bank intermediate ledgers found under {intermediate_dir}/")
        return

    window_start = invoice_txn.date - datetime.timedelta(days=window_days)
    window_end = invoice_txn.date + datetime.timedelta(days=window_days)

    entries_by_path = {p: _load_transactions(p) for p in bank_paths}
    candidates = []
    for path, entries in entries_by_path.items():
        for e in entries:
            if len(e.postings) != 1:
                continue
            posting = e.postings[0]
            if posting.units.currency != "INR" or posting.units.number <= 0:
                continue
            if not (window_start <= e.date <= window_end):
                continue
            if abs(posting.units.number - expected_inr) <= tol:
                candidates.append((path, e))

    if not candidates:
        print(
            f"No unresolved deposit matching invoice {invoice_number} "
            f"(expected ~{expected_inr} INR, tolerance {tol}) found in "
            f"{intermediate_dir}/ within {window_start} .. {window_end}."
        )
        return

    if len(candidates) > 1:
        candidates.sort(key=lambda pe: abs(pe[1].postings[0].units.number - expected_inr))
        print(
            f"Warning: {len(candidates)} candidate deposits matched invoice "
            f"{invoice_number}; using the closest amount match."
        )

    match_path, match_entry = candidates[0]
    actual_inr = match_entry.postings[0].units.number
    # Sign convention matches reconcile_upwork.py: positive = settled for
    # less than expected (a loss/shortfall), negative = a gain/overpayment.
    residual = expected_inr - actual_inr

    if currency == "INR":
        new_postings = list(match_entry.postings) + [
            data.Posting(ar_account, data.Amount(-actual_inr, "INR"), None, None, None, None),
        ]
        if residual != 0:
            new_postings.append(
                data.Posting(BANK_CHARGES_ACCOUNT, data.Amount(residual, "INR"), None, None, None, None)
            )
    else:
        new_postings = list(match_entry.postings) + [
            data.Posting(
                ar_account,
                data.Amount(-invoiced_amount, currency),
                None,
                data.Amount(invoice_rate, "INR"),
                None,
                None,
            ),
            data.Posting(EXCHANGE_GAIN_ACCOUNT, None, None, None, None, None),
        ]

    completed = match_entry._replace(postings=new_postings)
    entries_by_path[match_path] = [
        completed if e is match_entry else e for e in entries_by_path[match_path]
    ]
    _write_entries(match_path, entries_by_path[match_path])

    print(
        f"Reconciled invoice {invoice_number} ({ar_account}, "
        f"{invoiced_amount} {currency}) against deposit on {match_entry.date} "
        f"in {match_path} (actual {actual_inr} INR)."
    )
    if currency == "INR" and residual != 0:
        print(f"  Variance {abs(residual)} INR posted to {BANK_CHARGES_ACCOUNT}")
    elif currency != "INR":
        print(f"  {'Loss' if residual >= 0 else 'Gain'}: {abs(residual)} INR posted to {EXCHANGE_GAIN_ACCOUNT}")

    from dyu_accounting.guided_mode import generate_and_save_parent_ledger

    all_intermediate_paths = sorted(glob.glob(os.path.join(intermediate_dir, "*.beancount")))
    generate_and_save_parent_ledger(fy, all_intermediate_paths)
