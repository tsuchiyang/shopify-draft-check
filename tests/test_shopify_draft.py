"""Run with python -m unittest discover -s tests from the project root."""

from contextlib import redirect_stderr, redirect_stdout
import csv
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import shopify_draft as app


class DraftTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "products.csv"
        self.report = self.root / "review.html"
        self.output = self.root / "shopify.csv"

    def read(self, text):
        self.source.write_bytes(text.encode("utf-8"))
        return app.read_products(self.source)

    def command(self, *options):
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            return app.main([str(self.source), "--report", str(self.report), *options])

    def test_sample_keeps_eight_and_explains_four(self):
        sample = Path(__file__).resolve().parents[1] / "examples" / "catalog.csv"
        rows = app.read_products(sample)
        self.assertEqual(len(rows), 12)
        self.assertEqual([r.line for r in rows if r.issues], [4, 5, 7, 8])
        self.assertEqual([r.issues for r in rows if r.issues], [
            ("Missing price",), ("Duplicate SKU",), ("Invalid image URL",), ("Duplicate SKU",),
        ])
        exported = list(csv.DictReader(StringIO(app.shopify_products_csv(rows))))
        self.assertEqual(len(exported), 8)
        self.assertEqual(exported[1]["Description"], "Speckled clay, 300 ml")
        self.assertEqual(exported[-2]["Title"], "浅口瓷碗")
        self.assertTrue(all(row["Status"] == "draft" for row in exported))
        self.assertTrue(all(row["Published on online store"] == "false" for row in exported))
        self.assertTrue(all(row["Option1 value"] == "Default Title" for row in exported))

    def test_zero_is_valid_and_blank_is_held(self):
        rows = self.read("\ufeffPrice,SKU,Title\n0,F,Free sample\n,S,No quote\n")
        self.assertEqual(rows[0].issues, ())
        self.assertEqual(rows[1].issues, ("Missing price",))
        self.assertIn("0.00", app.shopify_products_csv(rows))

    def test_both_sides_of_a_normalized_collision_are_held(self):
        rows = self.read("SKU,Title,Price\nＡＢ-01,A,5\n ab-01 ,B,9\n")
        self.assertTrue(all("Duplicate SKU" in row.issues for row in rows))
        self.assertEqual(app.shopify_products_csv(rows), "")

    def test_suspicious_values_do_not_reach_the_output(self):
        rows = self.read("SKU,Title,Price\nA,＝SUM(B2),5\nB,@calc,5\nC,Item,1.234\nD,Item,-2\n")
        self.assertEqual(app.shopify_products_csv(rows), "")
        self.assertTrue(all(row.issues for row in rows))

    def test_report_escapes_input_and_csv_escapes_description(self):
        rows = self.read("SKU,Title,Price,Description\nS,</td><script>x</script>,20,</textarea><img>\n")
        drafts = app.shopify_products_csv(rows)
        html = app.render_report(rows, "a&b.csv", drafts)
        self.assertNotIn("<script>x</script>", html)
        self.assertNotIn("</textarea><img>", html)
        self.assertIn("&lt;/textarea&gt;&lt;img&gt;", drafts)
        self.assertIn("a&amp;b.csv", html)

    def test_missing_title_and_sku_are_both_reported(self):
        rows = self.read("SKU,Title,Price\n,,20.99\n")
        self.assertEqual(rows[0].issues, ("Missing SKU", "Missing title"))

    def test_image_checks_are_local(self):
        self.assertTrue(app.public_listing_image_url("https://images.example.org/a.jpg?v=2"))
        for url in ("http://example.org/a", "https://localhost/a", "https://127.0.0.1/a",
                    "https://[::1]/a", "https://store.local/a", "https://user@example.org/a",
                    "https://example.org:bad/a", "https://example.org:0/a", "https://example.org/a b"):
            with self.subTest(url=url):
                self.assertFalse(app.public_listing_image_url(url))

    def test_optional_image_columns_only_for_the_downloaded_rows(self):
        rows = self.read("SKU,Title,Price,Product image URL\nA,Tea,5,https://example.org/x.jpg\nB,Coffee,4,\n")
        exported = list(csv.DictReader(StringIO(app.shopify_products_csv(rows))))
        self.assertEqual(exported[0]["Image position"], "1")
        self.assertEqual(exported[1]["Product image URL"], "")
        self.assertEqual(exported[1]["Image position"], "")

    def test_handles_are_stable_across_title_and_case_changes(self):
        self.assertEqual(app.handle_for("Sku 01"), app.handle_for("SKU 01"))
        self.assertNotEqual(app.handle_for("SKU 01"), app.handle_for("SKU-01"))
        self.assertRegex(app.handle_for("红碗"), r"^wf-[a-f0-9]{12}$")

    def test_shape_errors_are_reported_before_export(self):
        for data in ("", "SKU,Title\nA,Tea\n", "SKU,Title,Price\n",
                     "SKU,Title,Price,Price\nA,Tea,2,3\n", "SKU,Title,Price\nA,Tea,5,extra\n",
                     "SKU,Title,Price,Quantity\nA,Tea,5,3\n"):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.read(data)

    def test_partial_batch_needs_an_explicit_export_choice(self):
        self.read("SKU,Title,Price\nA,Tea,5\nB,Coffee,\n")
        self.assertEqual(self.command("--csv", str(self.output)), 1)
        self.assertTrue(self.report.exists())
        self.assertFalse(self.output.exists())
        self.report = self.root / "ready-only.html"
        self.assertEqual(self.command("--csv", str(self.output), "--ready-only"), 0)
        self.assertNotIn("Coffee", self.output.read_text(encoding="utf-8"))

    def test_no_valid_products_disables_download_even_with_ready_only(self):
        self.read("SKU,Title,Price\nA,Tea,\n")
        self.assertEqual(self.command("--csv", str(self.output), "--ready-only"), 1)
        self.assertFalse(self.output.exists())
        self.assertIn('id="export" disabled', self.report.read_text(encoding="utf-8"))

    def test_existing_outputs_are_not_overwritten(self):
        self.read("SKU,Title,Price\nA,Tea,5\n")
        self.output.write_text("keep me", encoding="utf-8")
        self.assertEqual(self.command("--csv", str(self.output)), 2)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "keep me")
        self.assertFalse(self.report.exists())
        with self.assertRaises(FileExistsError):
            app.write_new(self.output, "new")

    def test_one_path_cannot_be_used_for_two_outputs(self):
        self.read("SKU,Title,Price\nA,Tea,5\n")
        self.assertEqual(self.command("--csv", str(self.report)), 2)
        self.assertFalse(self.report.exists())


if __name__ == "__main__":
    unittest.main()
