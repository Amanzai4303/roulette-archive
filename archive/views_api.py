import json
import logging

from django.db.models import Max, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .models import Batch, DocValue, Entry
from .parsing import parse_spins_full, build_entries

from functools import wraps
from django.http import JsonResponse as _JsonResponse

logger = logging.getLogger(__name__)

# Max number of (a, b) pairs per DocValue lookup query (SQLite expression
# tree depth limit is 1000).
_LOOKUP_CHUNK = 400


def api_login_required(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return _JsonResponse({"error": "not authenticated"}, status=401)
        return view(request, *args, **kwargs)
    return wrapped


def _json_body(request):
    """Return (data_dict, error_response).
    - Valid JSON object -> (dict, None)
    - Empty body        -> ({}, None)
    - Invalid JSON      -> (None, 400 response)
    - Non-object JSON   -> (None, 400 response)
    """
    raw = request.body or b""
    if not raw.strip():
        return {}, None
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, JsonResponse({"error": "invalid JSON body"}, status=400)
    if not isinstance(data, dict):
        return None, JsonResponse(
            {"error": "request body must be a JSON object"}, status=400
        )
    return data, None


def _get_string(data, field, max_len=None, required=False):
    """Return (value, error_response).
    - If field missing: returns ('', None) unless required=True
    - If field not a string: returns (None, 400 response)
    - If max_len set and value longer: truncates (same as previous behavior
      for label); does not error
    """
    if field not in data:
        if required:
            return None, JsonResponse(
                {"error": f"missing required field: {field}"}, status=400
            )
        return "", None
    value = data[field]
    if not isinstance(value, str):
        return None, JsonResponse(
            {"error": f"field '{field}' must be a string"}, status=400
        )
    if max_len is not None:
        value = value[:max_len]
    return value, None


def _is_editable(batch: Batch) -> bool:
    if not batch.is_closed:
        return True
    return batch.date == timezone.localdate()


def _lookup_doc_values(pairs):
    """
    pairs: iterable of (a, b). Returns (book1_map, book2_map).

    The OR-tree is built in chunks of _LOOKUP_CHUNK pairs: SQLite rejects
    expression trees deeper than 1000, and a PDF upload easily carries 1000+
    distinct pairs.
    """
    book1 = {}
    book2 = {}
    unique = list(dict.fromkeys(pairs))
    if not unique:
        return book1, book2
    for start in range(0, len(unique), _LOOKUP_CHUNK):
        q = Q()
        for a, b in unique[start:start + _LOOKUP_CHUNK]:
            q |= Q(a=a, b=b)
        for dv in DocValue.objects.filter(q):
            if dv.doc == "book1":
                book1[(dv.a, dv.b)] = dv.value
            elif dv.doc == "book2":
                book2[(dv.a, dv.b)] = dv.value
    return book1, book2


@api_login_required
@require_http_methods(["GET"])
def api_batch_list(request):
    date_str = request.GET.get("date")
    if date_str:
        try:
            from datetime import date as _date
            y, m, d = map(int, date_str.split("-"))
            parsed = _date(y, m, d)
        except Exception:
            return JsonResponse({"error": "invalid date, use YYYY-MM-DD"}, status=400)
        qs = Batch.objects.filter(date=parsed)
    else:
        qs = Batch.objects.filter(date=timezone.localdate())
    batches = list(qs[:200])
    return JsonResponse({
        "batches": [
            {
                "id": b.id,
                "date": b.date.isoformat(),
                "label": b.label,
                "is_closed": b.is_closed,
                "entry_count": b.entries.count(),
            }
            for b in batches
        ]
    })


@api_login_required
@require_http_methods(["POST"])
def api_batch_create(request):
    data, err = _json_body(request)
    if err:
        return err

    date_str = data.get("date")
    if date_str is not None and not isinstance(date_str, str):
        return JsonResponse({"error": "field 'date' must be a string"}, status=400)

    if date_str:
        try:
            from datetime import date as _date
            y, m, d = map(int, date_str.split("-"))
            batch_date = _date(y, m, d)
        except Exception:
            return JsonResponse({"error": "invalid date, use YYYY-MM-DD"}, status=400)
    else:
        batch_date = timezone.localdate()

    label, err = _get_string(data, "label", max_len=120)
    if err:
        return err
    label = label.strip()

    batch = Batch.objects.create(date=batch_date, label=label)
    return JsonResponse({
        "id": batch.id,
        "date": batch.date.isoformat(),
        "label": batch.label,
        "is_closed": batch.is_closed,
    })


@api_login_required
@require_http_methods(["GET"])
def api_batch_detail(request, batch_id):
    batch = get_object_or_404(Batch, pk=batch_id)
    entries = list(batch.entries.order_by("position"))

    # Look up doc values for all pair entries in one query
    pair_keys = [(e.a, e.b) for e in entries if e.kind == Entry.KIND_PAIR]
    book1, book2 = _lookup_doc_values(pair_keys)

    rows = []
    for e in entries:
        if e.kind == Entry.KIND_GAP:
            rows.append({"position": e.position, "kind": "gap"})
        else:
            rows.append({
                "position": e.position,
                "kind": "pair",
                "a": e.a,
                "b": e.b,
                "book1": book1.get((e.a, e.b)),
                "book2": book2.get((e.a, e.b)),
            })

    return JsonResponse({
        "id": batch.id,
        "date": batch.date.isoformat(),
        "label": batch.label,
        "is_closed": batch.is_closed,
        "editable": _is_editable(batch),
        "entries": rows,
    })


@api_login_required
@require_http_methods(["POST"])
def api_batch_paste(request, batch_id):
    batch = get_object_or_404(Batch, pk=batch_id)
    if not _is_editable(batch):
        return JsonResponse({"error": "batch is locked (closed on a previous day)"}, status=400)

    data, err = _json_body(request)
    if err:
        return err

    text, err = _get_string(data, "text")
    if err:
        return err
    if not text.strip():
        return JsonResponse({"error": "no text provided"}, status=400)

    dry_run = bool(data.get("dry_run", False))

    try:
        spins, parse_errors, auto_splits = parse_spins_full(text, auto_split=True)
    except ValueError as e:
        return JsonResponse({"error": str(e)}, status=400)

    if parse_errors:
        return JsonResponse(
            {"error": "parse failed", "parse_errors": parse_errors},
            status=400,
        )

    entries_spec = build_entries(spins)

    if dry_run:
        pair_keys = [(s["a"], s["b"]) for s in entries_spec if s["kind"] == "pair"]
        book1, book2 = _lookup_doc_values(pair_keys)
        enriched = []
        for s in entries_spec:
            if s["kind"] == "gap":
                enriched.append(s)
            else:
                enriched.append({
                    **s,
                    "book1": book1.get((s["a"], s["b"])),
                    "book2": book2.get((s["a"], s["b"])),
                })
        return JsonResponse({
            "dry_run": True,
            "spins": spins,
            "entries": enriched,
            "count": len(entries_spec),
            "auto_splits": auto_splits,
        })

    last_pos = batch.entries.aggregate(m=Max("position"))["m"]
    start = 0 if last_pos is None else last_pos + 1

    objs = [
        Entry(
            batch=batch,
            position=start + i,
            kind=spec["kind"],
            a=spec.get("a"),
            b=spec.get("b"),
        )
        for i, spec in enumerate(entries_spec)
    ]
    Entry.objects.bulk_create(objs)

    return JsonResponse({
        "dry_run": False,
        "created": len(objs),
        "spins_parsed": len(spins),
        "auto_splits": auto_splits,
    })


@api_login_required
@require_http_methods(["POST"])
def api_batch_upload_pdf(request, batch_id):
    """
    Parse an uploaded permanenz PDF (Bad Homburg or Wiesbaden) and append the
    resulting entries to the batch — same entry-building rules as the paste
    endpoint.  GET ?dry_run=true returns the preview without saving.
    """
    import tempfile
    from pathlib import Path

    from .parsing import build_entries
    from .pdf_parsers import parse_pdf

    batch = get_object_or_404(Batch, pk=batch_id)
    if not _is_editable(batch):
        return JsonResponse({"error": "batch is locked"}, status=400)

    if "file" not in request.FILES:
        return JsonResponse(
            {"error": "no file uploaded (field name must be 'file')"}, status=400
        )
    upload = request.FILES["file"]
    if not upload.name.lower().endswith(".pdf"):
        return JsonResponse({"error": "only .pdf files accepted"}, status=400)

    dry_run = request.GET.get("dry_run") == "true"

    # pdfplumber wants a path (or file object); spool the upload to disk.
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        for chunk in upload.chunks():
            tmp.write(chunk)
        tmp_path = Path(tmp.name)

    try:
        try:
            fmt, per_page, total = parse_pdf(tmp_path)
        except Exception:  # pdfplumber / pdfminer raise many types
            logger.exception(
                "PDF parse failed for batch %s (uploaded file: %s)",
                batch_id, upload.name,
            )
            return JsonResponse({"error": "could not parse the PDF"}, status=400)
    finally:
        tmp_path.unlink(missing_ok=True)

    if not total:
        return JsonResponse({"error": "no spins found in PDF"}, status=400)

    entries_spec = build_entries(total)
    pair_keys = [(s["a"], s["b"]) for s in entries_spec if s["kind"] == "pair"]
    book1, book2 = _lookup_doc_values(pair_keys)
    enriched = []
    for s in entries_spec:
        if s["kind"] == "gap":
            enriched.append(s)
        else:
            enriched.append({
                **s,
                "book1": book1.get((s["a"], s["b"])),
                "book2": book2.get((s["a"], s["b"])),
            })

    page_counts = [len(p) for p in per_page]

    if dry_run:
        return JsonResponse({
            "dry_run": True,
            "source_format": fmt,
            "spins": total,
            "page_counts": page_counts,
            "pages_parsed": len(per_page),
            "entries": enriched,
            "count": len(enriched),
            "auto_splits": [],
        })

    last_pos = batch.entries.aggregate(m=Max("position"))["m"]
    start = 0 if last_pos is None else last_pos + 1
    objs = [
        Entry(
            batch=batch,
            position=start + i,
            kind=spec["kind"],
            a=spec.get("a"),
            b=spec.get("b"),
        )
        for i, spec in enumerate(entries_spec)
    ]
    Entry.objects.bulk_create(objs)

    return JsonResponse({
        "dry_run": False,
        "source_format": fmt,
        "pages_parsed": len(per_page),
        "page_counts": page_counts,
        "spins_parsed": len(total),
        "created": len(objs),
    })


@api_login_required
@require_http_methods(["POST"])
def api_batch_close(request, batch_id):
    batch = get_object_or_404(Batch, pk=batch_id)
    batch.is_closed = True
    batch.save(update_fields=["is_closed"])
    return JsonResponse({
        "id": batch.id,
        "is_closed": batch.is_closed,
        "editable": _is_editable(batch),
    })


@api_login_required
@require_http_methods(["DELETE"])
def api_batch_delete(request, batch_id):
    batch = get_object_or_404(Batch, pk=batch_id)
    batch.delete()
    return JsonResponse({"deleted": True, "id": batch_id})
