"""Review a product sheet locally and export clean rows as Shopify drafts."""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from html import escape
from io import StringIO
from ipaddress import ip_address
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
from unicodedata import normalize
from urllib.parse import urlsplit


REQUIRED = ("SKU", "Title", "Price")
OPTIONAL = ("Description", "Product image URL")
DRAFT_VALUES = {
    "Published on online store": "false",
    "Status": "draft",
    "Option1 name": "Title",
    "Option1 value": "Default Title",
}
COLUMNS = ("Title", "URL handle", "Description", *DRAFT_VALUES, "SKU", "Price")
MAX_ROWS = 10_000
MAX_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class Review:
    line: int
    sku: str
    title: str
    price: str
    description: str
    image: str
    issues: tuple[str, ...]


def sku_key(sku: str) -> str:
    return normalize("NFKC", sku).strip().casefold()


def handle_for(sku: str) -> str:
    """A new product keeps its handle if the title changes."""
    key = sku_key(sku)
    slug = re.sub(r"[^a-z0-9]+", "-", key).strip("-")[:48].rstrip("-")
    suffix = sha256(key.encode("utf-8")).hexdigest()[:12]
    return f"wf-{slug}-{suffix}" if slug else f"wf-{suffix}"


def public_listing_image_url(value: str) -> bool:
    """Check syntax locally. No DNS, requests, redirects or image downloads."""
    if any(char.isspace() or char in '\\<>"' or ord(char) < 32 for char in value):
        return False
    try:
        url = urlsplit(value)
        host = url.hostname
        port = url.port
    except ValueError:
        return False
    if (url.scheme != "https" or not host or url.username is not None
            or port == 0 or url.netloc.endswith(":") or url.fragment):
        return False
    host = host.rstrip(".")
    try:
        address = ip_address(host)
        return address.is_global and not address.is_multicast
    except ValueError:
        if "." not in host or host.endswith((".localhost", ".local", ".internal")):
            return False
        try:
            labels = host.encode("idna").decode("ascii").split(".")
        except UnicodeError:
            return False
        return not labels[-1].isdigit() and all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label, re.IGNORECASE)
            for label in labels
        )


def unsafe_cell(value: str) -> bool:
    if normalize("NFKC", value).lstrip().startswith(("=", "+", "-", "@")):
        return True
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def read_products(source: Path) -> list[Review]:
    if source.stat().st_size > MAX_BYTES:
        raise ValueError("The input exceeds 8 MiB. Split it into smaller files.")
    records = []
    with source.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        columns = [field.strip() for field in next(reader, [])]
        if not columns or not all(columns) or len(columns) != len(set(columns)):
            raise ValueError("Provide a single header row with unique, non-empty column names.")
        missing = [column for column in REQUIRED if column not in columns]
        if missing:
            raise ValueError("Missing columns: " + ", ".join(missing))
        extra = [name for name in columns if name not in REQUIRED + OPTIONAL]
        if extra:
            raise ValueError("Unsupported columns: " + ", ".join(extra))
        for cells in reader:
            if not cells:
                continue
            if len(cells) != len(columns):
                raise ValueError(f"Line {reader.line_num} has the wrong number of fields.")
            if len(records) == MAX_ROWS:
                raise ValueError("The input exceeds 10,000 rows. Split it into smaller files.")
            records.append((reader.line_num, dict(zip(columns, cells))))
    if not records:
        raise ValueError("The file has headings but no products.")

    counts = Counter(sku_key(row["SKU"]) for _, row in records)
    reviews = []
    for line, row in records:
        sku = row["SKU"].strip()
        title = row["Title"].strip()
        price = row["Price"].strip()
        description = row.get("Description", "").strip()
        image = row.get("Product image URL", "").strip()
        issues = []
        if not sku:
            issues.append("Missing SKU")
        elif counts[sku_key(sku)] > 1:
            issues.append("Duplicate SKU")
        if not title:
            issues.append("Missing title")
        if not price:
            issues.append("Missing price")
        elif not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,2})?", price):
            issues.append("Invalid price")
        if image and not public_listing_image_url(image):
            issues.append("Invalid image URL")
        for field, value in row.items():
            if unsafe_cell(value):
                issues.append(f"Unsafe cell in {field}")
        reviews.append(Review(line, sku, title, price, description, image, tuple(issues)))
    return reviews


def shopify_products_csv(reviews: list[Review]) -> str:
    products = [entry for entry in reviews if not entry.issues]
    if not products:
        return ""
    columns = COLUMNS
    if any(product.image for product in products):
        columns += ("Product image URL", "Image position")
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for product in products:
        row = {
            "Title": product.title,
            "URL handle": handle_for(product.sku),
            "Description": escape(product.description),
            "SKU": product.sku,
            "Price": format(Decimal(product.price), ".2f"),
            **DRAFT_VALUES,
        }
        if product.image:
            row.update({"Product image URL": product.image, "Image position": "1"})
        writer.writerow(row)
    return output.getvalue()


def render_report(reviews: list[Review], source_name: str, drafts: str) -> str:
    rows = []
    held = sum(bool(item.issues) for item in reviews)
    for item in reviews:
        state = "hold" if item.issues else "ready"
        label = "Review" if item.issues else "Ready"
        reason = " · ".join(item.issues) if item.issues else "Draft"
        price = escape(item.price or "—")
        if not item.issues:
            price = format(Decimal(item.price), ".2f")
        rows.append(
            f'<tr data-state="{state}"><td>{item.line}</td><td>{escape(item.sku or "—")}</td>'
            f'<td>{escape(item.title or "—")}</td><td>{price}</td>'
            f'<td><span class="{state}">{label}</span></td><td>{escape(reason)}</td></tr>'
        )
    values = {
        "SOURCE": escape(source_name),
        "TOTAL": str(len(reviews)),
        "READY": str(len(reviews) - held),
        "HELD": str(held),
        "ROWS": "\n".join(rows),
        "DRAFTS": escape(drafts),
        "DISABLED": "" if drafts else "disabled",
    }
    template = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
    return re.sub(r"\{\{([A-Z]+)\}\}", lambda match: values[match[1]], template)


def write_new(path: Path, content: str) -> None:
    """Publish a complete file without replacing another run or the source."""
    stream = NamedTemporaryFile(dir=path.parent, delete=False)
    pending = Path(stream.name)
    try:
        with stream:
            stream.write(content.encode("utf-8"))
        path.hardlink_to(pending)
    finally:
        pending.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="UTF-8 product CSV")
    parser.add_argument("--report", type=Path, default=Path("review.html"))
    parser.add_argument("--csv", type=Path, help="Also write a Shopify product CSV")
    parser.add_argument("--ready-only", action="store_true",
                        help="When exporting a CSV, leave out rows that need review")
    args = parser.parse_args(argv)
    if args.ready_only and not args.csv:
        parser.error("--ready-only requires --csv")
    try:
        outputs = [args.report] + ([args.csv] if args.csv else [])
        if args.csv and args.report.resolve() == args.csv.resolve():
            raise ValueError("The report and CSV need different paths.")
        for path in outputs:
            if path.exists() or path.is_symlink():
                raise ValueError(f"Output already exists: {path}. Choose a new filename.")
            if not path.parent.is_dir():
                raise ValueError(f"Output folder not found: {path.parent}")
        reviews = read_products(args.source)
        drafts = shopify_products_csv(reviews)
        ready = sum(not row.issues for row in reviews)
        write_new(args.report, render_report(reviews, args.source.name, drafts))
        print(f"{len(reviews)} products | {ready} ready | {len(reviews) - ready} to review")
        print(f"Report: {args.report}")
        if args.csv:
            if not ready:
                print("CSV withheld. No products passed the checks.", file=sys.stderr)
                return 1
            if ready != len(reviews) and not args.ready_only:
                print("CSV withheld. Correct flagged rows or rerun with --ready-only and a new report path.",
                      file=sys.stderr)
                return 1
            write_new(args.csv, drafts)
            print(f"Drafts: {args.csv}")
    except (OSError, ValueError, csv.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
