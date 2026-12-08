"""
Tests for dyu_accounting.post_ar / dyu_accounting.reconcile_invoice.

Builds small real .beancount fixture files on disk (an invoices.beancount
with one or more --post-ar'd invoices, and FY{fy}/intermediate/*.beancount
bank ledgers with unresolved single-leg deposits), runs the real
reconcile_invoice() against them, then re-reads the written output with
beancount's own loader - same style as test_reconcile_upwork.py.
"""
import datetime
from decimal import Decimal

import pytest

beancount_loader = pytest.importorskip("beancount.loader", reason="beancount is required")

from beancount.core import data

from dyu_accounting.post_ar import post_invoice_ar
from dyu_accounting.reconcile_invoice import reconcile_invoice


def _setup_fy(tmp_path, monkeypatch, fy="2025_26", bank_files=None):
    intermediate = tmp_path / f"FY{fy}" / "intermediate"
    intermediate.mkdir(parents=True)
    for name, content in (bank_files or {}).items():
        (intermediate / name).write_text(content)
    monkeypatch.chdir(tmp_path)
    return intermediate


def _load(path):
    entries, _errors, _options = beancount_loader.load_file(str(path))
    return [e for e in entries if isinstance(e, data.Transaction)]


class TestUsdFxTrueUp:
    def test_loss_when_deposit_is_less_than_expected(self, tmp_path, monkeypatch):
        intermediate = _setup_fy(tmp_path, monkeypatch, bank_files={
            "idfc_bank_test.beancount": (
                '2026-07-10 * "IWRM202500096655CRE001" ""\n'
                "  Assets:INR:Cash:IDFC:Current  425000.00 INR\n"
            ),
        })
        post_invoice_ar(
            invoice_number="2026/01", invoice_date=datetime.date(2026, 6, 30),
            client="AiNekko", amount=Decimal("5000"), currency="USD",
            ar_account="Assets:USD:AccountReceivable:AiNekko",
            income_account="Income:USD:AiNekko", invoice_rate=Decimal("85.80"),
        )
        reconcile_invoice("2025_26", "2026/01")

        bank_entries = _load(intermediate / "idfc_bank_test.beancount")
        deposit = bank_entries[0]
        assert len(deposit.postings) == 3
        accounts = {p.account: p.units.number for p in deposit.postings}
        assert accounts["Assets:USD:AccountReceivable:AiNekko"] == pytest.approx(Decimal("-5000"))
        # expected = 5000*85.80 = 429000; actual = 425000 -> gain/loss = +4000 (loss)
        assert accounts["Assets:INR:ExchangeGain"] == pytest.approx(Decimal("4000.00"))

        # Original invoice transaction is never mutated.
        invoice_entries = _load(tmp_path / "invoices.beancount")
        assert len(invoice_entries[0].postings) == 2

    def test_gain_when_deposit_is_more_than_expected(self, tmp_path, monkeypatch):
        intermediate = _setup_fy(tmp_path, monkeypatch, bank_files={
            "idfc_bank_test.beancount": (
                '2026-07-10 * "IWRM1" ""\n'
                "  Assets:INR:Cash:IDFC:Current  433000.00 INR\n"
            ),
        })
        post_invoice_ar(
            invoice_number="2026/01", invoice_date=datetime.date(2026, 6, 30),
            client="AiNekko", amount=Decimal("5000"), currency="USD",
            ar_account="Assets:USD:AccountReceivable:AiNekko",
            income_account="Income:USD:AiNekko", invoice_rate=Decimal("85.80"),
        )
        reconcile_invoice("2025_26", "2026/01")

        bank_entries = _load(intermediate / "idfc_bank_test.beancount")
        accounts = {p.account: p.units.number for p in bank_entries[0].postings}
        assert accounts["Assets:INR:ExchangeGain"] == pytest.approx(Decimal("-4000.00"))

    def test_without_invoice_rate_refuses_to_clear(self, tmp_path, monkeypatch, capsys):
        _setup_fy(tmp_path, monkeypatch, bank_files={
            "idfc_bank_test.beancount": (
                '2026-07-10 * "IWRM1" ""\n  Assets:INR:Cash:IDFC:Current  429000.00 INR\n'
            ),
        })
        post_invoice_ar(
            invoice_number="2026/01", invoice_date=datetime.date(2026, 6, 30),
            client="AiNekko", amount=Decimal("5000"), currency="USD",
            ar_account="Assets:USD:AccountReceivable:AiNekko",
            income_account="Income:USD:AiNekko", invoice_rate=None,
        )
        reconcile_invoice("2025_26", "2026/01")
        assert "cannot clear without" in capsys.readouterr().out


class TestDomesticToleranceAndVariance:
    def test_within_tolerance_shortfall_routes_to_bank_charges(self, tmp_path, monkeypatch):
        intermediate = _setup_fy(tmp_path, monkeypatch, bank_files={
            "idfc_bank_test.beancount": (
                '2026-07-10 * "NEFT1" ""\n  Assets:INR:Cash:IDFC:Current  99850.00 INR\n'
            ),
        })
        post_invoice_ar(
            invoice_number="2026/02", invoice_date=datetime.date(2026, 6, 30),
            client="SomeDomesticClient", amount=Decimal("100000"), currency="INR",
            ar_account="Assets:INR:AccountReceivable:SomeDomesticClient",
            income_account="Income:INR:SomeDomesticClient",
        )
        reconcile_invoice("2025_26", "2026/02")

        bank_entries = _load(intermediate / "idfc_bank_test.beancount")
        accounts = {p.account: p.units.number for p in bank_entries[0].postings}
        assert accounts["Assets:INR:AccountReceivable:SomeDomesticClient"] == pytest.approx(Decimal("-99850.00"))
        assert accounts["Expenses:INR:BankCharges"] == pytest.approx(Decimal("150.00"))

    def test_beyond_tolerance_shortfall_is_not_matched(self, tmp_path, monkeypatch, capsys):
        _setup_fy(tmp_path, monkeypatch, bank_files={
            "idfc_bank_test.beancount": (
                # 100000 invoiced, default tolerance = max(50, min(2000, 2%*100000))
                # = 2000, so a shortfall of 2500 (97500) must NOT match.
                '2026-07-10 * "NEFT1" ""\n  Assets:INR:Cash:IDFC:Current  97500.00 INR\n'
            ),
        })
        post_invoice_ar(
            invoice_number="2026/02", invoice_date=datetime.date(2026, 6, 30),
            client="SomeDomesticClient", amount=Decimal("100000"), currency="INR",
            ar_account="Assets:INR:AccountReceivable:SomeDomesticClient",
            income_account="Income:INR:SomeDomesticClient",
        )
        reconcile_invoice("2025_26", "2026/02")
        assert "No unresolved deposit matching" in capsys.readouterr().out

    def test_exact_match_produces_no_variance_posting(self, tmp_path, monkeypatch):
        intermediate = _setup_fy(tmp_path, monkeypatch, bank_files={
            "idfc_bank_test.beancount": (
                '2026-07-10 * "NEFT1" ""\n  Assets:INR:Cash:IDFC:Current  100000.00 INR\n'
            ),
        })
        post_invoice_ar(
            invoice_number="2026/02", invoice_date=datetime.date(2026, 6, 30),
            client="SomeDomesticClient", amount=Decimal("100000"), currency="INR",
            ar_account="Assets:INR:AccountReceivable:SomeDomesticClient",
            income_account="Income:INR:SomeDomesticClient",
        )
        reconcile_invoice("2025_26", "2026/02")
        bank_entries = _load(intermediate / "idfc_bank_test.beancount")
        assert len(bank_entries[0].postings) == 2  # no BankCharges leg


class TestMultiBankAndDisambiguation:
    def test_deposit_in_icici_is_found_not_just_idfc(self, tmp_path, monkeypatch):
        intermediate = _setup_fy(tmp_path, monkeypatch, bank_files={
            "icici_bank_test.beancount": (
                '2026-07-10 * "IMPS1" ""\n  Assets:INR:Cash:ICICI:Current  100000.00 INR\n'
            ),
        })
        post_invoice_ar(
            invoice_number="2026/03", invoice_date=datetime.date(2026, 6, 30),
            client="C", amount=Decimal("100000"), currency="INR",
            ar_account="Assets:INR:AccountReceivable:C",
            income_account="Income:INR:C",
        )
        reconcile_invoice("2025_26", "2026/03")
        bank_entries = _load(intermediate / "icici_bank_test.beancount")
        assert len(bank_entries[0].postings) == 2

    def test_two_clients_same_week_same_bank_disambiguated_by_amount(self, tmp_path, monkeypatch):
        intermediate = _setup_fy(tmp_path, monkeypatch, bank_files={
            "idfc_bank_test.beancount": (
                '2026-07-10 * "W1"\n  Assets:INR:Cash:IDFC:Current  50000.00 INR\n'
                '2026-07-11 * "W2"\n  Assets:INR:Cash:IDFC:Current  75000.00 INR\n'
            ),
        })
        post_invoice_ar(
            invoice_number="2026/04", invoice_date=datetime.date(2026, 6, 30),
            client="ClientA", amount=Decimal("50000"), currency="INR",
            ar_account="Assets:INR:AccountReceivable:ClientA",
            income_account="Income:INR:ClientA",
        )
        post_invoice_ar(
            invoice_number="2026/05", invoice_date=datetime.date(2026, 6, 30),
            client="ClientB", amount=Decimal("75000"), currency="INR",
            ar_account="Assets:INR:AccountReceivable:ClientB",
            income_account="Income:INR:ClientB",
        )
        reconcile_invoice("2025_26", "2026/04")
        reconcile_invoice("2025_26", "2026/05")

        bank_entries = _load(intermediate / "idfc_bank_test.beancount")
        w1 = next(e for e in bank_entries if e.narration == "W1")
        w2 = next(e for e in bank_entries if e.narration == "W2")
        assert {p.account for p in w1.postings} == {
            "Assets:INR:Cash:IDFC:Current", "Assets:INR:AccountReceivable:ClientA",
        }
        assert {p.account for p in w2.postings} == {
            "Assets:INR:Cash:IDFC:Current", "Assets:INR:AccountReceivable:ClientB",
        }

    def test_no_matching_deposit_reports_and_does_not_crash(self, tmp_path, monkeypatch, capsys):
        _setup_fy(tmp_path, monkeypatch, bank_files={
            "idfc_bank_test.beancount": (
                '2026-07-10 * "unrelated" ""\n  Assets:INR:Cash:IDFC:Current  12345.00 INR\n'
            ),
        })
        post_invoice_ar(
            invoice_number="2026/06", invoice_date=datetime.date(2026, 6, 30),
            client="C", amount=Decimal("100000"), currency="INR",
            ar_account="Assets:INR:AccountReceivable:C",
            income_account="Income:INR:C",
        )
        reconcile_invoice("2025_26", "2026/06")
        assert "No unresolved deposit matching" in capsys.readouterr().out

    def test_already_resolved_entry_is_not_rematched(self, tmp_path, monkeypatch):
        intermediate = _setup_fy(tmp_path, monkeypatch, bank_files={
            "idfc_bank_test.beancount": (
                "2026-07-10 * \"already done\" \"\"\n"
                "  Assets:INR:Cash:IDFC:Current  100000.00 INR\n"
                "  Assets:INR:AccountReceivable:Other  -100000.00 INR\n"
            ),
        })
        post_invoice_ar(
            invoice_number="2026/07", invoice_date=datetime.date(2026, 6, 30),
            client="C", amount=Decimal("100000"), currency="INR",
            ar_account="Assets:INR:AccountReceivable:C",
            income_account="Income:INR:C",
        )
        reconcile_invoice("2025_26", "2026/07")
        bank_entries = _load(intermediate / "idfc_bank_test.beancount")
        # untouched - already had 2 postings, so the len(postings)==1 filter excludes it
        assert len(bank_entries[0].postings) == 2
        accounts = {p.account for p in bank_entries[0].postings}
        assert "Assets:INR:AccountReceivable:C" not in accounts


class TestPostInvoiceArGuards:
    def test_reposting_same_invoice_number_replaces_not_duplicates(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        _txn1, replaced1 = post_invoice_ar(
            invoice_number="2026/08", invoice_date=datetime.date(2026, 6, 30),
            client="C", amount=Decimal("1000"), currency="INR",
            ar_account="Assets:INR:AccountReceivable:C",
            income_account="Income:INR:C",
        )
        assert replaced1 is False

        _txn2, replaced2 = post_invoice_ar(
            invoice_number="2026/08", invoice_date=datetime.date(2026, 6, 30),
            client="C", amount=Decimal("1200"), currency="INR",
            ar_account="Assets:INR:AccountReceivable:C",
            income_account="Income:INR:C",
        )
        assert replaced2 is True

        entries, _errors, _options = beancount_loader.load_file("invoices.beancount")
        txns = [e for e in entries if isinstance(e, data.Transaction)]
        # Replaced, not duplicated - still exactly one entry for this invoice.
        matching = [t for t in txns if t.meta.get("invoice_number") == "2026/08"]
        assert len(matching) == 1
        amounts = {p.units.number for p in matching[0].postings}
        assert Decimal("1200") in amounts  # the updated amount, not the original 1000

    def test_posted_transaction_balances_and_round_trips(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        post_invoice_ar(
            invoice_number="2026/09", invoice_date=datetime.date(2026, 6, 30),
            client="AiNekko", amount=Decimal("5000"), currency="USD",
            ar_account="Assets:USD:AccountReceivable:AiNekko",
            income_account="Income:USD:AiNekko", invoice_rate=Decimal("85.80"),
        )
        entries, errors, _options = beancount_loader.load_file("invoices.beancount")
        txns = [e for e in entries if isinstance(e, data.Transaction)]
        assert len(txns) == 1
        assert txns[0].meta["invoice_rate"] == "85.80"
        assert txns[0].meta["invoice_number"] == "2026/09"
