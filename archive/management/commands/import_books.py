import re
from pathlib import Path

import pdfplumber
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from archive.models import DocValue

# Matches lines like: "0=32    1"  (tolerates leading/trailing spaces and 1+ spaces/tabs before value)
LINE_RE = re.compile(r"^\s*(\d+)\s*=\s*(\d+)\s+(\d+)\s*$")
PAIR_RE = re.compile(r"^(\d+)=(\d+)$")

EXPECTED_ROWS = 1332

# PDFs ship inside the app (archive/data/), independent of the current working dir.
DATA_DIR = Path(__file__).resolve().parents[2] / "data"

# Known source-PDF typos, corrected at parse time.
# Evidence: 7#21 is the only pair missing from Book2's 1332-pair grid,
# and page 6 prints "2=21  14" inside the a=7 block where "7=21  14"
# belongs (circular distance 7->21 = 14 matches). Page 3 already has
# the correct "2=21  18".
KNOWN_FIXES = {
    "book2": {(2, 21, 14): (7, 21, 14)},  # (a, b, value) -> (a, b, value)
}


def _extract_from_page(page):
    """Try extract_text first; fall back to extract_words grouped by y-coordinate."""
    text = page.extract_text() or ""
    rows = []
    for line in text.splitlines():
        m = LINE_RE.match(line)
        if m:
            rows.append((int(m.group(1)), int(m.group(2)), int(m.group(3))))
    if rows:
        return rows

    # Fallback: extract_words + group by top coordinate
    words = page.extract_words() or []
    by_y = {}
    for w in words:
        y = round(w["top"], 1)
        by_y.setdefault(y, []).append(w)

    for y in sorted(by_y):
        ws = sorted(by_y[y], key=lambda w: w["x0"])
        if len(ws) >= 2:
            m = PAIR_RE.match(ws[0]["text"])
            if m and ws[1]["text"].isdigit():
                rows.append((int(m.group(1)), int(m.group(2)), int(ws[1]["text"])))
    return rows


def parse_pdf(path: Path):
    rows = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            rows.extend(_extract_from_page(page))
    return rows


class Command(BaseCommand):
    help = "Import Book1.pdf and Book2.pdf into DocValue (idempotent per book)."

    def add_arguments(self, parser):
        parser.add_argument("--book1", default=str(DATA_DIR / "Book1.pdf"))
        parser.add_argument("--book2", default=str(DATA_DIR / "Book2.pdf"))
        parser.add_argument("--force", action="store_true",
                            help="Skip the 1332-row sanity check.")

    def handle(self, *args, **opts):
        book1_path = Path(opts["book1"])
        book2_path = Path(opts["book2"])

        # 1. Parse both first, before touching the DB.
        parsed = {}
        for doc_key, path in [("book1", book1_path), ("book2", book2_path)]:
            if not path.exists():
                raise CommandError(f"{doc_key}: file not found: {path.resolve()}")
            raw = parse_pdf(path)
            fixes = KNOWN_FIXES.get(doc_key, {})
            fixed_count = 0
            new_raw = []
            for a, b, v in raw:
                if (a, b, v) in fixes:
                    a, b, v = fixes[(a, b, v)]
                    fixed_count += 1
                new_raw.append((a, b, v))
            if fixed_count:
                self.stdout.write(f"{doc_key}: applied {fixed_count} known fix(es)")
            raw = new_raw
            deduped = {}
            for a, b, v in raw:
                if (a, b) in deduped and deduped[(a, b)] != v:
                    raise CommandError(
                        f"{doc_key}: conflicting values for {a}#{b}: "
                        f"{deduped[(a, b)]} vs {v}"
                    )
                deduped[(a, b)] = v
            self.stdout.write(
                f"{doc_key}: parsed {len(raw)} lines, deduped to {len(deduped)} unique pairs"
            )
            if len(deduped) != EXPECTED_ROWS and not opts["force"]:
                raise CommandError(
                    f"{doc_key}: expected {EXPECTED_ROWS} unique pairs, got {len(deduped)}. "
                    "Re-run with --force to import anyway."
                )
            parsed[doc_key] = deduped

        # 2. Atomically replace rows per book.
        with transaction.atomic():
            for doc_key, deduped in parsed.items():
                DocValue.objects.filter(doc=doc_key).delete()
                DocValue.objects.bulk_create([
                    DocValue(doc=doc_key, a=a, b=b, value=v)
                    for (a, b), v in deduped.items()
                ])
                self.stdout.write(self.style.SUCCESS(
                    f"{doc_key}: inserted {len(deduped)} rows"
                ))

        # 3. Final summary
        b1 = DocValue.objects.filter(doc="book1").count()
        b2 = DocValue.objects.filter(doc="book2").count()
        self.stdout.write(self.style.SUCCESS(
            f"Totals - book1: {b1}, book2: {b2}, sum: {b1 + b2}"
        ))
