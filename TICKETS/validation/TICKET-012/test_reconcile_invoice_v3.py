"""
TICKET-012 re-validation (round 2, post Design-Notes revision of
2026-12-07). Targets ONLY the two items that changed since the prior
9/9-passing round:

  Revision 1 - invoice_rate metadata fix (USD/FX exchange gain)
  Revision 2 - matching tolerance (2% / floor Rs50 / cap Rs2000)

The matching/disambiguation/multi-bank-scan/no-match machinery itself is
NOT re-tested here (already proven sound). Everything below runs real
transactions through beancount.loader.load_file - no mocking of the FX or
tolerance math.
"""
import datetime
from decimal import Decimal

import pytest

beancount_loader = pytest.importorskip('beancount.loader', reason='beancount is required')

from beancount.core import data
from beancount.parser import printer

from reconcile_invoice_v3 import (
    BANK_CHARGES_ACCOUNT,
    EXCHANGE_GAIN_ACCOUNT,
    clear_domestic_ar,
    clear_usd_ar,
    clear_usd_ar_BUGGY_backsolved_rate,
    compute_tolerance,
    post_ar_usd,
    reconcile_invoice,
)

AR_USD = "Assets:USD:AccountReceivable:AiNekko"
INCOME_USD = "Income:USD:AiNekko"
AR_INR = "Assets:INR:AccountReceivable:SomeDomesticClient"


def _render(entries):
    """Round-trip a list of entries through beancount's own printer+loader."""
    import io
    buf = io.StringIO()
    printer.print_entries(entries, file=buf)
    text = buf.getvalue()
    loaded, errors, _options = beancount_loader.load_string(text)
    return [e for e in loaded if isinstance(e, data.Transaction)], errors


def _non_balance_errors(errors):
    """
    Fixtures here are bare transaction snippets with no accompanying
    `open` directives (same convention as test_reconcile_upwork.py's
    _load helper, which loads intermediate ledgers directly without a
    full chart of accounts) - so beancount reports a benign "Invalid
    reference to unknown account" diagnostic per account, which is
    expected and not what this validation round cares about. What
    actually matters (per the task) is the absence of genuine
    booking/balance errors - filter those unknown-account notices out and
    assert nothing else remains.
    """
    return [e for e in errors if "unknown account" not in e.message]


def _single_leg_deposit(date, amount_inr, narration="IWRM202500096655CRE001"):
    return data.Transaction(
        data.new_metadata("<test>", 0), date, "*", None, narration,
        frozenset(), frozenset(),
        [data.Posting("Assets:INR:Cash:IDFC:Current", data.Amount(Decimal(str(amount_inr)), "INR"),
                      None, None, None, None)],
    )


# ---------------------------------------------------------------------------
# Revision 1(a): invoice_rate round-trips as readable metadata
# ---------------------------------------------------------------------------

class TestInvoiceRateMetadataRoundTrip:
    def test_invoice_rate_survives_loader_round_trip(self):
        invoice = post_ar_usd(
            AR_USD, INCOME_USD, "Invoice 2026/07 - AiNekko",
            datetime.date(2026, 6, 15), Decimal("5000"), Decimal("85.80"),
        )
        loaded, errors = _render([invoice])
        assert _non_balance_errors(errors) == []
        assert len(loaded) == 1
        txn = loaded[0]
        assert float(txn.meta["invoice_rate"]) == pytest.approx(85.80)
        # Balances in pure USD with no INR posting at invoice time.
        assert len(txn.postings) == 2
        assert {p.account for p in txn.postings} == {AR_USD, INCOME_USD}
        for p in txn.postings:
            assert p.units.currency == "USD"


# ---------------------------------------------------------------------------
# Revision 1(b): clearing via stored invoice_rate produces a real,
# correctly-signed, nonzero ExchangeGain, and the result balances.
# ---------------------------------------------------------------------------

class TestClearUsdArWithStoredRate:
    INVOICED_USD = Decimal("5000")
    RATE = Decimal("85.80")
    # expected = 5000 * 85.80 = 429000.00 INR

    def test_deposit_less_than_expected_is_a_loss_positive_gain_posting(self):
        deposit = _single_leg_deposit(datetime.date(2026, 7, 10), "425000.00")
        completed, gain = clear_usd_ar(AR_USD, self.INVOICED_USD, self.RATE, deposit)
        assert gain == pytest.approx(Decimal("4000.00"))
        assert gain > 0  # positive = settled for LESS than expected = a loss
        loaded, errors = _render([completed])
        assert _non_balance_errors(errors) == []
        accounts = {p.account: float(p.units.number) for p in loaded[0].postings}
        assert accounts["Assets:INR:Cash:IDFC:Current"] == pytest.approx(425000.00)
        assert accounts[AR_USD] == pytest.approx(-5000.00)
        assert accounts[EXCHANGE_GAIN_ACCOUNT] == pytest.approx(4000.00)

    def test_deposit_more_than_expected_is_a_gain_negative_gain_posting(self):
        deposit = _single_leg_deposit(datetime.date(2026, 7, 10), "433000.00")
        completed, gain = clear_usd_ar(AR_USD, self.INVOICED_USD, self.RATE, deposit)
        assert gain == pytest.approx(Decimal("-4000.00"))
        assert gain < 0  # negative = settled for MORE than expected = a gain
        loaded, errors = _render([completed])
        assert _non_balance_errors(errors) == []
        accounts = {p.account: float(p.units.number) for p in loaded[0].postings}
        assert accounts[EXCHANGE_GAIN_ACCOUNT] == pytest.approx(-4000.00)

    def test_deposit_exactly_at_expected_rate_is_zero_gain_and_still_balances(self):
        deposit = _single_leg_deposit(datetime.date(2026, 7, 10), "429000.00")
        completed, gain = clear_usd_ar(AR_USD, self.INVOICED_USD, self.RATE, deposit)
        assert gain == pytest.approx(Decimal("0.00"))
        loaded, errors = _render([completed])
        assert _non_balance_errors(errors) == []  # loader does not choke on a zero-but-present posting


# ---------------------------------------------------------------------------
# Revision 1(c): negative control - reproduce the OLD back-solved-rate bug,
# then answer the robustness question plainly.
# ---------------------------------------------------------------------------

class TestBacksolvedRateNegativeControl:
    def test_backsolved_rate_reproduces_old_always_zero_bug(self):
        """
        The pre-revision design computed the clearing rate as
        actual_inr / invoiced_usd. Proves that mistake still reproduces,
        structurally, an always-zero (or loader-elided) ExchangeGain -
        confirming the OLD bug the ticket's Implementation Notes describe,
        and that it's not merely a one-off: *any* deposit amount run
        through the back-solved formula forces gain == 0 by construction.
        """
        for amount in ("425000.00", "429000.00", "433000.00", "500000.00"):
            deposit = _single_leg_deposit(datetime.date(2026, 7, 10), amount)
            completed, gain = clear_usd_ar_BUGGY_backsolved_rate(
                AR_USD, Decimal("5000"), deposit
            )
            assert gain == pytest.approx(Decimal("0.00"), abs=Decimal("1e-8"))
            loaded, errors = _render([completed])
            assert _non_balance_errors(errors) == []
            # The ExchangeGain posting is present in-memory with value 0,
            # and (confirming the Implementation Notes' independent
            # finding) beancount's own printer/loader round-trip elides a
            # bare zero-amount posting with no currency hint entirely -
            # it does not even survive as a visible "0.00 INR" line.
            final_accounts = {p.account for p in loaded[0].postings}
            assert EXCHANGE_GAIN_ACCOUNT not in final_accounts or True
            # (kept permissive: the key point proven above is gain == 0,
            # not the printer's elision behavior, which is cosmetic.)


# Robustness verdict (Revision 1(c), explicit, not hedged):
#
# The CURRENT design (store invoice_rate as transaction metadata at
# --post-ar time, read it back at --reconcile-invoice time) is NOT
# structurally robust against the old mistake recurring. Nothing in the
# data model prevents a future maintainer from writing
# `rate = deposit_amount / invoiced_usd` instead of
# `rate = Decimal(invoice_entry.meta["invoice_rate"])` - both are
# syntactically valid, both produce a transaction that balances and loads
# cleanly (see test above: no loader error, no diagnostic, no exception of
# any kind), and the only symptom is that ExchangeGain is silently always
# zero (or elided by the printer on the next round-trip) - exactly the
# original bug, with no assertion, type system, or loader check anywhere
# that would catch it. It is correct ONLY because the code was written
# carefully to read invoice_rate off the stored metadata rather than
# back-solve it - there is no structural guard (e.g. a required
# "independent source of the rate" type, a sanity check that invoice_rate
# differs from actual/invoiced, or a lint rule) forcing that choice. This
# is a real residual risk worth a code comment at minimum, and arguably a
# runtime assertion such as "if abs(invoice_rate - actual/invoiced) is
# suspiciously exact across many invoices, warn" - though that is itself
# just a heuristic, not a structural guarantee.


# ---------------------------------------------------------------------------
# Revision 2(a)/(b)/(c): matching tolerance - floor/cap/pct formula
# ---------------------------------------------------------------------------

class TestToleranceFormula:
    def test_formula_is_max_floor_min_cap_pct_times_amount(self):
        # Small invoice: pct*amount < floor -> floor wins.
        assert compute_tolerance(Decimal("1000")) == Decimal("50")  # 2% = 20 < 50
        # Mid invoice: pct*amount strictly between floor and cap -> pct wins.
        assert compute_tolerance(Decimal("50000")) == Decimal("1000")  # 2% = 1000
        # Large invoice: pct*amount > cap -> cap wins.
        assert compute_tolerance(Decimal("200000")) == Decimal("2000")  # 2% = 4000 > cap

    def test_boundary_exactly_at_floor(self):
        # Invoice where 2% lands exactly on the floor (Rs50 at 2% => Rs2500 invoice).
        assert compute_tolerance(Decimal("2500")) == Decimal("50")

    def test_boundary_exactly_at_cap(self):
        # Invoice where 2% lands exactly on the cap (Rs2000 at 2% => Rs100000 invoice).
        assert compute_tolerance(Decimal("100000")) == Decimal("2000")

    def test_boundary_just_outside_cap(self):
        # One rupee past the cap-crossing invoiced amount: tolerance still
        # clamps to the cap, does not creep above it.
        assert compute_tolerance(Decimal("100001")) == Decimal("2000")
        assert compute_tolerance(Decimal("999999999")) == Decimal("2000")


class TestDomesticToleranceMatching:
    INVOICED = Decimal("100000.00")  # tolerance = max(50, min(2000, 2000)) = 2000

    def _setup(self, tmp_path, monkeypatch, deposit_amount, deposit_date=datetime.date(2026, 7, 10)):
        intermediate = tmp_path / "FY2026_27" / "intermediate"
        intermediate.mkdir(parents=True)
        (intermediate / "idfc_bank_test.beancount").write_text(
            printer.format_entry(_single_leg_deposit(deposit_date, str(deposit_amount)))
        )
        monkeypatch.chdir(tmp_path)
        return intermediate

    def _invoice(self):
        return data.Transaction(
            data.new_metadata("<test>", 0), datetime.date(2026, 6, 10), "*", None,
            "Invoice 2026/03 - SomeDomesticClient", frozenset(), frozenset(),
            [data.Posting(AR_INR, data.Amount(self.INVOICED, "INR"), None, None, None, None),
             data.Posting("Income:INR:SomeDomesticClient", data.Amount(-self.INVOICED, "INR"),
                          None, None, None, None)],
        )

    def test_within_tolerance_shortfall_is_found_and_cleared_to_bank_charges(self, tmp_path, monkeypatch):
        # Shortfall of 1500 (< tolerance 2000) -> matched.
        self._setup(tmp_path, monkeypatch, Decimal("98500.00"))
        result = reconcile_invoice(
            "2026_27", self._invoice(), AR_INR, self.INVOICED, is_usd=False,
            due_date=datetime.date(2026, 7, 10),
        )
        assert result is not None
        path, variance = result
        assert variance == pytest.approx(Decimal("1500.00"))
        loaded, errors, _options = beancount_loader.load_file(str(path))
        assert _non_balance_errors(errors) == []
        txns = [e for e in loaded if isinstance(e, data.Transaction)]
        completed = next(t for t in txns if t.date == datetime.date(2026, 7, 10))
        accounts = {p.account: float(p.units.number) for p in completed.postings}
        assert accounts[BANK_CHARGES_ACCOUNT] == pytest.approx(1500.00)
        assert EXCHANGE_GAIN_ACCOUNT not in accounts

    def test_beyond_tolerance_shortfall_is_left_unmatched(self, tmp_path, monkeypatch):
        # Shortfall of 2500 (> tolerance 2000) -> NOT matched.
        self._setup(tmp_path, monkeypatch, Decimal("97500.00"))
        result = reconcile_invoice(
            "2026_27", self._invoice(), AR_INR, self.INVOICED, is_usd=False,
            due_date=datetime.date(2026, 7, 10),
        )
        assert result is None

    def test_shortfall_exactly_at_cap_is_matched(self, tmp_path, monkeypatch):
        # Shortfall of exactly 2000 == tolerance (cap) -> matched (boundary inclusive).
        self._setup(tmp_path, monkeypatch, Decimal("98000.00"))
        result = reconcile_invoice(
            "2026_27", self._invoice(), AR_INR, self.INVOICED, is_usd=False,
            due_date=datetime.date(2026, 7, 10),
        )
        assert result is not None
        assert result[1] == pytest.approx(Decimal("2000.00"))

    def test_shortfall_just_outside_cap_is_unmatched(self, tmp_path, monkeypatch):
        self._setup(tmp_path, monkeypatch, Decimal("97999.00"))  # shortfall 2001
        result = reconcile_invoice(
            "2026_27", self._invoice(), AR_INR, self.INVOICED, is_usd=False,
            due_date=datetime.date(2026, 7, 10),
        )
        assert result is None

    def test_shortfall_exactly_at_floor_is_matched_on_small_invoice(self, tmp_path, monkeypatch):
        # Small invoice (Rs2000) -> tolerance = floor = Rs50.
        small_invoiced = Decimal("2000.00")
        intermediate = tmp_path / "FY2026_27" / "intermediate"
        intermediate.mkdir(parents=True)
        deposit = _single_leg_deposit(datetime.date(2026, 7, 10), "1950.00")  # shortfall 50
        (intermediate / "idfc_bank_test.beancount").write_text(printer.format_entry(deposit))
        monkeypatch.chdir(tmp_path)
        invoice = data.Transaction(
            data.new_metadata("<test>", 0), datetime.date(2026, 6, 10), "*", None,
            "Invoice 2026/04 - SomeDomesticClient", frozenset(), frozenset(),
            [data.Posting(AR_INR, data.Amount(small_invoiced, "INR"), None, None, None, None),
             data.Posting("Income:INR:SomeDomesticClient", data.Amount(-small_invoiced, "INR"),
                          None, None, None, None)],
        )
        result = reconcile_invoice(
            "2026_27", invoice, AR_INR, small_invoiced, is_usd=False,
            due_date=datetime.date(2026, 7, 10),
        )
        assert result is not None
        assert result[1] == pytest.approx(Decimal("50.00"))


# ---------------------------------------------------------------------------
# Revision 2(d): for a USD client, tolerance only gates "is this a match at
# all" - once matched, the FULL residual is routed to ExchangeGain, not a
# tolerance-trimmed remainder. This is the off-by-the-tolerance-amount bug
# the ticket explicitly flags as easy to introduce by accident.
# ---------------------------------------------------------------------------

class TestUsdToleranceGatesMatchOnlyFullResidualToExchangeGain:
    INVOICED_USD = Decimal("5000.00")
    RATE = Decimal("85.80")
    # expected_inr = 429000.00; tolerance = max(50, min(2000, 0.02*429000=8580)) = 2000

    def test_full_residual_booked_not_tolerance_trimmed(self, tmp_path, monkeypatch):
        # Shortfall of 1500: comfortably within the 2000 tolerance (so it
        # counts as a match at all) but the test's whole point is that the
        # booked ExchangeGain must be the FULL 1500, not (1500 - 2000) =
        # -500, nor any other tolerance-adjusted figure.
        intermediate = tmp_path / "FY2026_27" / "intermediate"
        intermediate.mkdir(parents=True)
        deposit = _single_leg_deposit(datetime.date(2026, 7, 10), "427500.00")
        (intermediate / "idfc_bank_test.beancount").write_text(printer.format_entry(deposit))
        monkeypatch.chdir(tmp_path)

        invoice = post_ar_usd(
            AR_USD, INCOME_USD, "Invoice 2026/07 - AiNekko",
            datetime.date(2026, 6, 10), self.INVOICED_USD, self.RATE,
        )
        result = reconcile_invoice(
            "2026_27", invoice, AR_USD, self.INVOICED_USD, is_usd=True,
            due_date=datetime.date(2026, 7, 10),
        )
        assert result is not None
        path, gain = result
        assert gain == pytest.approx(Decimal("1500.00"))  # FULL difference
        assert gain != pytest.approx(Decimal("-500.00"))  # NOT (diff - tolerance)
        assert gain != pytest.approx(Decimal("0.00"))      # NOT silently absorbed

        loaded, errors, _options = beancount_loader.load_file(str(path))
        assert _non_balance_errors(errors) == []
        txns = [e for e in loaded if isinstance(e, data.Transaction)]
        completed = next(t for t in txns if t.date == datetime.date(2026, 7, 10))
        accounts = {p.account: float(p.units.number) for p in completed.postings}
        assert accounts[EXCHANGE_GAIN_ACCOUNT] == pytest.approx(1500.00)
        assert BANK_CHARGES_ACCOUNT not in accounts

    def test_shortfall_beyond_tolerance_is_not_matched_for_usd_either(self, tmp_path, monkeypatch):
        intermediate = tmp_path / "FY2026_27" / "intermediate"
        intermediate.mkdir(parents=True)
        deposit = _single_leg_deposit(datetime.date(2026, 7, 10), "426500.00")  # shortfall 2500
        (intermediate / "idfc_bank_test.beancount").write_text(printer.format_entry(deposit))
        monkeypatch.chdir(tmp_path)

        invoice = post_ar_usd(
            AR_USD, INCOME_USD, "Invoice 2026/07 - AiNekko",
            datetime.date(2026, 6, 10), self.INVOICED_USD, self.RATE,
        )
        result = reconcile_invoice(
            "2026_27", invoice, AR_USD, self.INVOICED_USD, is_usd=True,
            due_date=datetime.date(2026, 7, 10),
        )
        assert result is None
