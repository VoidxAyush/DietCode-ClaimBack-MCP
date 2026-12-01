"""
pdf_parser.py -- hospital bill PDF  ->  ``hospital_bill_items`` for auditor.py

    from mcp_server.pdf_parser import extract_bill_items
    items = extract_bill_items(pdf_bytes)
    # [{"id": 1, "date": "2026-11-15",
    #   "description": "ICU Bed & Nursing Charges - Day 1", "amount_inr": 18500}, ...]

The output has exactly the shape of ``hospital_bill_items`` in
``sample_data/case_cb_204.json``, so it can be fed straight into
``auditor.detect_duplicate_bill_items``.

Contract with auditor.py (which compares ``date ==`` and ``amount_inr ==``):
  * ``date``        ISO ``YYYY-MM-DD`` string (Indian bills are read day-first).
  * ``amount_inr``  ``int`` rupees (paise are rounded; DuplicateCharge needs int).
  * Identical rows are NEVER merged or de-duplicated -- finding them is the job
    of the auditor, not the parser.

Only text-based PDFs are supported. Scanned/image-only PDFs raise
``PDFParseError`` (OCR is out of scope).

How it works (single code path, works for bordered and borderless tables):
  1. Pull word boxes per page with PyMuPDF and cluster them into visual rows.
  2. A row with a date + a trailing amount is a line item.
  3. A row with only a date is a date-group heading (applies to the rows below).
  4. A text-only row right under an item is a wrapped description line.
  5. Total / GST / discount / advance / balance rows are skipped.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import date
from typing import Dict, List, Optional

try:  # PyMuPDF >= 1.24.3 exposes ``pymupdf``; ``fitz`` is the legacy alias.
    import pymupdf as fitz
except ImportError:  # pragma: no cover
    import fitz  # type: ignore

__all__ = ["extract_bill_items", "PDFParseError"]


class PDFParseError(ValueError):
    """The PDF could not be opened or contains no extractable bill rows."""


# --------------------------------------------------------------------------- #
# Regexes
# --------------------------------------------------------------------------- #
_MONTHS = {
    m: i
    for i, m in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1
    )
}
_MON = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"

# ISO 2026-11-15 | 15/11/2026, 15-11-26, 15.11.2026 | 15-Nov-2026, 15 Nov 2026, 15 November, 2026
_DATE_RE = re.compile(
    rf"""(?<![\d/.\-])(?:
        (?P<iso_y>\d{{4}})-(?P<iso_m>\d{{1,2}})-(?P<iso_d>\d{{1,2}})
      | (?P<d1>\d{{1,2}})[/\-.](?P<m1>\d{{1,2}})[/\-.](?P<y1>\d{{4}}|\d{{2}})
      | (?P<d2>\d{{1,2}})(?:st|nd|rd|th)?[\s\-/.]+(?P<m2>{_MON})[\s\-/.,]+(?P<y2>\d{{4}}|\d{{2}})
    )(?![\d/])""",
    re.IGNORECASE | re.VERBOSE,
)

# Money token at the END of a row: optional currency, Indian (1,45,000) or
# western grouping, optional paise, optional "/-" suffix.
_AMOUNT_END_RE = re.compile(
    r"""(?P<neg>[-(])?\s*
        (?P<cur>₹|Rs\.?|INR)?\s*
        (?P<num>\d{1,3}(?:,\d{2,3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)
        \s*(?:/-)?\s*\)?\s*$""",
    re.IGNORECASE | re.VERBOSE,
)
# A money-looking token that is clearly not a bare small integer.
_RATE_TOKEN_RE = re.compile(r"^(?:₹|Rs\.?|INR)?\d[\d,]*\.\d{1,2}$|^(?:₹|Rs\.?|INR)?\d{1,3}(?:,\d{2,3})+$", re.I)
_BARE_INT_RE = re.compile(r"^\d{1,3}$")

# Rows that are totals / adjustments, not billable line items. Anchored at the
# start of the row text so real items ("Total Knee Replacement", "Room Service
# Charges") survive. Bare "total" is only treated as a summary row when the row
# carries no date of its own (see _is_summary_row).
_SUMMARY_RE = re.compile(
    r"^(?:sub\s*-?\s*total|grand\s*total|net\s+(?:payable|amount|bill)|amount\s+(?:payable|due|paid|in\s+words)"
    r"|balance|advance|deposit|discount|concession|round(?:ing)?\s*-?\s*off|[cs]?i?gst|gst|tax|refund"
    r"|paid|received|page\s+\d+)\b",
    re.IGNORECASE,
)
_TOTAL_RE = re.compile(r"^total\b", re.IGNORECASE)
# Header/metadata lines that can carry a date + digits but are not billable items
# ("Bill Date: 18/11/2026  Phone 080 2345 6789"). Deliberately narrow so that
# "Admission Charges" or "Discharge Medicines" remain valid line items.
_META_RE = re.compile(
    r"^(?:(?:bill|invoice|receipt|ip|op|uhid|mrn|reg(?:istration)?|policy|claim|pan|gstin|ref(?:erence)?)"
    r"\s*(?:no\.?|number|date|id|#)(?=\W|$)"
    r"|(?:phone|mobile|mob|tel|telephone|fax|contact|ph)\b\.?"
    r"|(?:admission|admitted|discharge|printed|generated)\s*(?:date|on|time)\b"
    r"|dob\b|date\s+of\s+(?:admission|discharge|birth|bill)\b)",
    re.IGNORECASE,
)
_SERIAL_RE = re.compile(r"^\d{1,3}[.)]?\s+(?=[A-Za-z])")
_HEADER_RE = re.compile(r"\b(description|particulars|item|service)\b.*\b(amount|total|charges?|rate)\b", re.I)


def _is_summary_row(text: str, has_date: bool) -> bool:
    probe = _SERIAL_RE.sub("", text.strip())
    if _SUMMARY_RE.match(probe) or _META_RE.match(probe):
        return True
    return (not has_date) and bool(_TOTAL_RE.match(probe))


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def _to_iso(match: "re.Match[str]") -> Optional[str]:
    """Convert a _DATE_RE match to YYYY-MM-DD (day-first). None if not a real date."""
    g = match.groupdict()
    try:
        if g["iso_y"]:
            y, m, d = int(g["iso_y"]), int(g["iso_m"]), int(g["iso_d"])
        elif g["d1"]:
            d, m, y = int(g["d1"]), int(g["m1"]), int(g["y1"])
        else:
            d, y = int(g["d2"]), int(g["y2"])
            m = _MONTHS[g["m2"][:3].lower()]
        if y < 100:
            y += 2000
        return date(y, m, d).isoformat()
    except (ValueError, KeyError):
        return None


def _parse_amount(m: "re.Match[str]") -> Optional[int]:
    """Return rupees as int; None for negative (credit/discount) amounts."""
    if m.group("neg") and m.group("neg") in "-(":
        return None
    value = float(m.group("num").replace(",", ""))
    return int(round(value))


def _is_strong_amount(m: "re.Match[str]") -> bool:
    """Has a currency symbol, a comma or a decimal point (so not just '3' in 'Page 3')."""
    return bool(m.group("cur")) or "," in m.group("num") or "." in m.group("num")


def _clean_description(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    text = text.strip(" -:|\u2013\u2014\u20b9\u00b7\u2022`")
    return text


def _strip_qty_rate(desc: str) -> str:
    """
    'Pharmacy IV Batch A 1 14,800.00'  (desc, qty, rate | amount)  -> drop 'qty rate'.
    Only strips a trailing rate token (has ',' or '.') and, if directly before it,
    a bare small integer qty. A lone trailing integer ('... Day 1') is kept.
    """
    tokens = desc.split()
    stripped_rate = False
    while tokens and _RATE_TOKEN_RE.match(tokens[-1]):
        tokens.pop()
        stripped_rate = True
    if stripped_rate and len(tokens) > 1 and _BARE_INT_RE.match(tokens[-1]):
        tokens.pop()
    return " ".join(tokens)


# --------------------------------------------------------------------------- #
# PDF -> visual rows
# --------------------------------------------------------------------------- #
class _Row:
    __slots__ = ("text", "y0", "y1")

    def __init__(self, text: str, y0: float, y1: float):
        self.text, self.y0, self.y1 = text, y0, y1


def _page_rows(page) -> List[_Row]:
    words = page.get_text("words")  # (x0, y0, x1, y1, word, block, line, wno)
    if not words:
        return []
    words = sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    rows: List[List[tuple]] = []
    ref_center = None
    for w in words:
        center = (w[1] + w[3]) / 2
        tol = max(2.0, 0.5 * (w[3] - w[1]))
        if ref_center is None or abs(center - ref_center) > tol:
            rows.append([w])
            ref_center = center
        else:
            rows[-1].append(w)
    out = []
    for r in rows:
        r.sort(key=lambda w: w[0])
        out.append(_Row(" ".join(w[4] for w in r), min(w[1] for w in r), max(w[3] for w in r)))
    return out


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def extract_bill_items(pdf_bytes: bytes) -> List[Dict]:
    """
    Parse a text-based hospital bill PDF into auditor-ready line items.

    Returns a list of ``{"id", "date", "description", "amount_inr"}`` dicts in
    document order (same shape as ``hospital_bill_items`` in case_cb_204.json).

    Raises ``PDFParseError`` if the bytes are not a readable PDF, the PDF is
    password-protected, has no text layer (scanned), or no line items are found.
    """
    if not isinstance(pdf_bytes, (bytes, bytearray, memoryview)) or not len(pdf_bytes):
        raise PDFParseError("pdf_bytes must be non-empty bytes.")

    try:
        doc = fitz.open(stream=bytes(pdf_bytes), filetype="pdf")
    except Exception as exc:  # fitz raises several error types
        raise PDFParseError(f"Could not open PDF: {exc}") from exc

    with doc:
        if doc.needs_pass:
            raise PDFParseError("PDF is password-protected.")

        items: List[Dict] = []
        carry_date: Optional[str] = None  # date heading applying to following rows
        saw_text = False

        for page in doc:
            last: Optional[Dict] = None  # item eligible for description continuation
            last_y1 = 0.0
            for row in _page_rows(page):
                saw_text = True
                text = re.sub(r"\s+", " ", row.text).strip()
                if not text:
                    continue
                if not re.search(r"\d", text) and _HEADER_RE.search(text):
                    last = None  # table header row (no digits)
                    continue

                dm = None
                for cand in _DATE_RE.finditer(text):
                    if _to_iso(cand):
                        dm = cand
                        break
                row_date = _to_iso(dm) if dm else None
                if dm:
                    # Text before the date is normally a serial number ("1", "12.");
                    # keep it only if it has letters (description-first layouts).
                    before = text[: dm.start()].strip()
                    before = before if re.search(r"[A-Za-z]", before) else ""
                    body = f"{before} {text[dm.end():]}".strip()
                else:
                    body = text

                if _is_summary_row(body, has_date=dm is not None):
                    last = None
                    continue

                am = _AMOUNT_END_RE.search(body)
                amount = None
                usable_amount = False
                if am:
                    amount = _parse_amount(am)
                    # Without a date on the row itself, demand an unmistakable amount
                    # so "Page 3" / phone-number-like lines are not read as items.
                    usable_amount = amount is not None and (row_date is not None or (
                        carry_date is not None and _is_strong_amount(am)))
                    if usable_amount and not _is_strong_amount(am):
                        prev = body[: am.start()].split()[-1:] or [""]
                        if re.fullmatch(r"\d{3,}", prev[0]):  # "...  2345 6789": phone/ID, not money
                            usable_amount = False

                # ---- line item ------------------------------------------------
                if usable_amount and (row_date or carry_date):
                    desc_raw = body[: am.start()]
                    if not dm:  # "3. ICU Bed ..." style serial under a date heading
                        desc_raw = re.sub(r"^\d{1,3}[.)]\s+(?=[A-Za-z])", "", desc_raw.strip())
                    description = _clean_description(_strip_qty_rate(_clean_description(desc_raw)))
                    if not description:
                        last = None
                        continue
                    if row_date:
                        carry_date = row_date
                    item = {
                        "id": len(items) + 1,
                        "date": row_date or carry_date,
                        "description": description,
                        "amount_inr": amount,
                    }
                    items.append(item)
                    last, last_y1 = item, row.y1
                    continue

                # ---- date-only heading ("15-Nov-2026") -----------------------
                if row_date and not re.search(r"[A-Za-z]{3,}", re.sub(_DATE_RE, "", text)):
                    carry_date = row_date
                    last = None
                    continue

                # ---- wrapped description line --------------------------------
                if (
                    last is not None
                    and not dm
                    and not am
                    and (row.y0 - last_y1) <= 0.8 * (row.y1 - row.y0)
                    and len(text) <= 80
                ):
                    last["description"] = _clean_description(f"{last['description']} {text}")
                    last_y1 = row.y1
                    continue

                last = None

        if not saw_text:
            raise PDFParseError(
                "PDF has no text layer (looks scanned). OCR is not supported -- "
                "upload a text-based/digital bill."
            )
        if not items:
            raise PDFParseError("No dated line items with amounts found in the PDF.")
        return items


# --------------------------------------------------------------------------- #
# CLI:  python -m mcp_server.pdf_parser bill.pdf
# --------------------------------------------------------------------------- #
if __name__ == "__main__":  # pragma: no cover
    if len(sys.argv) != 2:
        sys.exit("usage: python -m mcp_server.pdf_parser <bill.pdf>")
    with open(sys.argv[1], "rb") as fh:
        print(json.dumps(extract_bill_items(fh.read()), indent=2, ensure_ascii=False))
