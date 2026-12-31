from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from archive.models import Batch
from archive.parsing import _try_split, build_entries, parse_spins, parse_spins_full


# Sparse/padded grid: every value sits in column 0 or column 2, but no single
# row holds more than one value.
PADDED_GRID = "19\n\t\t21\n10\n\t\t1\n20\n35\n\t\t9"

# Real multi-column paste: two values per row.
TWO_PER_ROW = "12\t4\n32\t1\n7\t19"


class ParseSpinFormatTests(SimpleTestCase):
    """Format detection (single-column vs multi-column) and traversal order."""

    def test_single_column_row_major(self):
        spins, errors = parse_spins("12\n4\n32\n1")
        self.assertEqual(errors, [])
        self.assertEqual(spins, [12, 4, 32, 1])

    def test_padded_grid_row_major(self):
        spins, errors = parse_spins(PADDED_GRID, order="row")
        self.assertEqual(errors, [])
        self.assertEqual(spins, [19, 21, 10, 1, 20, 35, 9])

    def test_padded_grid_col_major(self):
        """Regression: a sparse grid must still be treated as multi-column."""
        spins, errors = parse_spins(PADDED_GRID, order="col")
        self.assertEqual(errors, [])
        self.assertEqual(spins, [19, 10, 20, 35, 21, 1, 9])

    def test_two_cells_per_row_row_major(self):
        spins, errors = parse_spins(TWO_PER_ROW, order="row")
        self.assertEqual(errors, [])
        self.assertEqual(spins, [12, 4, 32, 1, 7, 19])

    def test_two_cells_per_row_col_major(self):
        spins, errors = parse_spins(TWO_PER_ROW, order="col")
        self.assertEqual(errors, [])
        self.assertEqual(spins, [12, 32, 7, 4, 1, 19])

    def test_ragged_rows_skip_empty_cells(self):
        spins, errors = parse_spins("12\t4\n32\n7\t19", order="col")
        self.assertEqual(errors, [])
        self.assertEqual(spins, [12, 32, 7, 4, 19])

    def test_unknown_order_raises(self):
        with self.assertRaises(ValueError):
            parse_spins(TWO_PER_ROW, order="diagonal")

    def test_unknown_order_raises_on_single_column_paste(self):
        """Order is validated up front, even when it would be ignored."""
        with self.assertRaises(ValueError):
            parse_spins("12\n4", order="diagonal")


class ParseSpinTokenTests(SimpleTestCase):
    """Token classification: numbers, gaps and error reporting."""

    def test_blank_lines_and_surrounding_whitespace_ignored(self):
        spins, errors = parse_spins("12\n\n 4 \n   \n32")
        self.assertEqual(errors, [])
        self.assertEqual(spins, [12, 4, 32])

    def test_zero_and_max_spin_accepted(self):
        spins, errors = parse_spins("0\n36")
        self.assertEqual(errors, [])
        self.assertEqual(spins, [0, 36])

    def test_dash_variants_are_gaps(self):
        for dash in ("-", "--", "–", "—"):
            with self.subTest(dash=dash):
                spins, errors = parse_spins(f"12\n{dash}\n4")
                self.assertEqual(errors, [])
                self.assertEqual(spins, [12, None, 4])

    def test_spaced_dash_variants_are_gaps(self):
        for dash in ("- -", "- -- -"):
            with self.subTest(dash=dash):
                spins, errors = parse_spins(f"12\n{dash}\n4")
                self.assertEqual(errors, [])
                self.assertEqual(spins, [12, None, 4])

    def test_gap_cells_emit_one_gap_per_cell(self):
        spins, errors = parse_spins("12\t-\n-\t4")
        self.assertEqual(errors, [])
        self.assertEqual(spins, [12, None, None, 4])

    def test_gap_position_follows_column_major_order(self):
        spins, errors = parse_spins("12\t-\n4\t1", order="col")
        self.assertEqual(errors, [])
        self.assertEqual(spins, [12, 4, None, 1])

    def test_out_of_range_number_is_an_error(self):
        spins, errors = parse_spins("12\n73\n32")
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["line_no"], 2)
        self.assertEqual(errors[0]["raw"], "73")
        self.assertIn("out of range", errors[0]["reason"])
        self.assertEqual(spins, [12, 32])

    def test_non_numeric_token_is_an_error(self):
        spins, errors = parse_spins("12\nabc\n32")
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["line_no"], 2)
        self.assertEqual(errors[0]["raw"], "abc")
        self.assertIn("invalid token", errors[0]["reason"])
        self.assertEqual(spins, [12, 32])

    def test_error_line_no_points_at_source_row_in_col_major(self):
        spins, errors = parse_spins("12\t73\n4\t1", order="col")
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["line_no"], 1)
        self.assertEqual(errors[0]["raw"], "73")
        self.assertEqual(spins, [12, 4, 1])


class BuildEntriesTests(SimpleTestCase):
    """Overlapping pair construction from a flat spin sequence."""

    def test_simple_overlap(self):
        spins, errors = parse_spins("12\n4\n32\n1")
        self.assertEqual(errors, [])
        self.assertEqual(build_entries(spins), [
            {"kind": "pair", "a": 12, "b": 4},
            {"kind": "pair", "a": 4, "b": 32},
            {"kind": "pair", "a": 32, "b": 1},
        ])

    def test_gap_does_not_reset_pairing(self):
        spins, errors = parse_spins("12\n4\n-\n32\n1")
        self.assertEqual(errors, [])
        self.assertEqual(spins, [12, 4, None, 32, 1])
        self.assertEqual(build_entries(spins), [
            {"kind": "pair", "a": 12, "b": 4},
            {"kind": "gap", "a": None, "b": None},
            {"kind": "pair", "a": 4, "b": 32},
            {"kind": "pair", "a": 32, "b": 1},
        ])

    def test_self_pair_is_skipped(self):
        spins, errors = parse_spins("12\n12\n4")
        self.assertEqual(errors, [])
        self.assertEqual(
            build_entries(spins),
            [{"kind": "pair", "a": 12, "b": 4}],
        )

    def test_leading_gap_then_pair(self):
        self.assertEqual(build_entries([None, 12, 4]), [
            {"kind": "gap", "a": None, "b": None},
            {"kind": "pair", "a": 12, "b": 4},
        ])

    def test_empty_stream_has_no_entries(self):
        self.assertEqual(build_entries([]), [])

    def test_single_number_has_no_entries(self):
        self.assertEqual(build_entries([12]), [])

    def test_only_self_pairs_has_no_entries(self):
        self.assertEqual(build_entries([12, 12]), [])

    def test_gap_cell_in_grid_becomes_gap_entry(self):
        spins, errors = parse_spins("12\t4\n-\t1")
        self.assertEqual(errors, [])
        self.assertEqual(spins, [12, 4, None, 1])
        self.assertEqual(build_entries(spins), [
            {"kind": "pair", "a": 12, "b": 4},
            {"kind": "gap", "a": None, "b": None},
            {"kind": "pair", "a": 4, "b": 1},
        ])


class AutoSplitTests(SimpleTestCase):
    """Auto-splitting out-of-range tokens and the 3-tuple parse_spins_full API."""

    def test_try_split_282(self):
        self.assertEqual(_try_split(282), [[28, 2]])

    def test_try_split_73(self):
        self.assertEqual(_try_split(73), [[7, 3]])

    def test_try_split_121_ambiguous(self):
        self.assertEqual(_try_split(121), [[1, 21], [12, 1]])

    def test_try_split_100(self):
        self.assertEqual(_try_split(100), [[10, 0]])

    def test_try_split_123456_no_split(self):
        self.assertEqual(_try_split(123456), [])

    def test_parse_spins_full_autosplit(self):
        spins, errors, auto_splits = parse_spins_full("12\n282")
        self.assertEqual(spins, [12, 28, 2])
        self.assertEqual(errors, [])
        self.assertEqual(auto_splits, [
            {"line_no": 2, "raw": "282", "parts": [28, 2]},
        ])

    def test_parse_spins_full_ambiguous_121(self):
        spins, errors, auto_splits = parse_spins_full("12\n121")
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["raw"], "121")
        self.assertIn("ambiguous", errors[0]["reason"])
        self.assertEqual(auto_splits, [])

    def test_parse_spins_full_no_autosplit_282(self):
        spins, errors, auto_splits = parse_spins_full("12\n282", auto_split=False)
        self.assertEqual(len(errors), 1)
        self.assertIn("out of range", errors[0]["reason"])
        self.assertEqual(auto_splits, [])


class DetectOrderTests(SimpleTestCase):
    """Auto-detection of row-major vs column-major reading order."""

    def test_single_column_returns_row(self):
        from archive.parsing import _detect_order
        self.assertEqual(_detect_order("12\n4\n32\n1"), "row")

    def test_wiesbaden_style_uniform_returns_row(self):
        from archive.parsing import _detect_order
        text = "\t19\n \t \t21\n10\t \t \n \t \t1"
        self.assertEqual(_detect_order(text), "row")

    def test_bad_homburg_style_many_per_row_returns_col(self):
        from archive.parsing import _detect_order
        text = "36\t10\t0\t22\t6\t25\t3\n36\t26\t35\t2\t23\t8"
        self.assertEqual(_detect_order(text), "col")

    def test_gap_only_rows_dont_trigger_col(self):
        from archive.parsing import _detect_order
        self.assertEqual(_detect_order("- -\n- -\n- -"), "row")

    def test_empty_returns_row(self):
        from archive.parsing import _detect_order
        self.assertEqual(_detect_order(""), "row")

    def test_wiesbaden_with_gaps_still_row(self):
        from archive.parsing import _detect_order
        text = "\t19\n - \t - \t - \n10\t \t \n \t \t1"
        self.assertEqual(_detect_order(text), "row")


class PdfParserTests(SimpleTestCase):
    """Uses the real PDFs placed in archive/data/."""

    def _path(self, name):
        from pathlib import Path
        return Path(__file__).resolve().parent / "data" / name

    def test_detect_bad_homburg(self):
        from .pdf_parsers import parse_pdf
        p = self._path("permanenzen-2026-12-16.pdf")
        if not p.exists():
            self.skipTest("PDF not present")
        fmt, per_page, total = parse_pdf(p)
        self.assertEqual(fmt, "bad_homburg")

    def test_detect_wiesbaden(self):
        from .pdf_parsers import parse_pdf
        p = self._path("doc.pdf")
        if not p.exists():
            self.skipTest("PDF not present")
        fmt, per_page, total = parse_pdf(p)
        self.assertEqual(fmt, "wiesbaden")

    def test_bad_homburg_coups_match(self):
        """Per-page spin counts must equal the Coups printed in sidebar."""
        from .pdf_parsers import parse_pdf
        p = self._path("permanenzen-2026-12-16.pdf")
        if not p.exists():
            self.skipTest("PDF not present")
        _, per_page, _ = parse_pdf(p)
        # Counts excluding gaps (dashes) — Coups only counts real spins
        non_gap_counts = [sum(1 for s in page if s is not None) for page in per_page]
        self.assertEqual(non_gap_counts, [254, 247, 362, 324])

    def test_wiesbaden_coups_match(self):
        """Total non-gap spins must equal 264 (Coups in Statistiken)."""
        from .pdf_parsers import parse_pdf
        p = self._path("doc.pdf")
        if not p.exists():
            self.skipTest("PDF not present")
        _, per_page, total = parse_pdf(p)
        non_gap = sum(1 for s in total if s is not None)
        self.assertEqual(non_gap, 264)


@override_settings(SECURE_SSL_REDIRECT=False)
class CsrfEnforcementTests(TestCase):
    """Verify CSRF is now enforced on the API write endpoints."""

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.user = User.objects.create_user(
            username="csrftest", password="csrftestpass"
        )
        self.client = Client(enforce_csrf_checks=True)
        # Log in via POST with a valid CSRF token
        self.client.get("/login/")
        token = self.client.cookies["csrftoken"].value
        self.client.post(
            "/login/",
            {
                "username": "csrftest",
                "password": "csrftestpass",
                "csrfmiddlewaretoken": token,
            },
        )
        # Django rotates the CSRF token on login; read the new one
        self.csrf_token = self.client.cookies["csrftoken"].value

    def test_create_without_csrf_returns_403(self):
        response = self.client.post(
            "/api/batches/create/",
            data='{"date":"2026-12-27","label":"csrf-test"}',
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)

    def test_create_with_csrf_returns_200(self):
        response = self.client.post(
            "/api/batches/create/",
            data='{"date":"2026-12-27","label":"csrf-test"}',
            content_type="application/json",
            HTTP_X_CSRFTOKEN=self.csrf_token,
        )
        self.assertEqual(response.status_code, 200)

    def test_delete_without_csrf_returns_403(self):
        batch = Batch.objects.create(
            date=timezone.localdate(), label="csrf-delete-test"
        )
        response = self.client.delete(f"/api/batches/{batch.id}/delete/")
        self.assertEqual(response.status_code, 403)

    def test_delete_with_csrf_returns_200(self):
        batch = Batch.objects.create(
            date=timezone.localdate(), label="csrf-delete-test"
        )
        response = self.client.delete(
            f"/api/batches/{batch.id}/delete/",
            HTTP_X_CSRFTOKEN=self.csrf_token,
        )
        self.assertEqual(response.status_code, 200)


@override_settings(SECURE_SSL_REDIRECT=False, LOGIN_MAX_ATTEMPTS=3, LOGIN_WINDOW_SECONDS=60)
class LoginRateLimitTests(TestCase):
    """Verify login rate limiting per IP."""

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.user = User.objects.create_user(
            username="ratetest", password="ratetestpass"
        )

    def test_successful_login_not_rate_limited(self):
        response = self.client.post("/login/", {
            "username": "ratetest",
            "password": "ratetestpass",
        })
        self.assertEqual(response.status_code, 302)

    def test_three_failures_then_blocked(self):
        for _ in range(3):
            response = self.client.post("/login/", {
                "username": "ratetest",
                "password": "wrong",
            })
            self.assertEqual(response.status_code, 200)
        # 4th attempt should be blocked with 429
        response = self.client.post("/login/", {
            "username": "ratetest",
            "password": "ratetestpass",
        })
        self.assertEqual(response.status_code, 429)

    def test_success_clears_failure_counter(self):
        for _ in range(2):
            self.client.post("/login/", {"username": "ratetest", "password": "wrong"})
        # Successful login clears the counter
        response = self.client.post("/login/", {
            "username": "ratetest",
            "password": "ratetestpass",
        })
        self.assertEqual(response.status_code, 302)
        # The client is authenticated now; log out so the next POSTs actually
        # reach the login view (it short-circuits to home when logged in).
        self.client.logout()
        # Now 3 more failures should be allowed before the 4th is blocked
        for _ in range(3):
            response = self.client.post("/login/", {
                "username": "ratetest", "password": "wrong",
            })
            self.assertEqual(response.status_code, 200)
        response = self.client.post("/login/", {
            "username": "ratetest", "password": "wrong",
        })
        self.assertEqual(response.status_code, 429)


@override_settings(SECURE_SSL_REDIRECT=False)
class InputValidationTests(TestCase):
    """Verify bad input returns clean 400s, not 500s."""

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.user = User.objects.create_user(
            username="valtest", password="valtestpass"
        )
        self.client.force_login(self.user)

    def test_create_with_list_body_returns_400(self):
        response = self.client.post(
            "/api/batches/create/",
            data="[]",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("JSON object", response.json().get("error", ""))

    def test_create_with_malformed_json_returns_400(self):
        response = self.client.post(
            "/api/batches/create/",
            data='{"date":',
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_create_with_int_label_returns_400(self):
        response = self.client.post(
            "/api/batches/create/",
            data='{"label": 123}',
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("label", response.json().get("error", "").lower())

    def test_create_with_int_date_returns_400(self):
        response = self.client.post(
            "/api/batches/create/",
            data='{"date": 20261227}',
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_paste_with_int_text_returns_400(self):
        batch = Batch.objects.create(date=timezone.localdate(), label="val-test")
        response = self.client.post(
            f"/api/batches/{batch.id}/paste/",
            data='{"text": 123}',
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("text", response.json().get("error", "").lower())

    def test_paste_with_empty_text_returns_400(self):
        batch = Batch.objects.create(date=timezone.localdate(), label="val-test")
        response = self.client.post(
            f"/api/batches/{batch.id}/paste/",
            data='{"text": "   "}',
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_paste_with_malformed_json_returns_400(self):
        batch = Batch.objects.create(date=timezone.localdate(), label="val-test")
        response = self.client.post(
            f"/api/batches/{batch.id}/paste/",
            data='not json',
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_pdf_parse_failure_does_not_leak_exception(self):
        """Upload a file that claims to be PDF but isn't — error must be generic."""
        from django.core.files.uploadedfile import SimpleUploadedFile
        batch = Batch.objects.create(date=timezone.localdate(), label="val-test")
        fake_pdf = SimpleUploadedFile(
            "broken.pdf",
            b"this is not a real PDF",
            content_type="application/pdf",
        )
        response = self.client.post(
            f"/api/batches/{batch.id}/upload-pdf/",
            {"file": fake_pdf},
        )
        self.assertEqual(response.status_code, 400)
        body = response.json().get("error", "")
        # Must be the generic message — must NOT contain traceback/yaml/exception text
        self.assertEqual(body, "could not parse the PDF")
        self.assertNotIn("Traceback", body)
        self.assertNotIn("File", body)
