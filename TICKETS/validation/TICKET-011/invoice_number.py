#!/usr/bin/env python3
"""
Standalone prototype of the proposed TICKET-011 Python wrapper's global
invoice-numbering logic. This is pure file/counter logic -- no pandoc/xelatex
involved. It replicates the Lua filter's next_number() year-rollover rule
exactly (see invoice-pipeline/csv_to_invoice.lua lines ~78-85):

    local function next_number(last)
      local cy = os.date("%Y")
      if last then
        local y, n = last:match("(%d%d%d%d)/(%d+)")
        if y == cy then return cy .. "/" .. string.format("%02d", tonumber(n)+1) end
      end
      return cy .. "/01"
    end

TEST-ONLY HOOK: since we can't control the real system clock to exercise the
year-rollover branch, this script accepts an INVOICE_FAKE_YEAR environment
variable that, if set, is used in place of the real current year. This is
explicitly a test harness affordance -- the real wrapper would just use the
real current year unconditionally. This is called out here, not faked.
"""
import argparse
import os
import sys


def current_year():
    fake = os.environ.get("INVOICE_FAKE_YEAR")
    if fake:
        return fake
    import datetime
    return str(datetime.datetime.now().year)


def read_last_number(counter_path):
    if not os.path.exists(counter_path):
        return None
    with open(counter_path, "r") as f:
        line = f.readline()
    return line.strip() or None


def write_number(counter_path, num):
    d = os.path.dirname(counter_path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(counter_path, "w") as f:
        f.write(num + "\n")


def next_number(last, cy):
    if last:
        try:
            y, n = last.split("/")
            if y == cy:
                return f"{cy}/{int(n)+1:02d}"
        except ValueError:
            pass
    return f"{cy}/01"


def get_number(counter_path, explicit_number=None, incr=False):
    """
    Returns the invoice number to pass to pandoc as --metadata number=<value>.

    - explicit_number given: return it verbatim, never touch counter_path.
    - no counter file yet: initialize it to <cy>/01 (regardless of --incr).
    - counter file exists, no --incr: return its value unchanged, don't write.
    - counter file exists, --incr: compute next_number(), write it, return it.
    """
    if explicit_number is not None:
        return explicit_number

    cy = current_year()
    last = read_last_number(counter_path)

    if last is None:
        # First-ever run: special-cased init, regardless of --incr.
        val = f"{cy}/01"
        write_number(counter_path, val)
        return val

    if not incr:
        return last

    val = next_number(last, cy)
    write_number(counter_path, val)
    return val


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--counter-file", required=True)
    ap.add_argument("--number", default=None)
    ap.add_argument("--incr", action="store_true")
    args = ap.parse_args()
    result = get_number(args.counter_file, explicit_number=args.number, incr=args.incr)
    print(result)


if __name__ == "__main__":
    main()
