# Shopify Draft Check

Turn a supplier CSV into a reviewable list of new Shopify products. This local Python tool holds ambiguous rows, explains each problem by source line, and creates an unpublished draft CSV for the rows that pass.

[Download the interactive sample](https://github.com/tsuchiyang/shopify-draft-check/raw/refs/heads/main/examples/review.html) and open it in a browser. The sample contains 12 fictional products. Filter by **Review** to see a missing price, an invalid image URL and both rows of a duplicate SKU. Download the remaining eight rows to inspect the resulting CSV.

![The local catalog report filtered to the four rows that need review](examples/review.png)

## Try it

Use Python 3.10 or newer. The program uses the standard library. Keep `report.html` next to `shopify_draft.py`.

```sh
python shopify_draft.py examples/catalog.csv --report my-review.html
```

Open `my-review.html` in a browser. Search by product, SKU or issue. The download button always exports **all ready products**, even while a filter or search is active. A report includes product data and the downloadable CSV, so keep real reports in the same trusted location as the source.

To write a CSV directly, choose new file names and opt into a partial export if the sheet has issues.

```sh
python shopify_draft.py examples/catalog.csv --report reviewed.html --csv drafts.csv --ready-only
```

For an all-or-nothing export, omit `--ready-only`. If any row needs attention, you still get the review report. Correct the original file and run the command again using new output names. Existing files are protected. Use a local filesystem that supports hard links, such as NTFS, APFS or ext4.

## Input

Use a comma-separated UTF-8 file with one new, single-variant product per row. Column order is flexible. The reader accepts a UTF-8 BOM and quoted commas. Limit each file to 10,000 product rows and 8 MiB.

| Header | What to supply |
| --- | --- |
| `SKU` | A unique text identifier. Whitespace, case and Unicode compatibility forms are normalized for duplicate detection. All matching rows wait for review. |
| `Title` | A non-empty title. |
| `Price` | A non-negative decimal with up to two decimal places, such as `0` or `24.95`. An empty price stays on hold. |
| `Description` | Optional plain text. HTML characters are escaped in the export. |
| `Product image URL` | Optional HTTPS image URL. Syntax and literal host checks run locally. Check image access separately. |

Keep only these columns in your input. Spreadsheet formula prefixes, control characters, duplicate headings and malformed row lengths are checked before export. The script preserves source order, generates stable handles from SKUs and writes UTF-8 with LF line endings.

## Import scope

The export targets **new products**. It sets `Status` to `draft`, `Published on online store` to `false`, and uses the default variant. Review the import preview in Shopify before proceeding and leave the overwrite option off for new products. Existing listings, multiple variants, inventory quantities and currency conversion need separate handling. The tool works offline and has no store credentials or store connection.

The checks and draft defaults are adapted from my WF Studio catalog workflow. The standalone report, synthetic catalog and command-line interface make that part of the workflow usable on its own. See [Shopify's product CSV reference](https://help.shopify.com/en/manual/products/import-export/using-csv).

## Tests

```sh
python -m unittest discover -s tests -v
```

A successful review returns exit code 0. Code 1 means the requested CSV was withheld while the report was created. Code 2 indicates an invalid input, output or command.

[MIT license](LICENSE)
