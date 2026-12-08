"""
Tests for dyu_accounting.invoice.

Splits into two groups:
  - Invoice-number resolution logic (pure Python, no external tools) -
    the global/--incr counter model from TICKET-011's Design Notes.
  - End-to-end generation via the real pandoc/xelatex engine, skipped
    entirely if those binaries aren't on PATH (mirrors the Makefile's
    own `test`/`test-time` targets and their expected totals).
"""
import datetime
import os
import shutil
import subprocess

import pytest

from dyu_accounting.invoice import (
    resolve_invoice_number,
    generate_invoice,
    _add_client,
    _check_accounts_open,
    _parse_args,
    _post_ar_from_opts,
)

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "fixtures", "invoice")


class TestResolveInvoiceNumber:
    def test_first_run_initializes_without_incr(self, tmp_path):
        counter = tmp_path / "invoice.number"
        value = resolve_invoice_number(None, False, counter_path=str(counter), today=datetime.date(2026, 1, 1))
        assert value == "2026/01"
        assert counter.read_text().strip() == "2026/01"

    def test_first_run_initializes_with_incr_too(self, tmp_path):
        counter = tmp_path / "invoice.number"
        value = resolve_invoice_number(None, True, counter_path=str(counter), today=datetime.date(2026, 1, 1))
        assert value == "2026/01"

    def test_reuse_without_incr_leaves_file_untouched(self, tmp_path):
        counter = tmp_path / "invoice.number"
        counter.write_text("2026/05\n")
        before_mtime = counter.stat().st_mtime
        value = resolve_invoice_number(None, False, counter_path=str(counter), today=datetime.date(2026, 1, 1))
        assert value == "2026/05"
        assert counter.stat().st_mtime == before_mtime

    def test_incr_advances_by_one(self, tmp_path):
        counter = tmp_path / "invoice.number"
        counter.write_text("2026/05\n")
        value = resolve_invoice_number(None, True, counter_path=str(counter), today=datetime.date(2026, 1, 1))
        assert value == "2026/06"
        assert counter.read_text().strip() == "2026/06"

    def test_subsequent_no_incr_reuses_new_value(self, tmp_path):
        counter = tmp_path / "invoice.number"
        counter.write_text("2026/05\n")
        resolve_invoice_number(None, True, counter_path=str(counter), today=datetime.date(2026, 1, 1))
        value = resolve_invoice_number(None, False, counter_path=str(counter), today=datetime.date(2026, 1, 1))
        assert value == "2026/06"

    def test_explicit_number_overrides_and_does_not_touch_counter(self, tmp_path):
        counter = tmp_path / "invoice.number"
        value = resolve_invoice_number("2026/99", True, counter_path=str(counter), today=datetime.date(2026, 1, 1))
        assert value == "2026/99"
        assert not counter.exists()

    def test_year_rollover_resets_to_01(self, tmp_path):
        counter = tmp_path / "invoice.number"
        counter.write_text("2024/07\n")
        value = resolve_invoice_number(None, True, counter_path=str(counter), today=datetime.date(2026, 1, 1))
        assert value == "2026/01"

    def test_global_across_different_cwds(self, tmp_path, monkeypatch):
        counter = tmp_path / "invoice.number"
        dir_a = tmp_path / "customer_a"
        dir_b = tmp_path / "customer_b"
        dir_a.mkdir()
        dir_b.mkdir()

        monkeypatch.chdir(dir_a)
        value_a = resolve_invoice_number(None, False, counter_path=str(counter), today=datetime.date(2026, 1, 1))
        monkeypatch.chdir(dir_b)
        value_b = resolve_invoice_number(None, False, counter_path=str(counter), today=datetime.date(2026, 1, 1))
        assert value_a == value_b == "2026/01"


_PANDOC_AVAILABLE = shutil.which("pandoc") and shutil.which("xelatex")


@pytest.mark.skipif(not _PANDOC_AVAILABLE, reason="pandoc/xelatex not installed")
class TestGenerateInvoiceEndToEnd:
    def test_full_invoice_matches_expected_totals(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        generate_invoice([
            "--time", os.path.join(FIXTURES_DIR, "test_timesheet.csv"),
            "--materials", os.path.join(FIXTURES_DIR, "test_materials.csv"),
            "--deductions", os.path.join(FIXTURES_DIR, "test_deductions.csv"),
            "--date", "2026-06-30",
            "--duedate", "2026-07-30",
            "--number", "2026/01",
        ])
        pdf = tmp_path / "test_timesheet.pdf"
        assert pdf.is_file() and pdf.stat().st_size > 0
        text = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True, check=True).stdout
        # Verified correct totals (see TICKET-011 Implementation Notes - the
        # Makefile's own test-target comment was stale: 160.111 hours, not
        # an even 160, giving $9,607.00/$9,749.50, not $9,600/$9,742.50).
        assert "9,607.00" in text
        assert "292.50" in text
        assert "150.00" in text
        assert "9,749.50" in text

    def test_time_only_invoice(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        generate_invoice([
            "--time", os.path.join(FIXTURES_DIR, "test_timesheet.csv"),
            "--date", "2026-06-30",
            "--number", "2026/01",
        ])
        pdf = tmp_path / "test_timesheet.pdf"
        assert pdf.is_file() and pdf.stat().st_size > 0

    def test_md_only_then_pdf_only(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        generate_invoice([
            "--time", os.path.join(FIXTURES_DIR, "test_timesheet.csv"),
            "--date", "2026-06-30",
            "--number", "2026/01",
            "--md-only",
        ])
        md = tmp_path / "test_timesheet.md"
        pdf = tmp_path / "test_timesheet.pdf"
        assert md.is_file()
        assert not pdf.exists()

        generate_invoice([
            "--time", os.path.join(FIXTURES_DIR, "test_timesheet.csv"),
            "--pdf-only",
        ])
        assert pdf.is_file() and pdf.stat().st_size > 0


class TestAddClient:
    def test_writes_derived_defaults_yaml_under_customer_name(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        opts = _parse_args(["--add-client", "AiNekko", "--currency", "USD"])
        _add_client(opts)
        content = (tmp_path / "customer" / "AiNekko" / "defaults.yaml").read_text()
        assert 'client_name: "AiNekko"' in content
        assert 'currency: "USD"' in content
        assert 'ar_account: "Assets:USD:AccountReceivable:AiNekko"' in content
        assert 'income_account: "Income:USD:AiNekko"' in content

    def test_explicit_dir_overrides_the_customer_name_default(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        opts = _parse_args(["--add-client", "AiNekko", "--dir", "somewhere_else"])
        _add_client(opts)
        assert (tmp_path / "somewhere_else" / "defaults.yaml").is_file()
        assert not (tmp_path / "customer").exists()

    def test_refuses_to_overwrite_without_force(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "customer" / "AiNekko").mkdir(parents=True)
        (tmp_path / "customer" / "AiNekko" / "defaults.yaml").write_text("client_name: \"Existing\"\n")
        opts = _parse_args(["--add-client", "AiNekko"])
        with pytest.raises(SystemExit):
            _add_client(opts)
        assert "already exists" in capsys.readouterr().err

    def test_force_overwrites(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "customer" / "AiNekko").mkdir(parents=True)
        (tmp_path / "customer" / "AiNekko" / "defaults.yaml").write_text("client_name: \"Existing\"\n")
        opts = _parse_args(["--add-client", "AiNekko", "--force"])
        _add_client(opts)
        content = (tmp_path / "customer" / "AiNekko" / "defaults.yaml").read_text()
        assert 'client_name: "AiNekko"' in content

    def test_writes_accounts_file_reference_when_given(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        opts = _parse_args(["--add-client", "AiNekko", "--accounts-file", "chart.beancount"])
        _add_client(opts)
        content = (tmp_path / "customer" / "AiNekko" / "defaults.yaml").read_text()
        assert 'accounts_file: "chart.beancount"' in content


class TestCheckAccountsOpen:
    def test_no_warning_when_both_accounts_are_open(self, tmp_path, capsys):
        chart = tmp_path / "chart.beancount"
        chart.write_text(
            "2018-07-01 open Assets:USD:AccountReceivable:AiNekko USD\n"
            "2018-07-01 open Income:USD:AiNekko USD\n"
        )
        _check_accounts_open(str(chart), "Assets:USD:AccountReceivable:AiNekko", "Income:USD:AiNekko")
        assert capsys.readouterr().err == ""

    def test_warns_but_does_not_raise_when_account_missing(self, tmp_path, capsys):
        chart = tmp_path / "chart.beancount"
        chart.write_text("2018-07-01 open Income:USD:AiNekko USD\n")
        # Only the Assets leg is actually missing; Income:USD:AiNekko is open.
        _check_accounts_open(str(chart), "Assets:USD:AccountReceivable:AiNekko", "Income:USD:AiNekko")
        err = capsys.readouterr().err
        missing_list = err.split("not opened in")[1].split(":", 1)[1].split("-")[0]
        assert "Assets:USD:AccountReceivable:AiNekko" in missing_list
        assert "Income:USD:AiNekko" not in missing_list

    def test_no_accounts_file_is_silently_skipped(self, capsys):
        _check_accounts_open(None, "Assets:USD:AccountReceivable:AiNekko")
        assert capsys.readouterr().err == ""


class TestPostArAccountDerivation:
    def test_derives_standard_accounts_from_client_and_currency(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "time.csv").write_text("task,hours\nWork,10\n")
        opts = _parse_args([
            "--time", "time.csv", "--post-ar",
            "--client", "AiNekko", "--currency", "USD", "--fx-rate", "85.80",
        ])
        _post_ar_from_opts(opts, "2026/01")
        content = (tmp_path / "invoices.beancount").read_text()
        assert "Assets:USD:AccountReceivable:AiNekko" in content
        assert "Income:USD:AiNekko" in content

    def test_explicit_ar_account_overrides_derivation(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "time.csv").write_text("task,hours\nWork,10\n")
        opts = _parse_args([
            "--time", "time.csv", "--post-ar",
            "--client", "AiNekko", "--currency", "USD", "--fx-rate", "85.80",
            "--ar-account", "Assets:USD:Custom:AiNekko",
        ])
        _post_ar_from_opts(opts, "2026/01")
        content = (tmp_path / "invoices.beancount").read_text()
        assert "Assets:USD:Custom:AiNekko" in content
        assert "Assets:USD:AccountReceivable:AiNekko" not in content


class TestInferPeriodFromFilename:
    def test_date_range_same_month_infers_single_month(self):
        from dyu_accounting.invoice import _infer_period_from_filename
        assert _infer_period_from_filename(
            "customer/AiNekko/timesheet_2026-11-01_to_2026-11-30.csv"
        ) == "November 2026"

    def test_date_range_spanning_months_infers_a_range(self):
        from dyu_accounting.invoice import _infer_period_from_filename
        assert _infer_period_from_filename(
            "timesheet_2026-05-01_to_2026-11-30.csv"
        ) == "May - November 2026"

    def test_date_range_spanning_years_includes_both_years(self):
        from dyu_accounting.invoice import _infer_period_from_filename
        assert _infer_period_from_filename(
            "timesheet_2025-12-01_to_2026-01-31.csv"
        ) == "December 2025 - January 2026"

    def test_single_date_filename_infers_that_month(self):
        from dyu_accounting.invoice import _infer_period_from_filename
        assert _infer_period_from_filename("single_2026-03-15.csv") == "March 2026"

    def test_no_date_in_filename_returns_none(self):
        from dyu_accounting.invoice import _infer_period_from_filename
        assert _infer_period_from_filename("timesheet_nov.csv") is None

    def test_none_path_returns_none(self):
        from dyu_accounting.invoice import _infer_period_from_filename
        assert _infer_period_from_filename(None) is None

    def test_post_ar_defaults_invoice_date_to_today_not_the_filename(self, tmp_path, monkeypatch):
        # The invoice DATE is never inferred from the filename - only the
        # service period is. Without --date, post-ar's invoice_date is
        # today's date (checked indirectly: it must NOT be the filename's
        # November date).
        monkeypatch.chdir(tmp_path)
        (tmp_path / "timesheet_2026-11-01_to_2026-11-30.csv").write_text("task,hours\nWork,10\n")
        opts = _parse_args([
            "--time", "timesheet_2026-11-01_to_2026-11-30.csv", "--post-ar", "--client", "C",
        ])
        _post_ar_from_opts(opts, "2026/01")
        content = (tmp_path / "invoices.beancount").read_text()
        today_str = datetime.date.today().isoformat()
        assert today_str in content
        assert "2026-11-30" not in content

    def test_generate_invoice_infers_service_period_when_none_given(self, tmp_path, monkeypatch):
        # Exercises generate_invoice()'s own inference-skip decision (not
        # just _infer_period_from_filename in isolation): with no
        # --service-period, it should fill opts.service_period in from the
        # --time filename before anything else runs - confirmed here by
        # stubbing out every real side effect (pandoc, post-ar) and
        # inspecting what each stub actually received. opts.date must be
        # left alone (None), not filled in from the filename.
        import dyu_accounting.invoice as invoice_mod

        monkeypatch.chdir(tmp_path)
        (tmp_path / "timesheet_2026-05-01_to_2026-11-30.csv").write_text("task,hours\nWork,10\n")

        seen = {}
        monkeypatch.setattr(invoice_mod, "_check_tools", lambda: None)
        monkeypatch.setattr(invoice_mod, "_run_pdf_step", lambda md_path: md_path)

        def fake_md_step(opts, number):
            seen["date"] = opts.date
            seen["service_period"] = opts.service_period
            return "fake.md"

        monkeypatch.setattr(invoice_mod, "_run_md_step", fake_md_step)

        invoice_mod.generate_invoice(["--time", "timesheet_2026-05-01_to_2026-11-30.csv"])
        assert seen["service_period"] == "May - November 2026"
        assert seen["date"] is None

    def test_generate_invoice_does_not_override_explicit_service_period(self, tmp_path, monkeypatch):
        import dyu_accounting.invoice as invoice_mod

        monkeypatch.chdir(tmp_path)
        (tmp_path / "timesheet_2026-05-01_to_2026-11-30.csv").write_text("task,hours\nWork,10\n")

        seen = {}
        monkeypatch.setattr(invoice_mod, "_check_tools", lambda: None)
        monkeypatch.setattr(invoice_mod, "_run_pdf_step", lambda md_path: md_path)

        def fake_md_step(opts, number):
            seen["service_period"] = opts.service_period
            return "fake.md"

        monkeypatch.setattr(invoice_mod, "_run_md_step", fake_md_step)

        invoice_mod.generate_invoice([
            "--time", "timesheet_2026-05-01_to_2026-11-30.csv", "--service-period", "Custom Period",
        ])
        assert seen["service_period"] == "Custom Period"
