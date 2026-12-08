"""
dyu_accounting

A Business accounting package conformant to Indian accounting norms
"""
import jinja2
import json
from os.path import exists
import os
import argparse
import sys
import beancount
from beancount import loader
import dyu_accounting.pnl as pnl
import dyu_accounting.exchange_gain as exchange_gain
import dyu_accounting.balance_sheet as bsheet
from dyu_accounting.gst import GST
import dyu_accounting.depreciation as depr
import dyu_accounting.journal as journal
from dyu_accounting.Utilities import render_template
import logging
logging.basicConfig(filename="dyuAccount.log",
                    filemode='w', level=logging.DEBUG)
logging.debug("Testing")

__version__ = "0.1.0"
__author__ = 'Vijayvithal Jahagirdar'
__credits__ = 'Dyumnin Semiconductors OPC Pvt Ltd'

TOP_LEVEL_USAGE = """\
usage: account --guided
       account --reconcile-account --fy <year>
       account --reconcile-upwork --fy <year> --withdrawal-date <YYYY-MM-DD> --idfc-date <YYYY-MM-DD>
       account --invoice --time <csv> [--materials <csv>] [--deductions <csv>] [options...]
       account --reconcile-invoice --fy <year> --number <invoice-number>
       account --infile <ledger.beancount> --fy <year> [--outdir <dir>]

Modes:
  --guided                     Interactive guided import workflow (start here)
  --reconcile-account --fy FY  Merge Account (Google Form) entries into the
                                matching bank/credit-card intermediate ledgers
  --reconcile-upwork --fy FY   Complete an Upwork withdrawal using its matched
    --withdrawal-date D         IDFC deposit, posting the USD/INR exchange
    --idfc-date D                gain/loss
  --invoice --time CSV         Generate a client invoice (.md/.pdf) from
    [--materials CSV]           timesheet/materials/deductions CSVs, and
    [--deductions CSV]          optionally --post-ar it to invoices.beancount.
                                See INVOICE.md for the full CLI reference.
  --reconcile-invoice --fy FY  Clear a --post-ar'd invoice's AR entry against
    --number N                  its matching bank deposit once the client pays
  --infile FILE --fy FY        Legacy: generate reports directly from an
    [--outdir DIR]              existing ledger (requires config.json)

See GUIDED_MODE.md, CSV_IMPORT.md and INVOICE.md for details.
"""


def accounting():
    """
    Main entry point for accounting CLI.

    Supports:
    1. Legacy mode: account --in ledger.beancount --fy 2026 --out reports/
    2. Guided mode: account --guided
    3. Account reconciliation: account --reconcile-account --fy 2025_26

    This maintains backward compatibility while adding the new guided workflow.
    """
    # Modes are dispatched by hand (not argparse subparsers) so each one's
    # own flags (e.g. legacy's required --infile/--fy) don't collide with
    # the others'. That means argparse (used only by legacy mode, below)
    # never sees --guided or --reconcile-account, so its own --help/usage
    # text can't mention them - show a mode banner up front instead,
    # whenever no mode is recognized or help is requested, so these modes
    # are actually discoverable rather than only documented in markdown.
    if '-h' in sys.argv or '--help' in sys.argv or len(sys.argv) == 1:
        print(TOP_LEVEL_USAGE)
        return

    # Import guided_mode here to avoid circular imports
    try:
        from dyu_accounting.guided_mode import async_guided_workflow
        guided_available = True
    except ImportError:
        guided_available = False

    # Check if --guided flag is present
    if '--guided' in sys.argv:
        if not guided_available:
            print("Error: guided mode modules not available")
            sys.exit(1)
        # Remove --guided from argv so argparse doesn't see it
        sys.argv.remove('--guided')
        async_guided_workflow()
        return

    # Check if --reconcile-account flag is present
    if '--reconcile-account' in sys.argv:
        sys.argv.remove('--reconcile-account')
        fy_arg = None
        if '--fy' in sys.argv:
            fy_idx = sys.argv.index('--fy')
            if fy_idx + 1 < len(sys.argv):
                fy_arg = sys.argv[fy_idx + 1]
                del sys.argv[fy_idx:fy_idx + 2]
        if not fy_arg:
            print("Error: --reconcile-account requires --fy <year> (e.g. --fy 2025_26)")
            sys.exit(1)
        from dyu_accounting.Utilities import parse_financial_year_input
        from dyu_accounting.reconcile_account import reconcile_fy
        reconcile_fy(parse_financial_year_input(fy_arg))
        return

    # Check if --reconcile-upwork flag is present
    if '--reconcile-upwork' in sys.argv:
        sys.argv.remove('--reconcile-upwork')

        def _pop_arg(flag):
            if flag in sys.argv:
                idx = sys.argv.index(flag)
                if idx + 1 < len(sys.argv):
                    value = sys.argv[idx + 1]
                    del sys.argv[idx:idx + 2]
                    return value
            return None

        fy_arg = _pop_arg('--fy')
        withdrawal_date_arg = _pop_arg('--withdrawal-date')
        idfc_date_arg = _pop_arg('--idfc-date')
        if not (fy_arg and withdrawal_date_arg and idfc_date_arg):
            print("Error: --reconcile-upwork requires --fy <year> --withdrawal-date "
                  "<YYYY-MM-DD> --idfc-date <YYYY-MM-DD>")
            sys.exit(1)
        import datetime as _datetime
        from dyu_accounting.Utilities import parse_financial_year_input
        from dyu_accounting.reconcile_upwork import reconcile_withdrawal
        reconcile_withdrawal(
            parse_financial_year_input(fy_arg),
            _datetime.date.fromisoformat(withdrawal_date_arg),
            _datetime.date.fromisoformat(idfc_date_arg),
        )
        return

    # Check if --invoice flag is present
    if '--invoice' in sys.argv:
        sys.argv.remove('--invoice')
        from dyu_accounting.invoice import generate_invoice
        generate_invoice(sys.argv[1:])
        return

    # Check if --reconcile-invoice flag is present
    if '--reconcile-invoice' in sys.argv:
        sys.argv.remove('--reconcile-invoice')

        def _pop_arg(flag):
            if flag in sys.argv:
                idx = sys.argv.index(flag)
                if idx + 1 < len(sys.argv):
                    value = sys.argv[idx + 1]
                    del sys.argv[idx:idx + 2]
                    return value
            return None

        fy_arg = _pop_arg('--fy')
        number_arg = _pop_arg('--number')
        if not (fy_arg and number_arg):
            print("Error: --reconcile-invoice requires --fy <year> --number <invoice-number>")
            sys.exit(1)
        from dyu_accounting.Utilities import parse_financial_year_input
        from dyu_accounting.reconcile_invoice import reconcile_invoice
        reconcile_invoice(parse_financial_year_input(fy_arg), number_arg)
        return

    # Legacy mode (backward compatible)
    logger = logging.getLogger('Accounting: ')
    with open("config.json", "r") as jfile:
        cfg = json.load(jfile)

    parser = argparse.ArgumentParser(
        description='A Python Package for Indian Accounting')
    parser.add_argument('--outdir', default="Output", help="Output Folder")
    parser.add_argument('--infile', required=True, help="Input Ledger File")
    # parser.add_argument('--cname', required=True, help="Company Name")
    # parser.add_argument('--caddr', required=True, help="Company Address")
    parser.add_argument('--fy', required=True, type=int,
                        help="Generate Reports for the financial year(Starts 1st April)")
    opts = parser.parse_args()
    cfg['fy'] = opts.fy
    cfg['outdir'] = opts.outdir
    entries, errors, options = loader.load_file(
        opts.infile, log_errors=sys.stderr)

    os.makedirs(opts.outdir, exist_ok=True)
    if opts.fy:
        reports = {}
        mkWriter(cfg)
        d = depr.Depreciation(entries, options, cfg)
        reports['depreciation'] = d.report_depreciation(opts.outdir)
        try:
            exc_gain = exchange_gain.ExchangeGain(cfg)
            entries.extend(exc_gain.calc_gains(entries))
            entries = beancount.core.data.sorted(entries)
        except Exception as e:
            logger.info(e)
        pnl_stmt = pnl.PnL(entries, options, cfg)
        pnl_stmt.set_depreciation(d.depr['total']['mca'][opts.fy])
        reports['pnl'] = pnl_stmt.report_pnl(opts.outdir)
        j = journal.Journal(entries, options, cfg)
        reports['journal'] = j.report_journal(opts.outdir)
        bs = bsheet.BalanceSheet(entries, options, cfg)
        bs.mkBalanceSheet(opts.fy - 1)
        bs.mkBalanceSheet(opts.fy)
        logger.debug(f'Account is {bs.balancesheet}')
        reports['balance_sheet'] = bs.report_balance_sheet()
        gst = GST(entries, options, cfg)
        reports['gst'] = gst.report_gst()

        filename = "index.html"
        render_template(data={
            'template_name': 'index.tpl',
            'cfg': cfg,
            'reports': reports,
            'outfile': filename
        })


def mkWriter(cfg):
    writer = open(os.path.join(cfg['outdir'], "report.tex"), "w")
    cfg['texwriter'] = writer
    templateEnv = jinja2.Environment(
        loader=jinja2.PackageLoader(
            'dyu_accounting', os.path.join('templates', 'tex')),
        trim_blocks=True,
        lstrip_blocks=True)
    template = templateEnv.get_template("latex_header.tpl")
    outputText = template.render({
        'cfg': cfg
    })
    writer.write(outputText)
    return writer
