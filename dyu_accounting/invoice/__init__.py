"""
account --invoice: generate a client invoice (.md / .pdf) via the
pandoc/Lua/XeLaTeX engine shipped alongside this module.

This is a thin subprocess wrapper, not a reimplementation of
csv_to_invoice.lua's own logic (CSV parsing, money/date formatting,
defaults.yaml fallback) — it shells out to the same `pandoc` invocations
the Makefile in this directory uses for its `md`/`pdf` targets, so the
Lua filter stays the single source of truth for invoice content.

Invoice numbering is the one piece of behavior this wrapper owns rather
than delegating to csv_to_invoice.lua: numbering is global (one counter
shared across every customer working directory, not per-cwd) and
increments only when --incr is passed. See _resolve_invoice_number().
"""

import argparse
import datetime
import os
import re
import subprocess
import sys

ENGINE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(ENGINE_DIR, "invoice.latex")
FILTER = os.path.join(ENGINE_DIR, "csv_to_invoice.lua")
BASE_MD_TEMPLATE = os.path.join(ENGINE_DIR, "invoice.md.template")

DEFAULT_COUNTER_PATH = os.path.expanduser("~/.config/dyu_accounting/invoice.number")
NUMBER_RE = re.compile(r"^(\d{4})/(\d+)$")

REQUIRED_TOOLS = ("pandoc", "xelatex")


def _check_tools():
    missing = [t for t in REQUIRED_TOOLS if _which(t) is None]
    if missing:
        print(
            "account --invoice: required tool(s) not found on PATH: "
            + ", ".join(missing)
            + ". Install them (e.g. `apt install pandoc texlive-xetex` or "
            "equivalent) and try again.",
            file=sys.stderr,
        )
        sys.exit(1)


def _which(name):
    for d in os.environ.get("PATH", "").split(os.pathsep):
        candidate = os.path.join(d, name)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def _read_counter(counter_path):
    if not os.path.isfile(counter_path):
        return None
    with open(counter_path, "r") as f:
        value = f.read().strip()
    return value or None


def _write_counter(counter_path, value):
    os.makedirs(os.path.dirname(counter_path), exist_ok=True)
    with open(counter_path, "w") as f:
        f.write(value + "\n")


def _next_number(stored, current_year):
    if stored:
        m = NUMBER_RE.match(stored)
        if m and int(m.group(1)) == current_year:
            return f"{current_year}/{int(m.group(2)) + 1:02d}"
    return f"{current_year}/01"


def resolve_invoice_number(explicit_number, incr, counter_path=None, today=None):
    """
    Resolve the invoice number to use, implementing the global/--incr
    numbering model (TICKET-011 Design Notes):

      - explicit_number always wins outright; the counter file is left
        untouched.
      - otherwise, on first-ever use (no counter file yet), initialize it
        to <year>/01 regardless of --incr.
      - otherwise, without --incr, reuse the stored value unchanged.
      - otherwise (--incr passed), advance to the next number (resetting
        to <year>/01 on year rollover) and persist it.
    """
    if explicit_number:
        return explicit_number

    counter_path = counter_path or DEFAULT_COUNTER_PATH
    today = today or datetime.date.today()
    stored = _read_counter(counter_path)

    if stored is None:
        value = _next_number(None, today.year)
        _write_counter(counter_path, value)
        return value

    if not incr:
        return stored

    value = _next_number(stored, today.year)
    _write_counter(counter_path, value)
    return value


def _build_metadata_args(opts, number):
    args = []
    if opts.time:
        args += ["--metadata", f"time={opts.time}"]
    if opts.materials:
        args += ["--metadata", f"materials={opts.materials}"]
    if opts.deductions:
        args += ["--metadata", f"deductions={opts.deductions}"]
    if number:
        args += ["--metadata", f"number={number}"]
    if opts.date:
        args += ["--metadata", f"invoicedate={opts.date}"]
    if opts.duedate:
        args += ["--metadata", f"duedate={opts.duedate}"]
    if opts.description:
        args += ["--metadata", f"description={opts.description}"]
    if opts.service_period:
        args += ["--metadata", f"serviceperiod={opts.service_period}"]
    return args


def _base_name(opts):
    source = opts.time or "invoice"
    return os.path.splitext(os.path.basename(source))[0]


def _run_pandoc(argv):
    try:
        subprocess.run(argv, check=True)
    except FileNotFoundError as e:
        print(f"account --invoice: could not run '{argv[0]}': {e}", file=sys.stderr)
        sys.exit(1)
    except subprocess.CalledProcessError as e:
        print(f"account --invoice: '{argv[0]}' failed (exit {e.returncode})", file=sys.stderr)
        sys.exit(1)


def _run_md_step(opts, number):
    base = _base_name(opts)
    md_path = f"{base}.md"
    argv = (
        ["pandoc", BASE_MD_TEMPLATE, "-L", FILTER]
        + _build_metadata_args(opts, number)
        + ["-t", "markdown", "-s", "-o", md_path]
    )
    _run_pandoc(argv)
    print(f"MD:  {md_path}")
    return md_path


def _run_pdf_step(md_path):
    base = os.path.splitext(md_path)[0]
    pdf_path = f"{base}.pdf"
    if not os.path.isfile(md_path):
        print(
            f"account --invoice: {md_path} not found — run with --md-only "
            "(or without --pdf-only) first.",
            file=sys.stderr,
        )
        sys.exit(1)
    argv = ["pandoc", md_path, f"--template={TEMPLATE}", "--pdf-engine=xelatex", "-o", pdf_path]
    _run_pandoc(argv)
    print(f"PDF: {pdf_path}")
    return pdf_path


def _parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="account --invoice",
        description="Generate a client invoice (.md/.pdf) from timesheet/materials/deductions CSVs.",
    )
    parser.add_argument("--time", help="Timesheet CSV: task,hours")
    parser.add_argument("--materials", help="Materials CSV: item,qty,unit_price,amount")
    parser.add_argument("--deductions", help="Deductions CSV: item,amount (negative = credit)")
    parser.add_argument("--number", help="Explicit invoice number (e.g. 2026/47); overrides the global counter")
    parser.add_argument("--incr", action="store_true", help="Advance the global invoice-number counter")
    parser.add_argument("--date", help="Invoice date, YYYY-MM-DD")
    parser.add_argument("--duedate", help="Due date, YYYY-MM-DD")
    parser.add_argument("--description", help="Override items[1].description")
    parser.add_argument(
        "--service-period",
        help=(
            "Override the displayed billing period (e.g. 'May - November 2026'); "
            "without it, the period shown is always a single 'Month YYYY' derived "
            "from --date, even when --time's data spans multiple months"
        ),
    )
    step = parser.add_mutually_exclusive_group()
    step.add_argument("--md-only", action="store_true", help="Only generate the .md, skip PDF compilation")
    step.add_argument("--pdf-only", action="store_true", help="Only compile an existing .md to PDF")

    post_ar = parser.add_argument_group("--post-ar (book the invoice to invoices.beancount)")
    post_ar.add_argument("--post-ar", action="store_true", help="Also post a Dr-AR/Cr-income entry for this invoice")
    post_ar.add_argument("--client", help="Client name (defaults.yaml: client_name)")
    post_ar.add_argument("--ar-account", help="AR account to debit (defaults.yaml: ar_account)")
    post_ar.add_argument("--income-account", help="Income account to credit (defaults.yaml: income_account)")
    post_ar.add_argument("--currency", help="Invoice currency, e.g. INR or USD (defaults.yaml: currency; default INR)")
    post_ar.add_argument("--fx-rate", type=str, help="Invoice-time FX rate to CURRENCY->INR (required for non-INR --post-ar unless auto-fetched)")
    post_ar.add_argument("--rate", type=str, help="Hourly billing rate (defaults.yaml: rate; default 60)")
    post_ar.add_argument("--invoices-file", default="invoices.beancount", help="Path to the permanent invoices ledger (default: invoices.beancount)")
    post_ar.add_argument("--accounts-file", help="Path to the chart-of-accounts .beancount file, to sanity-check ar/income accounts are actually open (defaults.yaml: accounts_file)")

    add_client = parser.add_argument_group("--add-client (one-time per-client defaults.yaml setup)")
    add_client.add_argument("--add-client", metavar="NAME", help="Write a starter defaults.yaml for this client and exit")
    add_client.add_argument("--dir", help="Directory to write defaults.yaml into (default: customer/<NAME>)")
    add_client.add_argument("--force", action="store_true", help="Overwrite an existing defaults.yaml")
    return parser.parse_args(argv)


def _check_accounts_open(accounts_file, *accounts):
    """Warn (never block/exit) if any of `accounts` isn't opened anywhere
    in accounts_file (beancount's loader follows `include`s, so pointing
    this at any one file that transitively includes the real chart is
    enough). Catches a --client casing/currency typo before it silently
    posts to a brand-new, disconnected account instead of the intended
    one - not a correctness check on the ledger itself."""
    if not accounts_file:
        return
    try:
        from beancount import loader
        from beancount.core import data as bc_data

        entries, _errors, _options = loader.load_file(accounts_file)
        opened = {e.account for e in entries if isinstance(e, bc_data.Open)}
    except Exception as e:
        print(
            f"account --invoice: warning: could not read {accounts_file} to check "
            f"open accounts ({e})",
            file=sys.stderr,
        )
        return

    missing = [a for a in accounts if a not in opened]
    if missing:
        print(
            "account --invoice: warning: not opened in "
            f"{accounts_file}: {', '.join(missing)} - check --client casing/currency, "
            "or open the account(s) before trusting reports to include this entry.",
            file=sys.stderr,
        )


def _add_client(opts):
    import os

    name = opts.add_client
    currency = (opts.currency or "INR").upper()
    rate = opts.rate or 60
    ar_account = opts.ar_account or f"Assets:{currency}:AccountReceivable:{name}"
    income_account = opts.income_account or f"Income:{currency}:{name}"
    # Default to customer/<name>/ (matching the per-client working-directory
    # convention --invoice already assumes elsewhere), not the bare cwd -
    # --dir overrides this if the caller wants a different layout.
    target_dir = opts.dir or os.path.join("customer", name)
    path = os.path.join(target_dir, "defaults.yaml")

    if os.path.exists(path) and not opts.force:
        print(f"account --invoice --add-client: {path} already exists - pass --force to overwrite.", file=sys.stderr)
        sys.exit(1)

    os.makedirs(target_dir, exist_ok=True)
    with open(path, "w") as f:
        f.write(f'client_name: "{name}"\n')
        f.write(f'currency: "{currency}"\n')
        f.write(f"rate: {rate}\n")
        f.write(f'ar_account: "{ar_account}"\n')
        f.write(f'income_account: "{income_account}"\n')
        f.write("gst_applicable: false\n")
        if opts.accounts_file:
            f.write(f'accounts_file: "{opts.accounts_file}"\n')

    print(f"Created {path}:")
    print(f"  client_name:     {name}")
    print(f"  currency:        {currency}")
    print(f"  rate:            {rate}")
    print(f"  ar_account:      {ar_account}")
    print(f"  income_account:  {income_account}")
    print(
        "\nReview the casing above against your real chart of accounts before first "
        "use - beancount account names are case-sensitive, and this was derived "
        "from the name you typed, not looked up."
    )
    if opts.accounts_file:
        _check_accounts_open(opts.accounts_file, ar_account, income_account)
    else:
        print(
            "No --accounts-file given - pass one (or add accounts_file: ... to this "
            "defaults.yaml by hand) to have --post-ar warn if these accounts aren't "
            "actually opened yet."
        )


def _post_ar_from_opts(opts, number):
    import datetime as _datetime

    from dyu_accounting.invoice.amounts import compute_invoice_total
    from dyu_accounting.invoice.defaults_yaml import load_defaults
    from dyu_accounting.post_ar import post_invoice_ar

    defaults = load_defaults()
    client = opts.client or defaults.get("client_name")
    currency = (opts.currency or defaults.get("currency") or "INR").upper()
    rate = opts.rate or defaults.get("rate") or 60

    if not client:
        print(
            "account --invoice --post-ar: missing required value --client "
            "(pass on the CLI or set client_name in defaults.yaml)",
            file=sys.stderr,
        )
        sys.exit(1)

    # Standard per-client naming pattern (see TICKET-012 Design Notes,
    # confirmed against the real chart of accounts' existing
    # Assets:USD:Upwork / Income:USD:AiNekko style): Assets:<CUR>:AccountReceivable:<Client>
    # / Income:<CUR>:<Client>. `client` is used exactly as given - no case
    # transformation - since beancount account names are case-sensitive and
    # guessing a different capitalization than what's actually opened in
    # the chart of accounts (e.g. "Ainekko" vs the real "AiNekko") would
    # silently create a second, disconnected account instead of using the
    # existing one. Pass --client with the exact casing your chart of
    # accounts uses (or set it once in defaults.yaml) if this matters.
    ar_account = opts.ar_account or defaults.get("ar_account") or f"Assets:{currency}:AccountReceivable:{client}"
    income_account = opts.income_account or defaults.get("income_account") or f"Income:{currency}:{client}"

    accounts_file = opts.accounts_file or defaults.get("accounts_file")
    _check_accounts_open(accounts_file, ar_account, income_account)

    invoice_date = (
        _datetime.date.fromisoformat(opts.date) if opts.date else _datetime.date.today()
    )

    invoice_rate = None
    if currency != "INR":
        if opts.fx_rate:
            invoice_rate = opts.fx_rate
        else:
            try:
                from forex_python.converter import CurrencyRates

                invoice_rate = str(CurrencyRates().get_rate(currency, "INR", invoice_date))
            except Exception as e:
                print(
                    f"account --invoice --post-ar: could not auto-fetch an FX rate "
                    f"for {currency}->INR ({e}) - pass --fx-rate explicitly.",
                    file=sys.stderr,
                )
                sys.exit(1)

    grand_total, _hours = compute_invoice_total(opts.time, opts.materials, opts.deductions, rate)

    _txn, replaced = post_invoice_ar(
        invoice_number=number,
        invoice_date=invoice_date,
        client=client,
        amount=grand_total,
        currency=currency,
        ar_account=ar_account,
        income_account=income_account,
        invoice_rate=invoice_rate,
        invoices_path=opts.invoices_file,
    )

    verb = "replaced" if replaced else "posted"
    print(
        f"AR:  {verb} invoice {number} ({grand_total} {currency}) in {opts.invoices_file}\n"
        f"     Dr {ar_account}\n"
        f"     Cr {income_account}"
        + (f"\n     invoice_rate: {invoice_rate}" if invoice_rate else "")
    )
    if replaced:
        print(
            "     (an existing posting for this invoice number was replaced - if it had "
            "already been cleared via --reconcile-invoice, that bank-side entry was NOT "
            "updated; re-check it if the amount/accounts changed)",
            file=sys.stderr,
        )


_FILENAME_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_MONTH_NAMES = [
    "", "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]


def _infer_period_from_filename(path):
    """
    If the --time filename contains ISO date(s) (e.g.
    "timesheet_2026-05-01_to_2026-11-30.csv"), return a human-readable
    service-period string spanning the FIRST and LAST dates found - e.g.
    "May - November 2026", or just "November 2026" if there's only one
    date, or both dates fall in the same month. Returns None if the
    filename has no recognizable date.

    This only ever feeds --service-period (the *displayed* billing
    period), never --date (the invoice date) - those are deliberately
    independent: the invoice date defaults to today (when the invoice is
    actually issued), not to anything derived from the work period the
    CSV covers.
    """
    if not path:
        return None
    matches = _FILENAME_DATE_RE.findall(os.path.basename(path))
    if not matches:
        return None

    def month_year(m):
        year, month, _day = m
        return _MONTH_NAMES[int(month)], year

    start_month, start_year = month_year(matches[0])
    end_month, end_year = month_year(matches[-1])

    if start_year == end_year and start_month == end_month:
        return f"{start_month} {start_year}"
    if start_year == end_year:
        return f"{start_month} - {end_month} {end_year}"
    return f"{start_month} {start_year} - {end_month} {end_year}"


def generate_invoice(argv=None):
    """CLI entry point for `account --invoice ...`."""
    opts = _parse_args(argv if argv is not None else sys.argv[1:])

    if opts.add_client:
        _add_client(opts)
        return

    if not opts.pdf_only and not opts.time:
        print("account --invoice: --time <csv> is required (unless using --pdf-only)", file=sys.stderr)
        sys.exit(1)

    # Invoice date is NOT inferred from the CSV - it defaults to today
    # (the date the invoice is actually issued, via csv_to_invoice.lua's
    # own fallback) unless --date is given explicitly. Only the displayed
    # *service period* gets inferred from the filename, since that's
    # meant to describe the work period, not when the invoice was cut.
    if not opts.service_period and not opts.pdf_only:
        inferred = _infer_period_from_filename(opts.time)
        if inferred:
            opts.service_period = inferred
            print(f"account --invoice: no --service-period given; inferred \"{inferred}\" from --time's filename")

    _check_tools()

    number = resolve_invoice_number(opts.number, opts.incr) if not opts.pdf_only else None

    if opts.pdf_only:
        md_path = f"{_base_name(opts)}.md"
        _run_pdf_step(md_path)
        return

    md_path = _run_md_step(opts, number)

    if opts.post_ar:
        _post_ar_from_opts(opts, number)

    if opts.md_only:
        return
    _run_pdf_step(md_path)
