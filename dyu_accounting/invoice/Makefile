# Invoice generation workflow
#
# ONE-SHOT (no editing):
#   make time=Nov2026.csv
#   make time=Nov2026.csv materials=Nov2026_materials.csv
#   make time=Nov2026.csv deductions=Nov2026_deductions.csv
#   make time=Nov2026.csv number=2026/47 date=2026-11-30
#
# TWO-STEP (edit intermediate MD before PDF):
#   make md  time=Nov2026.csv           # generate Nov2026.md  (filled from CSV)
#   $$EDITOR Nov2026.md                 # adjust notes, etc.
#   make pdf time=Nov2026.csv           # compile to Nov2026.pdf
#
# CSV FORMATS:
#   time=       task,hours              (from ExpenseTracker "Export Invoice CSV")
#   materials=  item,qty,unit_price,amount
#   deductions= item,amount             (negative amounts = credits)
#
# OPTIONAL OVERRIDES:
#   number=2026/47          → invoice.number
#   date=2026-11-30         → invoice.date
#   duedate=2026-12-15      → invoice.due_date
#   description="..."       → items[1].description

# Resolve engine files (filter/templates) relative to this Makefile's own
# location, not the caller's cwd — lets this pipeline be installed once and
# run from any per-customer working directory (defaults.yaml/invoice.number/
# CSVs/output all still resolve against the caller's cwd).
ENGINE_DIR := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))

TEMPLATE  := $(ENGINE_DIR)invoice.latex
FILTER    := $(ENGINE_DIR)csv_to_invoice.lua
BASE_MD   := $(ENGINE_DIR)invoice.md.template
PANDOC    := pandoc
ENGINE    := xelatex

# Derive output base name from time= (primary) or csv= (backward compat)
ifdef time
  BASE := $(basename $(notdir $(time)))
else ifdef csv
  BASE := $(basename $(notdir $(csv)))
else
  BASE := invoice
endif
MD  := $(BASE).md
PDF := $(BASE).pdf

# Collect pandoc --metadata args
META :=
ifdef time
  META += --metadata time='$(time)'
else ifdef csv
  META += --metadata csv='$(csv)'
endif
ifdef materials
  META += --metadata materials='$(materials)'
endif
ifdef deductions
  META += --metadata deductions='$(deductions)'
endif
ifdef number
  META += --metadata number='$(number)'
endif
ifdef date
  META += --metadata invoicedate='$(date)'
endif
ifdef duedate
  META += --metadata duedate='$(duedate)'
endif
ifdef description
  META += --metadata description='$(description)'
endif

.PHONY: all md pdf clean help

## all: generate MD from CSV then compile to PDF (default target)
all: md pdf

## md: run Lua filter over template + CSV → editable intermediate .md
md:
ifndef time
ifndef csv
	$(error Usage: make md time=timesheet.csv [materials=mat.csv] [deductions=ded.csv])
endif
endif
	$(PANDOC) $(BASE_MD) -L $(FILTER) $(META) -t markdown -s -o $(MD)
	@echo "MD:  $(MD)"

## pdf: compile the intermediate .md to PDF (safe to re-run after editing)
pdf: $(TEMPLATE)
	@[ -f "$(MD)" ] || { echo "Error: $(MD) not found — run: make md time=<file>"; exit 1; }
	$(PANDOC) $(MD) --template=$(TEMPLATE) --pdf-engine=$(ENGINE) -o $(PDF)
	@echo "PDF: $(PDF)"

# Sample CSV fixtures live under test/fixtures/invoice/ in a repo checkout
# (not shipped as installed package-data — these targets are dev tooling,
# not part of the `account --invoice` production path).
FIXTURES_DIR := $(ENGINE_DIR)../../test/fixtures/invoice/

## test: generate test invoice from all three sample CSVs (time + materials + deductions)
test:
	$(PANDOC) $(BASE_MD) -L $(FILTER) \
	  --metadata time='$(FIXTURES_DIR)test_timesheet.csv' \
	  --metadata materials='$(FIXTURES_DIR)test_materials.csv' \
	  --metadata deductions='$(FIXTURES_DIR)test_deductions.csv' \
	  --metadata invoicedate='2026-06-30' \
	  --metadata duedate='2026-07-30' \
	  -t markdown -s -o test_invoice.md
	$(PANDOC) test_invoice.md --template=$(TEMPLATE) --pdf-engine=$(ENGINE) -o test_invoice.pdf
	@echo "PDF: test_invoice.pdf"
	@echo "Expected: time=\$$9607.00, materials=\$$292.50, deductions=-\$$150.00, grand=\$$9749.50"

## test-time: generate test invoice from timesheet only
test-time:
	$(PANDOC) $(BASE_MD) -L $(FILTER) \
	  --metadata time='$(FIXTURES_DIR)test_timesheet.csv' \
	  --metadata invoicedate='2026-06-30' \
	  -t markdown -s -o test_invoice_time_only.md
	$(PANDOC) test_invoice_time_only.md --template=$(TEMPLATE) --pdf-engine=$(ENGINE) -o test_invoice_time_only.pdf
	@echo "PDF: test_invoice_time_only.pdf"

## clean: remove generated .md and .pdf files
clean:
	rm -f $(MD) $(PDF)

## clean-test: remove test-generated files
clean-test:
	rm -f test_invoice.md test_invoice.pdf test_invoice_time_only.md test_invoice_time_only.pdf

## help: show this message
help:
	@grep -E '^## ' $(lastword $(MAKEFILE_LIST)) | sed 's/^## /  /'
