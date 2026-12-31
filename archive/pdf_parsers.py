"""
Permanenz PDF parsers for the two casino sheet layouts.

Both layouts are read COLUMN-MAJOR: every visual spin column is read
top-to-bottom, then the next column to the right.

Bad Homburg (permanenzen-YYYY-MM-DD.pdf)
    A ruled table of 5-7 cell columns (each ~42pt wide) x 55 rows.  A cell
    holds one value, or two values side by side; a value is either a number
    (0-36) or a dash (gap).  The cell columns are taken from the page's
    vertical border rules (page.rects).  The spin grid sits left of the
    sidebar (which starts at the "Coups" token and holds the per-number
    histogram / statistics: 0..36 labels plus their counts - those must
    never be mistaken for spins).

Wiesbaden (doc.pdf)
    Three blocks of "N Z R" columns side by side.  Each block is one visual
    column group: a row holds at most one number per group, dashes fill the
    remaining colour columns.  Read group 1 top-down, then group 2, group 3.

Both parsers skip the page header (Datum / Tisch / Spieltag ...) and the
footer (Bad Homburg: the "Damit ... Zutritt ab 18 Jahren" disclaimer line,
which prints numbers like 27 or 18; Wiesbaden: the "Statistiken" table and
the company address block, which prints "Kurhausplatz 1").
"""

import re
from pathlib import Path

import pdfplumber

GAP_RE = re.compile(r"^[-–—]+$")

MAX_SPIN = 36

# Sentinel: token is neither a spin nor a gap dash.
NOT_A_SPIN = object()
# A dash token becomes a gap (None).
GAP = None

# --- Bad Homburg markers ----------------------------------------------------

_BAD_HOMBURG_HEADER_TOKENS = (
    "Tisch", "Spieltag", "Beginn:", "Ende:",
    "Datum Druck:", "Seite:", "Spielbank", "Permanenz",
)
_BAD_HOMBURG_FOOTER_TOKENS = ("Damit", "Zutritt")

# --- Wiesbaden markers ------------------------------------------------------

_WIESBADEN_HEADER_TOKENS = (
    "Gewinnzahlen", "Datum:", "Tisch:", "Spielbank",
    "Wiesbaden", "Permanenzen", "Willkommen", "im", "Club",
)
# "Häufigk:" is extracted as "HΣufigk:" (the PDF encodes ä with a symbol font).
_WIESBADEN_FOOTER_TOKENS = (
    "Statistiken", "Zahlen:", "Häufigk:", "HΣufigk:", "Rot:", "Schwarz:",
    "Kurhausplatz", "GmbH", "Telefax:", "E-Mail:", "Seite",
)

# Row pitch is ~11.4pt (Wiesbaden) / ~11.5pt (Bad Homburg), so a row cluster
# tolerance has to stay well below that — 15pt chains every row together.
_ROW_TOLERANCE = 5.0

# Sub-column pitch inside a Bad Homburg cell is ~20.5pt, so the x-cluster
# fallback must stay below that to keep sub-columns apart.
_BAD_HOMBURG_X_CLUSTER_FALLBACK = 10.0
# Wiesbaden "N Z R" sub-columns are ~28pt apart.
_WIESBADEN_X_CLUSTER = 40.0
_WIESBADEN_GROUP_MERGE = 100.0


def detect_format(text: str) -> str:
    """
    Detect which casino PDF format this is by scanning the first page's
    text for distinctive markers. Returns "bad_homburg" or "wiesbaden".
    Raises ValueError if neither matches.

    Wiesbaden is checked first: its header reads "Spielbank Wiesbaden
    Permanenzen / Tisch:Tisch 4", which also contains the substrings
    "Permanenz" and "Tisch" that mark a Bad Homburg sheet.
    """
    low = (text or "").lower()
    if "spielbank wiesbaden" in low or "wiesbaden" in low or "gewinnzahlen" in low:
        return "wiesbaden"
    if "spielbank bad homburg" in low or ("permanenz" in low and "tisch" in low):
        return "bad_homburg"
    raise ValueError("unrecognized PDF format — neither Bad Homburg nor Wiesbaden")


def _top(tok):
    """Top edge of a pdfplumber word (pdfplumber calls it 'top', not 'y0')."""
    return tok["top"] if "top" in tok else tok["y0"]


def _bottom(tok):
    """Bottom edge of a pdfplumber word ('bottom' is the 'y1' alias)."""
    return tok["bottom"] if "bottom" in tok else tok["y1"]


def _cluster(values, threshold):
    """
    Cluster a list of floats. Sort ascending, start new cluster when
    the gap to the previous value exceeds `threshold`.
    Returns list of (center, [values]) tuples sorted by center.
    """
    if not values:
        return []
    s = sorted(values)
    clusters = [[s[0]]]
    for v in s[1:]:
        if v - clusters[-1][-1] > threshold:
            clusters.append([v])
        else:
            clusters[-1].append(v)
    return [(sum(c) / len(c), c) for c in clusters]


def _spin_of(text):
    """int spin for 0..36, GAP (None) for a dash token, else NOT_A_SPIN."""
    t = (text or "").strip()
    if t.isascii() and t.isdigit():
        n = int(t)
        if 0 <= n <= MAX_SPIN:
            return n
        return NOT_A_SPIN
    if GAP_RE.match(t):
        return GAP
    return NOT_A_SPIN


def _find_filters_bad_homburg(page):
    """
    Determine (y_min, y_max, x_max) to keep only spin tokens on this page.
    Header ends after "Tisch"/"Spieltag"/"Beginn:"/"Ende:"/"Datum Druck:"/"Seite:".
    Footer starts at "Damit"/"Zutritt".
    Sidebar starts at "Coups" (x0 of that token).
    """
    words = page.extract_words()
    h, w = page.height, page.width

    y_max = h
    for tok in words:
        if tok["text"] in _BAD_HOMBURG_FOOTER_TOKENS:
            y_max = min(y_max, _top(tok))

    # Only header markers above the footer count, so a footer word that is
    # also a header marker cannot collapse the spin area.
    y_min = 0.0
    for tok in words:
        if tok["text"] in _BAD_HOMBURG_HEADER_TOKENS and _bottom(tok) <= y_max:
            y_min = max(y_min, _bottom(tok))

    x_max = w
    for tok in words:
        if tok["text"] == "Coups":
            x_max = min(x_max, tok["x0"])
    return y_min, y_max, x_max


def _find_filters_wiesbaden(page):
    """
    Header ends after "Gewinnzahlen"/"Datum:"/"Tisch:".
    Footer starts at "Statistiken" (or below it).
    No x filter needed — all 3 groups fit within normal x range.
    """
    words = page.extract_words()
    h = page.height

    y_max = h
    for tok in words:
        if tok["text"] in _WIESBADEN_FOOTER_TOKENS:
            y_max = min(y_max, _top(tok))

    # The address block in the footer repeats "Spielbank" / "Wiesbaden", so
    # header markers below the footer boundary must be ignored.
    y_min = 0.0
    for tok in words:
        if tok["text"] in _WIESBADEN_HEADER_TOKENS and _bottom(tok) <= y_max:
            y_min = max(y_min, _bottom(tok))
    return y_min, y_max


def _cell_columns(page):
    """
    x-bands [(left, right), ...] of the ruled table cells on this page.

    Bad Homburg sheets are drawn as thin vertical border rects (width < 2pt,
    height = one row).  Each cell boundary is drawn twice (right edge of
    cell N, left edge of cell N+1), so borders closer than 2pt are merged.
    Returns [] when the page carries no usable ruling lines.
    """
    borders = sorted(
        r["x0"] for r in page.rects
        if r["width"] < 2.0 and r["height"] > 5.0
    )
    merged = []
    for x in borders:
        if merged and x - merged[-1][-1] <= 2.0:
            merged[-1].append(x)
        else:
            merged.append([x])
    edges = [sum(g) / len(g) for g in merged]
    if len(edges) < 2:
        return []
    return [(edges[i], edges[i + 1]) for i in range(len(edges) - 1)]


def _spin_tokens(page, y_min, y_max, x_max=None):
    """All spin tokens on the page as (x0, x1, top, spin) tuples."""
    tokens = []
    for tok in page.extract_words():
        top = _top(tok)
        if top < y_min or top >= y_max:
            continue
        if x_max is not None and tok["x0"] >= x_max:
            continue
        spin = _spin_of(tok["text"])
        if spin is NOT_A_SPIN:
            continue
        tokens.append((tok["x0"], tok["x1"], top, spin))
    return tokens


def _rows(tokens, tolerance=_ROW_TOLERANCE):
    """Group tokens into visual rows (same top within tolerance), top-down."""
    ordered = sorted(tokens, key=lambda t: t[2])
    rows = []
    for tok in ordered:
        if rows and tok[2] - rows[-1][0] <= tolerance:
            rows[-1][1].append(tok)
        else:
            rows.append((tok[2], [tok]))
    for _, row in rows:
        row.sort(key=lambda t: t[0])
    return [row for _, row in rows]


def _assign_columns(tokens, bands):
    """
    Split spin tokens into visual columns, left to right.

    `bands` are the ruled cell columns (x_left, x_right); a token belongs to
    the band holding its horizontal centre.  Without ruling lines the tokens
    are clustered on x0 instead.
    """
    if not tokens:
        return []
    if not bands:
        centers = [c for c, _ in _cluster([t[0] for t in tokens],
                                          _BAD_HOMBURG_X_CLUSTER_FALLBACK)]
        buckets = [[] for _ in centers]
        for tok in tokens:
            i = min(range(len(centers)), key=lambda k: abs(tok[0] - centers[k]))
            buckets[i].append(tok)
        return [b for b in buckets if b]

    buckets = [[] for _ in bands]
    for tok in tokens:
        mid = (tok[0] + tok[1]) / 2.0
        idx = None
        for i, (lo, hi) in enumerate(bands):
            if lo <= mid < hi:
                idx = i
                break
        if idx is None:
            idx = min(
                range(len(bands)),
                key=lambda i: min(abs(mid - bands[i][0]), abs(mid - bands[i][1])),
            )
        buckets[idx].append(tok)
    return [b for b in buckets if b]


def parse_bad_homburg(pdf_path: Path):
    """
    Parse a Bad Homburg permanenz PDF, column-major.

    Returns (spins_per_page, total_spins):
        spins_per_page: list of lists — one list of spins (with None gaps) per page
        total_spins:    flat concatenation of all pages in order

    Algorithm:
      1. Per page: find header/footer/sidebar boundaries.
      2. Collect spin tokens (0-36 ints and dashes).
      3. Take the visual columns from the table's vertical border rules.
         (A cell holds up to 2 values and the sub-columns inside a cell are
         only ~20pt apart, so x0 clustering cannot separate cells — the
         ruling gives exact column bands.  Cluster fallback: see
         _BAD_HOMBURG_X_CLUSTER_FALLBACK.)
      4. Sort columns left-to-right.
      5. Within each column, sort rows top-to-bottom, values inside a row
         left-to-right.
      6. Concatenate column-by-column (column-major).
      7. Dash tokens become None.

    A cell can hold two values side by side (e.g. page 1 row 1 prints two
    dashes in its first cell), and both are emitted — in left-to-right order
    — so a page yields exactly as many tokens as the sheet prints.
    """
    per_page = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            y_min, y_max, x_max = _find_filters_bad_homburg(page)
            tokens = _spin_tokens(page, y_min, y_max, x_max)
            columns = _assign_columns(tokens, _cell_columns(page))

            page_spins = []
            for col in columns:
                for row in _rows(col):
                    for tok in row:
                        page_spins.append(tok[3])
            per_page.append(page_spins)

    total = [s for page in per_page for s in page]
    return per_page, total


def _wiesbaden_groups(tokens):
    """
    Split Wiesbaden tokens into the 3 "N Z R" block groups, left to right.

    Sub-columns are clustered on x0 (~28pt pitch); a cluster whose centre is
    closer than _WIESBADEN_GROUP_MERGE to the previous cluster joins that
    group's centre, which merges the colour columns back into 3 groups.
    """
    subcols = _cluster([t[0] for t in tokens], _WIESBADEN_X_CLUSTER)
    groups = []
    for cx, _ in subcols:
        if groups and cx - groups[-1][-1] < _WIESBADEN_GROUP_MERGE:
            groups[-1].append(cx)
        else:
            groups.append([cx])

    centers = [sum(g) / len(g) for g in groups]
    buckets = [[] for _ in centers]
    for tok in tokens:
        i = min(range(len(centers)), key=lambda k: abs(tok[0] - centers[k]))
        buckets[i].append(tok)
    return [b for b in buckets if b]


def parse_wiesbaden(pdf_path: Path):
    """
    Parse a Wiesbaden permanenz PDF, column-major across the 3 N/Z/R groups.

    Returns (spins_per_page, total_spins).

    Algorithm:
      1. Per page: find header/footer boundaries.
      2. Collect spin tokens (0-36 ints and dashes).
      3. Cluster x0 -> sub-columns; merge adjacent sub-columns -> 3 groups.
      4. For each group (left -> right):
           Cluster rows by top (tolerance below the ~11.4pt row pitch).
           For each row: if any numeric token -> that number (a group holds
                        at most one number per row);
                        if all dashes -> None gap.
      5. Concatenate group-by-group (column-major).
    """
    per_page = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            y_min, y_max = _find_filters_wiesbaden(page)
            tokens = _spin_tokens(page, y_min, y_max)

            page_spins = []
            for group in _wiesbaden_groups(tokens):
                for row in _rows(group):
                    numbers = [t[3] for t in row if t[3] is not None]
                    page_spins.append(numbers[0] if numbers else GAP)
            per_page.append(page_spins)

    total = [s for page in per_page for s in page]
    return per_page, total


def parse_pdf(pdf_path: Path):
    """
    Detect format, dispatch to the right parser, return:
        (source_format, spins_per_page, total_spins)
    """
    with pdfplumber.open(pdf_path) as pdf:
        first_text = (pdf.pages[0].extract_text() or "")
    fmt = detect_format(first_text)
    if fmt == "bad_homburg":
        per_page, total = parse_bad_homburg(pdf_path)
    else:
        per_page, total = parse_wiesbaden(pdf_path)
    return fmt, per_page, total

