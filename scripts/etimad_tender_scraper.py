#!/usr/bin/env python3
"""Scrape tender detail pages from tenders.etimad.sa using Playwright.

Example:
    python scripts/etimad_tender_scraper.py \
        --tender-id aqoqwMAkw58xV34YQzeObQ== \
        --output tenders.json
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Scrape public tender details from etimad.sa. "
            "Requires Playwright (pip install playwright && playwright install chromium)."
        )
    )
    parser.add_argument(
        "--tender-id",
        action="append",
        default=[],
        help="Single STenderId value. Repeat this flag for multiple tenders.",
    )
    parser.add_argument(
        "--ids-file",
        type=Path,
        help="Text file containing one STenderId per line.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("etimad_tenders.json"),
        help="Output path. Extension controls format: .json (default) or .csv.",
    )
    parser.add_argument(
        "--headful",
        action="store_true",
        help="Run browser in headful mode (default is headless).",
    )
    parser.add_argument(
        "--timeout-ms",
        type=int,
        default=90_000,
        help="Timeout per page navigation in milliseconds.",
    )
    return parser.parse_args()


def load_tender_ids(args: argparse.Namespace) -> list[str]:
    tender_ids = [item.strip() for item in args.tender_id if item and item.strip()]

    if args.ids_file:
        if not args.ids_file.exists():
            raise FileNotFoundError(f"IDs file not found: {args.ids_file}")
        for line in args.ids_file.read_text(encoding="utf-8").splitlines():
            value = line.strip()
            if value and not value.startswith("#"):
                tender_ids.append(value)

    deduplicated: list[str] = []
    seen: set[str] = set()
    for tender_id in tender_ids:
        if tender_id not in seen:
            seen.add(tender_id)
            deduplicated.append(tender_id)

    if not deduplicated:
        raise ValueError("No tender IDs provided. Use --tender-id or --ids-file.")

    return deduplicated


def scrape_tenders(tender_ids: list[str], timeout_ms: int, headful: bool) -> list[dict[str, Any]]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - runtime dependency
        raise RuntimeError(
            "Playwright is not installed. Run: pip install playwright && playwright install chromium"
        ) from exc

    results: list[dict[str, Any]] = []

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=not headful)
        context = browser.new_context(locale="ar-SA")
        page = context.new_page()
        page.set_default_timeout(timeout_ms)

        for tender_id in tender_ids:
            encoded_id = quote_plus(tender_id)
            url = (
                "https://tenders.etimad.sa/Tender/DetailsForVisitor"
                f"?STenderId={encoded_id}"
            )

            payload: dict[str, Any] = {
                "tender_id": tender_id,
                "url": url,
            }

            try:
                page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                page.wait_for_timeout(2_000)

                extraction = page.evaluate(
                    """
                    () => {
                      const clean = (value) => (value || "")
                        .replace(/\u00a0/g, " ")
                        .replace(/\s+/g, " ")
                        .trim();

                      const title = clean(
                        document.querySelector("h1, h2, .page-title, .title")?.textContent || ""
                      );

                      const keyValue = [];
                      const seen = new Set();

                      const pushPair = (label, value) => {
                        const cleanLabel = clean(label);
                        const cleanValue = clean(value);
                        if (!cleanLabel || !cleanValue) return;
                        const hash = `${cleanLabel}||${cleanValue}`;
                        if (seen.has(hash)) return;
                        seen.add(hash);
                        keyValue.push({ label: cleanLabel, value: cleanValue });
                      };

                      document.querySelectorAll("table tr").forEach((row) => {
                        const headers = [...row.querySelectorAll("th")].map((x) => clean(x.textContent));
                        const cells = [...row.querySelectorAll("td")].map((x) => clean(x.textContent));

                        if (headers.length === 1 && cells.length === 1) {
                          pushPair(headers[0], cells[0]);
                        } else if (cells.length >= 2 && headers.length === 0) {
                          for (let i = 0; i < cells.length - 1; i += 2) {
                            pushPair(cells[i], cells[i + 1]);
                          }
                        }
                      });

                      document.querySelectorAll("dl").forEach((dl) => {
                        const dts = [...dl.querySelectorAll("dt")];
                        const dds = [...dl.querySelectorAll("dd")];
                        const count = Math.min(dts.length, dds.length);
                        for (let i = 0; i < count; i += 1) {
                          pushPair(dts[i].textContent, dds[i].textContent);
                        }
                      });

                      document.querySelectorAll(".form-group, .field, .form-row").forEach((node) => {
                        const label = node.querySelector("label");
                        const value = node.querySelector("span, div, p");
                        if (label && value) {
                          pushPair(label.textContent, value.textContent);
                        }
                      });

                      const tables = [...document.querySelectorAll("table")].map((table, index) => {
                        const rows = [...table.querySelectorAll("tr")].map((row) =>
                          [...row.querySelectorAll("th, td")].map((x) => clean(x.textContent)).filter(Boolean)
                        ).filter((row) => row.length > 0);
                        return { index, rows };
                      }).filter((table) => table.rows.length > 0);

                      const attachments = [...document.querySelectorAll("a[href]")]
                        .map((link) => ({
                          text: clean(link.textContent),
                          href: link.href,
                        }))
                        .filter((x) => x.href && /download|attachment|pdf|doc|xls|zip/i.test(x.href) || /مرفق|تحميل/i.test(x.text));

                      return {
                        page_title: title,
                        key_value: keyValue,
                        tables,
                        attachments,
                        captured_at: new Date().toISOString(),
                      };
                    }
                    """
                )

                payload.update(extraction)
                payload["status"] = "ok"
            except Exception as exc:  # pragma: no cover - network/browser runtime
                payload["status"] = "error"
                payload["error"] = str(exc)

            results.append(payload)

        context.close()
        browser.close()

    return results


def write_json(output_path: Path, rows: list[dict[str, Any]]) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")


def write_csv(output_path: Path, rows: list[dict[str, Any]]) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "tender_id",
                "url",
                "status",
                "page_title",
                "captured_at",
                "key_value_json",
                "tables_json",
                "attachments_json",
                "error",
            ],
        )
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    "tender_id": row.get("tender_id", ""),
                    "url": row.get("url", ""),
                    "status": row.get("status", ""),
                    "page_title": row.get("page_title", ""),
                    "captured_at": row.get("captured_at", ""),
                    "key_value_json": json.dumps(row.get("key_value", []), ensure_ascii=False),
                    "tables_json": json.dumps(row.get("tables", []), ensure_ascii=False),
                    "attachments_json": json.dumps(row.get("attachments", []), ensure_ascii=False),
                    "error": row.get("error", ""),
                }
            )


def main() -> int:
    args = parse_args()

    try:
        tender_ids = load_tender_ids(args)
        rows = scrape_tenders(tender_ids, timeout_ms=args.timeout_ms, headful=args.headful)

        suffix = args.output.suffix.lower()
        if suffix == ".csv":
            write_csv(args.output, rows)
        else:
            write_json(args.output, rows)

        print(f"Saved {len(rows)} tender record(s) to {args.output}")
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
