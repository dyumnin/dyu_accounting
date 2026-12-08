"""
Minimal flat-key reader for a customer's defaults.yaml.

csv_to_invoice.lua already reads this file for its own fallback values
(payment_info, notes) by round-tripping it through pandoc's own Markdown/
YAML-frontmatter parser - a trick that works there because it's already
inside a Lua filter running under pandoc. The Python side (--post-ar)
needs a handful of new flat scalar keys (ar_account, income_account,
gst_applicable, match_tolerance_pct/floor/cap, currency, rate) and has no
pandoc process to borrow a parser from, so this reads just that flat
subset directly - "key: value" lines, one level, no nested maps/lists -
rather than adding a PyYAML dependency for a handful of scalars.
"""
import re

_LINE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$")


def _coerce(raw):
    raw = raw.strip()
    if raw == "":
        return ""
    if raw.startswith(("'", '"')) and raw.endswith(raw[0]) and len(raw) >= 2:
        return raw[1:-1]
    if raw.lower() in ("true", "yes"):
        return True
    if raw.lower() in ("false", "no"):
        return False
    try:
        if "." in raw:
            return float(raw)
        return int(raw)
    except ValueError:
        return raw


def load_defaults(path="defaults.yaml"):
    """Returns {} if the file doesn't exist (same "no defaults" fallback
    behavior as csv_to_invoice.lua's load_defaults()), else a flat dict of
    whatever top-level "key: value" scalar lines it contains."""
    result = {}
    try:
        with open(path, "r") as f:
            lines = f.readlines()
    except FileNotFoundError:
        return result

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if line[:1] not in (" ", "\t") and not line.startswith(("-",)):
            m = _LINE_RE.match(stripped)
            if m:
                key, raw_value = m.group(1), m.group(2)
                if raw_value == "":
                    continue  # nested-block key, not a flat scalar - skip
                result[key] = _coerce(raw_value)
    return result
