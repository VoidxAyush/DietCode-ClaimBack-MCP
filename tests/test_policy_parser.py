"""Tests for mcp_server.policy_parser. PDFs are generated in-memory with PyMuPDF."""
from pathlib import Path

import pytest

try:
    import pymupdf as fitz
except ImportError:  # pragma: no cover
    import fitz

from mcp_server.policy_parser import PolicyParseError, extract_policy_metadata

SAMPLE_POLICY = Path(__file__).resolve().parent.parent / "sample_data" / "sample_policy_cb_204.pdf"


def make_pdf(lines, fontsize=10):
    doc = fitz.open()
    page = doc.new_page()
    y = 60
    for line in lines:
        page.insert_text((40, y), line, fontsize=fontsize)
        y += 18
    data = doc.tobytes()
    doc.close()
    return data


def test_committed_sample_policy_pdf():
    assert extract_policy_metadata(SAMPLE_POLICY.read_bytes()) == {
        "policy_number": "SH-IND-2020-88412",
        "sum_insured_inr": 1_000_000,
        "room_rent_cap": {"type": "percent_of_sum_insured", "value": 1,
                          "raw": "1% of Sum Insured per day"},
        "co_pay_percent": 10,
    }


def test_lakh_and_fixed_rupee_room_cap():
    meta = extract_policy_metadata(make_pdf([
        "Policy No: HDFC/HLT/2023/445566",
        "Basic Sum Insured: Rs. 5 Lakh",
        "Room Rent: Rs. 5,000/- per day",
        "Co-pay: 20% for insured aged 61 years and above",
    ]))
    assert meta["policy_number"] == "HDFC/HLT/2023/445566"
    assert meta["sum_insured_inr"] == 500_000
    assert meta["room_rent_cap"]["type"] == "fixed_per_day" and meta["room_rent_cap"]["value"] == 5000
    assert meta["co_pay_percent"] == 20


def test_no_cap_and_nil_copay():
    meta = extract_policy_metadata(make_pdf([
        "Policy Number: STAR-2024-009981",
        "Sum Insured: INR 7,50,000",
        "Room Rent: No limit - any room category",
        "Co-payment: Nil",
    ]))
    assert meta["sum_insured_inr"] == 750_000
    assert meta["room_rent_cap"] == {"type": "no_cap", "value": None, "raw": "No limit"}
    assert meta["co_pay_percent"] == 0


def test_missing_fields_are_none_not_guessed():
    meta = extract_policy_metadata(make_pdf(["Policy Number: ABC-12345", "This schedule lists no other terms."]))
    assert meta == {"policy_number": "ABC-12345", "sum_insured_inr": None,
                    "room_rent_cap": None, "co_pay_percent": None}


def test_prose_is_not_mistaken_for_policy_number():
    meta = extract_policy_metadata(make_pdf(["Policy number of the insured is mentioned below.",
                                             "Policy No: SH-2020-1111", "Sum Insured: Rs 3,00,000"]))
    assert meta["policy_number"] == "SH-2020-1111"


@pytest.mark.parametrize("bad", [b"", b"not a pdf", None, "string"])
def test_bad_input_raises(bad):
    with pytest.raises(PolicyParseError):
        extract_policy_metadata(bad)


def test_pdf_without_text_layer_raises_clear_error():
    doc = fitz.open(); doc.new_page(); data = doc.tobytes(); doc.close()
    with pytest.raises(PolicyParseError, match="text layer|scanned"):
        extract_policy_metadata(data)


def test_text_pdf_with_no_policy_fields_raises():
    with pytest.raises(PolicyParseError, match="No policy number"):
        extract_policy_metadata(make_pdf(["Just a recipe for dosa batter."]))


def test_nil_copay_on_next_line_is_not_read_as_room_cap():
    meta = extract_policy_metadata(make_pdf(["Policy No: XYZ-998877", "Room Rent: Rs 4,000 per day", "Co-payment: Nil"]))
    assert meta["room_rent_cap"]["type"] == "fixed_per_day" and meta["co_pay_percent"] == 0
