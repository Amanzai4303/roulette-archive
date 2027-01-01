import re
from typing import List, Optional, Tuple

MAX_SPIN = 36

GAP_RE = re.compile(r"^[-–—]+(?:\s*[-–—]+)*$")  # dashes (hyphen, en-dash, em-dash), optionally space-separated ("-", "--", "- -", ...)
NUM_RE = re.compile(r"^\d+$")


def _try_split(n: int):
    """
    Try to split a number > 36 into two valid spin numbers (0-36).
    Returns a list of candidate splits; each candidate is [left, right].
    Rejects splits where a part has a leading zero (except "0" itself).
    Examples:
        282  -> [[28, 2]]            unambiguous
        73   -> [[7, 3]]             unambiguous
        121  -> [[1, 21], [12, 1]]   ambiguous
        100  -> [[10, 0]]            unambiguous (1+00 rejected)
        1234 -> [[12, 34]]           unambiguous
        123456 -> []                 no valid split
    """
    s = str(n)
    candidates = []
    for i in range(1, len(s)):
        left_s, right_s = s[:i], s[i:]
        if len(left_s) > 1 and left_s[0] == "0":
            continue
        if len(right_s) > 1 and right_s[0] == "0":
            continue
        try:
            left, right = int(left_s), int(right_s)
        except ValueError:
            continue
        if 0 <= left <= 36 and 0 <= right <= 36:
            candidates.append([left, right])
    return candidates


def _detect_order(text: str) -> str:
    """
    Auto-detect whether pasted text should be read row-major or column-major.

    Rule:
      - If ANY row (after tab split) has 4+ numeric tokens -> column-major
        (Bad Homburg PDF style: multi-spin columns, 5-7 numbers per row)
      - Otherwise -> row-major
        (Wiesbaden website style: one number per row in N/Z/R color columns,
         or simple single-column one-per-line)

    Returns "row" or "col".
    """
    for line in text.splitlines():
        cells = line.split("\t")
        numeric = sum(1 for c in cells if c.strip() and NUM_RE.match(c.strip()))
        if numeric >= 4:
            return "col"
    return "row"


def parse_spins_full(text: str, order=None, auto_split: bool = True):
    """
    Same as parse_spins but returns a 3-tuple (spins, errors, auto_splits).

    When auto_split=True and a token is > 36 with exactly ONE valid 2-part
    split, that split is used, both parts are appended to spins, and the
    split is recorded in auto_splits as {line_no, raw, parts}.
    When auto_split=False, any >36 token is an error (old behavior).

    Args:
        text: raw pasted text
        order: "col" (column-major: all cells in col 0 top-down, then col 1,
               ...) or "row" (row-major, left-to-right across each row).
               None = auto-detect via _detect_order(text) (default).
        auto_split: whether to split unambiguous out-of-range tokens

    Returns:
        spins: list of int (0..36) or None for gap
        errors: list of dicts {line_no, raw, reason}. If non-empty, caller
                should treat the paste as invalid.
        auto_splits: list of dicts {line_no, raw, parts} for tokens that were
                automatically split into two spins.

    Format detection:
        - If any line contains a tab -> multi-column. This keys off the tab
          itself, not the number of non-empty cells: pasted grids are often
          sparse/padded (e.g. "\t\t21" puts a lone value in column 2), so a
          spreadsheet layout holding one value per row would otherwise be
          misread as single-column and `order` would be silently ignored.
        - Otherwise -> single-column (one token per non-empty line)

    Gap semantics (v1):
        - A cell whose entire content is dashes (e.g. "-", "--", "- -") -> 1 gap
        - Row-major: if EVERY cell in a row is dashes (e.g. "- \t - \t -",
          a Wiesbaden-style multi-column paste of one gap spin) the whole row
          collapses to ONE gap token, not one per cell.
        - Mixed rows keep one gap per dash cell (so "12 \t -" still = 12, gap).
        - Column-major: one gap per dash cell (order there is per-column).
    """
    if order is None:
        order = _detect_order(text)

    if order not in ("row", "col"):
        raise ValueError(f"unknown order: {order}")

    lines = text.splitlines()
    has_multi = any(len(ln.split("\t")) > 1 for ln in lines)

    if not has_multi:
        tokens = _collect_single_column(lines)
    elif order == "row":
        tokens = _collect_multi_row_major(lines)
    else:
        tokens = _collect_multi_col_major(lines)

    return _tokens_to_spins(tokens, auto_split=auto_split)


def parse_spins(text: str, order: str = "row") -> Tuple[List[Optional[int]], List[dict]]:
    """Backwards-compatible 2-tuple wrapper around parse_spins_full(auto_split=False)."""
    spins, errors, _ = parse_spins_full(text, order=order, auto_split=False)
    return spins, errors


def _collect_single_column(lines):
    tokens = []
    for ln_no, ln in enumerate(lines, 1):
        tok = ln.strip()
        if tok:
            tokens.append((ln_no, tok))
    return tokens


def _collect_multi_row_major(lines):
    tokens = []
    for ln_no, ln in enumerate(lines, 1):
        cells = [c.strip() for c in ln.split("\t") if c.strip()]
        if not cells:
            continue
        # If ALL cells in this row are dashes (e.g. "- \t - \t -" from a
        # Wiesbaden-style multi-column paste), the row represents ONE gap
        # spin, not multiple. Collapse to a single gap token.
        if all(GAP_RE.match(c) for c in cells):
            tokens.append((ln_no, cells[0]))
        else:
            for c in cells:
                tokens.append((ln_no, c))
    return tokens


def _collect_multi_col_major(lines):
    grid = [ln.split("\t") for ln in lines]
    max_cols = max((len(r) for r in grid), default=0)
    tokens = []
    for col_idx in range(max_cols):
        for row_idx, row in enumerate(grid):
            if col_idx < len(row):
                c = row[col_idx].strip()
                if c:
                    tokens.append((row_idx + 1, c))
    return tokens


def _tokens_to_spins(tokens, auto_split=False):
    spins: List[Optional[int]] = []
    errors: List[dict] = []
    auto_splits: List[dict] = []
    for ln_no, tok in tokens:
        if GAP_RE.match(tok):
            spins.append(None)
        elif NUM_RE.match(tok):
            n = int(tok)
            if 0 <= n <= MAX_SPIN:
                spins.append(n)
            elif auto_split:
                cands = _try_split(n)
                if len(cands) == 1:
                    for p in cands[0]:
                        spins.append(p)
                    auto_splits.append({
                        "line_no": ln_no,
                        "raw": tok,
                        "parts": cands[0],
                    })
                elif len(cands) == 0:
                    errors.append({
                        "line_no": ln_no,
                        "raw": tok,
                        "reason": f"out of range 0..{MAX_SPIN} and cannot be split",
                    })
                else:
                    opts = " or ".join(
                        "+".join(str(x) for x in c) for c in cands
                    )
                    errors.append({
                        "line_no": ln_no,
                        "raw": tok,
                        "reason": f"ambiguous: could be {opts}",
                    })
            else:
                errors.append({
                    "line_no": ln_no,
                    "raw": tok,
                    "reason": f"number out of range 0..{MAX_SPIN}",
                })
        else:
            errors.append({
                "line_no": ln_no,
                "raw": tok,
                "reason": "invalid token (expected integer or dash)",
            })
    return spins, errors, auto_splits


def build_entries(spins: List[Optional[int]]) -> List[dict]:
    """
    Convert a spin sequence into Entry specs, using OVERLAPPING pairs.

    - Each number pairs with the PREVIOUS number to form a pair, unless there
      is no previous number (start of stream).
    - A gap emits a GAP entry, but does NOT reset `last_number` — pairing
      continues across the gap.
    - Consecutive identical numbers (self-pair) are skipped (docs have no
      self-pairs).

    Examples:
        [12, 4, 32, 1]        -> 12#4, 4#32, 32#1
        [12, 4, None, 32, 1]  -> 12#4, GAP, 4#32, 32#1
        [None, 12, 4]         -> GAP, 12#4
        [12, 12, 4]           -> 12#4 (self-pair 12#12 skipped)
    """
    entries: List[dict] = []
    last_number: Optional[int] = None
    for n in spins:
        if n is None:
            entries.append({"kind": "gap", "a": None, "b": None})
        else:
            if last_number is not None and last_number != n:
                entries.append({"kind": "pair", "a": last_number, "b": n})
            last_number = n
    return entries
