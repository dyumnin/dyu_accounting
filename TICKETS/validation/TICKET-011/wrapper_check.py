#!/usr/bin/env python3
"""Throwaway validation script for TICKET-011 design decision.
Builds the metadata argv exactly as the proposed dyu_accounting/invoice/__init__.py
wrapper would, and diffs it against the real `make -n` ground truth."""

import shlex

ENGINE_DIR = "/prj/dyumnin_projects/accounting/beancount-scripts/invoice-pipeline/"
TEMPLATE = ENGINE_DIR + "invoice.latex"
FILTER = ENGINE_DIR + "csv_to_invoice.lua"
BASE_MD = ENGINE_DIR + "invoice.md.template"


def build_metadata_args(time=None, materials=None, deductions=None,
                         number=None, invoicedate=None, duedate=None,
                         description=None):
    """Mirrors the Makefile's META variable construction order:
    time, materials, deductions, number, invoicedate(date), duedate, description."""
    args = []
    pairs = [
        ("time", time),
        ("materials", materials),
        ("deductions", deductions),
        ("number", number),
        ("invoicedate", invoicedate),
        ("duedate", duedate),
        ("description", description),
    ]
    for key, val in pairs:
        if val is not None:
            args += ["--metadata", f"{key}={val}"]
    return args


def build_md_argv(base_md, filter_path, meta_args, out_md):
    return ["pandoc", base_md, "-L", filter_path] + meta_args + ["-t", "markdown", "-s", "-o", out_md]


def build_pdf_argv(md_path, template, engine, out_pdf):
    return ["pandoc", md_path, f"--template={template}", f"--pdf-engine={engine}", "-o", out_pdf]


def norm(tokens):
    """Normalize a token list for comparison: drop quotes already resolved by
    shlex, keep as-is otherwise. Also strip $(PANDOC)/pandoc naming differences
    (none expected here since Makefile already expands PANDOC:=pandoc)."""
    return tokens


if __name__ == "__main__":
    # ---- Step 3: wrapper argv for the "all" (general META path) case ----
    base = "test_timesheet"  # BASE derived from basename(time) without extension
    meta_args = build_metadata_args(
        time="invoice-pipeline/test_timesheet.csv",
        materials="invoice-pipeline/test_materials.csv",
        deductions="invoice-pipeline/test_deductions.csv",
        number="2026/07",
        invoicedate="2026-06-30",
        duedate="2026-07-30",
        description="Test desc with spaces",
    )
    md_argv = build_md_argv(BASE_MD, FILTER, meta_args, f"{base}.md")
    pdf_argv = build_pdf_argv(f"{base}.md", TEMPLATE, "xelatex", f"{base}.pdf")

    print("=== Wrapper-constructed MD argv ===")
    print(md_argv)
    print("=== Wrapper-constructed PDF argv ===")
    print(pdf_argv)

    # ---- Ground truth from `make -n -f invoice-pipeline/Makefile all ...` ----
    gt_md_line = (
        "pandoc /prj/dyumnin_projects/accounting/beancount-scripts/invoice-pipeline/invoice.md.template "
        "-L /prj/dyumnin_projects/accounting/beancount-scripts/invoice-pipeline/csv_to_invoice.lua "
        "--metadata time='invoice-pipeline/test_timesheet.csv' "
        "--metadata materials='invoice-pipeline/test_materials.csv' "
        "--metadata deductions='invoice-pipeline/test_deductions.csv' "
        "--metadata number='2026/07' "
        "--metadata invoicedate='2026-06-30' "
        "--metadata duedate='2026-07-30' "
        "--metadata description='Test desc with spaces' "
        "-t markdown -s -o test_timesheet.md"
    )
    gt_pdf_line = (
        "pandoc test_timesheet.md "
        "--template=/prj/dyumnin_projects/accounting/beancount-scripts/invoice-pipeline/invoice.latex "
        "--pdf-engine=xelatex -o test_timesheet.pdf"
    )

    gt_md_tokens = shlex.split(gt_md_line)
    gt_pdf_tokens = shlex.split(gt_pdf_line)

    print("\n=== Ground truth MD tokens (shlex-split) ===")
    print(gt_md_tokens)
    print("=== Ground truth PDF tokens (shlex-split) ===")
    print(gt_pdf_tokens)

    print("\n=== DIFF: MD ===")
    print("MATCH" if md_argv == gt_md_tokens else "MISMATCH")
    if md_argv != gt_md_tokens:
        for i, (a, b) in enumerate(zip(md_argv, gt_md_tokens)):
            if a != b:
                print(f"  idx {i}: wrapper={a!r} vs make={b!r}")
        if len(md_argv) != len(gt_md_tokens):
            print(f"  length differs: wrapper={len(md_argv)} vs make={len(gt_md_tokens)}")

    print("\n=== DIFF: PDF ===")
    print("MATCH" if pdf_argv == gt_pdf_tokens else "MISMATCH")
    if pdf_argv != gt_pdf_tokens:
        for i, (a, b) in enumerate(zip(pdf_argv, gt_pdf_tokens)):
            if a != b:
                print(f"  idx {i}: wrapper={a!r} vs make={b!r}")
        if len(pdf_argv) != len(gt_pdf_tokens):
            print(f"  length differs: wrapper={len(pdf_argv)} vs make={len(gt_pdf_tokens)}")

    # ---- Edge case: description containing a single quote and an '=' ----
    print("\n=== Edge case: description with embedded quote and '=' ===")
    tricky = "Jan's work: rate=60/hr, 'special'"
    meta_args2 = build_metadata_args(description=tricky)
    print("wrapper argv element:", meta_args2)
    # What pandoc actually receives as argv[i] (no shell involved):
    received = meta_args2[1]
    print("exact string pandoc getopt would receive:", repr(received))
    # Does it still split correctly on first '=' into key/value for pandoc's own parser?
    key, _, value = received.partition("=")
    print(f"pandoc's own --metadata key=value split: key={key!r} value={value!r}")

    # Compare to what a real shell would do with the equivalent Makefile recipe:
    # META += --metadata description='$(description)'
    # If description contains a single quote, Make's naive $(description) substitution
    # into '...' would BREAK the shell quoting (unterminated quote / shell injection),
    # because Make does not escape embedded single quotes.
    shell_line = f"--metadata description='{tricky}'"
    print("\nWhat the Makefile would literally emit into the shell command line:")
    print(repr(shell_line))
    try:
        shlex.split(shell_line)
        print("shlex.split succeeded (unexpected if quote is truly unbalanced)")
    except ValueError as e:
        print(f"shlex.split FAILED to parse: {e}  <-- demonstrates the Makefile's naive quoting breaks here")
