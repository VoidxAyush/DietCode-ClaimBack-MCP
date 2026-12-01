"""
policy_parser.py -- health-policy PDF  ->  key policy metadata

    from mcp_server.policy_parser import extract_policy_metadata
    meta = extract_policy_metadata(pdf_bytes)
    # {"policy_number": "SH-IND-2020-88412",
    #  "sum_insured_inr": 1000000,
    #  "room_rent_cap": {"type": "percent_of_sum_insured", "value": 1, "raw": "1% of Sum Insured per day"},
    #  "co_pay_percent": 10}

Any field that cannot be found is ``None`` (never guessed). If NONE of the four
fields is found, ``PolicyParseError`` is raised so the caller can show a clear
message instead of an empty card.

``room_rent_cap["type"]`` is one of
  * ``percent_of_sum_insured``  -> ``value`` is the percentage (e.g. 1)
  * ``fixed_per_day``           -> ``value`` is rupees per day (int)
  * ``no_cap``                  -> ``value`` is None (actual / any room / no limit)

Only text-based PDFs are supported (scanned PDFs raise ``PDFParseError``-style
``PolicyParseError``; OCR is out of scope). When a policy lists several values
(e.g. age-based co-pay) the FIRST one in document order is returned.
"""

from __future__ import annotations

import json
import re
import sys
from typing import Dict, Optional

try:  # PyMuPDF >= 1.24.3 exposes ``pymupdf``; ``fitz`` is the legacy alias.
    import pymupdf as fitz
except ImportError:  # pragma: no cover
    import fitz  # type: ignore

__all__ = ["extract_policy_metadata", "PolicyParseError"]


class PolicyParseError(ValueError):
    """The PDF could not be opened, has no text layer, or no policy fields were found."""


# --------------------------------------------------------------------------- #
# Regexes (all run on whitespace-normalised text, so table cells / line breaks
# between a label and its value do not matter)
# --------------------------------------------------------------------------- #
_CUR = r"(?:₹|Rs\.?|INR|·|•)?"  # ·: some PDF fonts render the rupee sign as a dot

# "Policy Number: SH-IND-2020-88412", "Policy No. 1234/567", "Certificate No - ABC123"
_POLICY_NO_RE = re.compile(
    r"(?:policy|certificate)\s*(?:no\.?|number|num|#|id)\s*[:\-.]?\s*([A-Z0-9][A-Z0-9/\-]{4,})",
    re.IGNORECASE,
)

# "Sum Insured: Rs. 10,00,000" | "Basic Sum Insured ₹ 5 Lakh" | "Sum Insured (Individual) INR 7,50,000/-"
_SUM_INSURED_RE = re.compile(
    rf"sum\s+insured(?:\s*\([^)]{{0,40}}\))?\s*[:\-]?\s*{_CUR}\s*"
    r"(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?:/-)?\s*(?P<unit>lakhs?|lacs?|crores?|cr)?\b",
    re.IGNORECASE,
)
_UNIT = {"lakh": 100_000, "lakhs": 100_000, "lac": 100_000, "lacs": 100_000,
         "crore": 10_000_000, "crores": 10_000_000, "cr": 10_000_000}

_ROOM_LABEL_RE = re.compile(r"room\s*(?:rent|charges?)(?:\s*(?:limit|cap|capping|eligibility|sub-?limit))?", re.I)
_PCT_OF_SI_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*(?:of\s+(?:the\s+)?)?(?:basic\s+)?(?:sum\s+insured|SI)\b", re.I)
_FIXED_PER_DAY_RE = re.compile(
    rf"{_CUR}\s*(\d[\d,]*(?:\.\d+)?)\s*(?:/-)?\s*(?:per\s*day|/\s*day|a\s*day|per\s*night|daily)", re.I)
_NO_CAP_RE = re.compile(r"no\s+(?:cap|capping|limit|sub-?limit|restriction)|any\s+room(?:\s+category)?|actuals?\b", re.I)

# "Co-payment: 10%", "Co-pay 20% on all claims", "10% co-payment", "No co-pay", "Co-payment: Nil"
_COPAY_FWD_RE = re.compile(r"co[\s\-]?pay(?:ment)?(?:\s*(?:clause|applicable|percentage|%))?[^%\d]{0,40}?(\d{1,2}(?:\.\d+)?)\s*%", re.I)
_COPAY_REV_RE = re.compile(r"(\d{1,2}(?:\.\d+)?)\s*%\s*(?:of\s+\w+\s+)?co[\s\-]?pay(?:ment)?", re.I)
_COPAY_ZERO_RE = re.compile(r"(?:no|nil|without)\s+co[\s\-]?pay(?:ment)?|co[\s\-]?pay(?:ment)?\s*[:\-]?\s*(?:nil|none|0\s*%|not\s+applicable|n/?a)\b", re.I)


def _num(x: float):
    """20.0 -> 20, 12.5 -> 12.5"""
    return int(x) if float(x).is_integer() else float(x)


def _policy_number(text: str) -> Optional[str]:
    for m in _POLICY_NO_RE.finditer(text):
        val = m.group(1).strip("-/")
        if re.search(r"\d", val):  # skip "Policy Number Of ..." style prose
            return val
    return None


def _sum_insured(text: str) -> Optional[int]:
    for m in _SUM_INSURED_RE.finditer(text):
        try:
            value = float(m.group("num").replace(",", ""))
        except ValueError:
            continue
        unit = (m.group("unit") or "").lower()
        if unit:
            value *= _UNIT[unit]
        if value >= 1000:  # a real sum insured; ignores stray "Sum Insured 1" / "2 times"
            return int(round(value))
    return None


def _room_rent_cap(text: str) -> Optional[Dict]:
    for lab in _ROOM_LABEL_RE.finditer(text):
        window = text[lab.end(): lab.end() + 160]
        window = re.split(r"(?<=[a-z\)])\.\s+(?=[A-Z])", window, maxsplit=1)[0]  # stop at sentence end
        raw_end = window
        m = _PCT_OF_SI_RE.search(window)
        if m:
            return {"type": "percent_of_sum_insured", "value": _num(float(m.group(1))),
                    "raw": re.sub(r"\s+", " ", window[: m.end()].strip(" :-")) + (" per day" if re.match(r"\s*per\s*day", window[m.end():], re.I) else "")}
        m = _FIXED_PER_DAY_RE.search(window)
        if m:
            return {"type": "fixed_per_day", "value": int(round(float(m.group(1).replace(",", "")))),
                    "raw": re.sub(r"\s+", " ", window[: m.end()].strip(" :-"))}
        m = _NO_CAP_RE.search(raw_end[:80])
        if m:
            return {"type": "no_cap", "value": None, "raw": m.group(0)}
    return None


def _co_pay(text: str) -> Optional[float]:
    if _COPAY_ZERO_RE.search(text):
        # Only trust "nil/no co-pay" if no positive co-pay is stated before it.
        zero = _COPAY_ZERO_RE.search(text)
        pos = [m for m in (_COPAY_FWD_RE.search(text), _COPAY_REV_RE.search(text)) if m]
        if not pos or min(p.start() for p in pos) > zero.start():
            return 0
    pos = [m for m in (_COPAY_FWD_RE.search(text), _COPAY_REV_RE.search(text)) if m]
    if not pos:
        return None
    first = min(pos, key=lambda m: m.start())
    return _num(float(first.group(1)))


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def extract_policy_metadata(pdf_bytes: bytes) -> Dict:
    """Return ``{"policy_number", "sum_insured_inr", "room_rent_cap", "co_pay_percent"}``."""
    if not isinstance(pdf_bytes, (bytes, bytearray, memoryview)) or not len(pdf_bytes):
        raise PolicyParseError("pdf_bytes must be non-empty bytes.")
    try:
        doc = fitz.open(stream=bytes(pdf_bytes), filetype="pdf")
    except Exception as exc:
        raise PolicyParseError(f"Could not open PDF: {exc}") from exc

    with doc:
        if doc.needs_pass:
            raise PolicyParseError("PDF is password-protected.")
        text = " ".join(page.get_text("text") for page in doc)

    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        raise PolicyParseError(
            "PDF has no text layer (looks scanned). OCR is not supported -- upload a text-based policy PDF.")

    result = {
        "policy_number": _policy_number(text),
        "sum_insured_inr": _sum_insured(text),
        "room_rent_cap": _room_rent_cap(text),
        "co_pay_percent": _co_pay(text),
    }
    if all(v is None for v in result.values()):
        raise PolicyParseError("No policy number, sum insured, room-rent cap or co-pay found in the PDF.")
    return result


# CLI:  python -m mcp_server.policy_parser policy.pdf
if __name__ == "__main__":  # pragma: no cover
    if len(sys.argv) != 2:
        sys.exit("usage: python -m mcp_server.policy_parser <policy.pdf>")
    with open(sys.argv[1], "rb") as fh:
        print(json.dumps(extract_policy_metadata(fh.read()), indent=2, ensure_ascii=False))
