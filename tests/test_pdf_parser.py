"""Tests for mcp_server.pdf_parser. PDFs are generated in-memory with PyMuPDF."""
import json
from pathlib import Path

import pytest

try:
    import pymupdf as fitz
except ImportError:  # pragma: no cover
    import fitz

from mcp_server.auditor import detect_duplicate_bill_items
from mcp_server.pdf_parser import PDFParseError, extract_bill_items

SAMPLE = json.loads(
    (Path(__file__).resolve().parent.parent / "sample_data" / "case_cb_204.json").read_text(encoding="utf-8")
)["hospital_bill_items"]


def make_pdf(pages, line_h=18, fontsize=10):
    """pages: list of pages; page = list of rows; row = list of (x, text) cells."""
    doc = fitz.open()
    for rows in pages:
        page = doc.new_page()
        y = 60
        for row in rows:
            for x, txt in row:
                page.insert_text((x, y), txt, fontsize=fontsize)
            y += line_h
    data = doc.tobytes()
    doc.close()
    return data


def inr(n, paise=True):
    s = f"{n:,}"  # western grouping is fine for the parser
    return s + (".00" if paise else "")


def table_pdf(items, date_fmt="{d:02d}/{m:02d}/{y}"):
    rows = [[(40, "S.No"), (80, "Date"), (150, "Description"), (400, "Qty"), (440, "Rate"), (500, "Amount (INR)")]]
    for i, it in enumerate(items, 1):
        y, m, d = (int(p) for p in it["date"].split("-"))
        rows.append([
            (40, str(i)), (80, date_fmt.format(d=d, m=m, y=y)), (150, it["description"]),
            (400, "1"), (440, inr(it["amount_inr"])), (500, inr(it["amount_inr"])),
        ])
    total = sum(i["amount_inr"] for i in items)
    rows += [
        [(150, "Sub Total"), (500, inr(total))],
        [(150, "CGST @ 2.5%"), (500, "1,234.00")],
        [(150, "Discount"), (500, "-500.00")],
        [(150, "Grand Total"), (500, inr(total))],
        [(150, "Advance Paid"), (500, "50,000.00")],
    ]
    return make_pdf([rows])


def strip_id(items):
    return [{k: v for k, v in i.items() if k != "id"} for i in items]


def test_table_layout_matches_sample_exactly():
    out = extract_bill_items(table_pdf(SAMPLE))
    assert out == SAMPLE  # including ids 1..7, ISO dates, int amounts


def test_output_shape_and_types():
    for it in extract_bill_items(table_pdf(SAMPLE)):
        assert set(it) == {"id", "date", "description", "amount_inr"}
        assert isinstance(it["amount_inr"], int) and isinstance(it["date"], str)


@pytest.mark.parametrize("fmt", ["{d:02d}-{m:02d}-{y}", "{d}.{m}.{y}", "{y}-{m:02d}-{d:02d}", "{d:02d}/{m:02d}/26"])
def test_date_formats(fmt):
    out = extract_bill_items(table_pdf(SAMPLE, date_fmt=fmt))
    assert [i["date"] for i in out] == [i["date"] for i in SAMPLE]


def test_month_name_dates_and_rupee_symbol_plain_lines():
    rows = [
        [(40, "15-Nov-2026  ICU Bed & Nursing Charges - Day 1   Rs 18,500")],
        [(40, "15 November 2026  Cardiac Catheterization Procedure   Rs. 1,45,000/-")],
        [(40, "16 Nov, 2026  ECG Monitoring Charges   2200")],
    ]
    out = extract_bill_items(make_pdf([rows]))
    assert strip_id(out) == [
        {"date": "2026-11-15", "description": "ICU Bed & Nursing Charges - Day 1", "amount_inr": 18500},
        {"date": "2026-11-15", "description": "Cardiac Catheterization Procedure", "amount_inr": 145000},
        {"date": "2026-11-16", "description": "ECG Monitoring Charges", "amount_inr": 2200},
    ]


def test_date_group_headings_carry_forward():
    rows = [
        [(40, "15/11/2026")],
        [(40, "1. ICU Bed & Nursing Charges - Day 1"), (450, "18,500.00")],
        [(40, "2. Surgical Disposable Kit - Ward"), (450, "6,400.00")],
        [(40, "16/11/2026")],
        [(40, "3. ECG Monitoring Charges"), (450, "2,200.00")],
    ]
    out = extract_bill_items(make_pdf([rows]))
    assert [(i["date"], i["description"], i["amount_inr"]) for i in out] == [
        ("2026-11-15", "ICU Bed & Nursing Charges - Day 1", 18500),
        ("2026-11-15", "Surgical Disposable Kit - Ward", 6400),
        ("2026-11-16", "ECG Monitoring Charges", 2200),
    ]


def test_wrapped_description_is_joined():
    rows = [
        [(40, "15/11/2026"), (120, "Pharmacy & IV Antibiotics"), (480, "14,800.00")],
        [(120, "Batch A")],
        [(120, "")],
        [(40, "Authorised Signatory")],  # far-away footer text must NOT be glued on
    ]
    out = extract_bill_items(make_pdf([rows]))
    assert len(out) == 1 and out[0]["description"] == "Pharmacy & IV Antibiotics Batch A"


def test_multipage_with_repeated_headers():
    hdr = [(40, "Date"), (120, "Description"), (480, "Amount")]
    p1 = [hdr, [(40, "15/11/2026"), (120, "ICU Bed Day 1"), (480, "18,500.00")]]
    p2 = [hdr, [(40, "16/11/2026"), (120, "ECG Monitoring Charges"), (480, "2,200.00")],
          [(120, "Total"), (480, "20,700.00")]]
    out = extract_bill_items(make_pdf([p1, p2]))
    assert [i["id"] for i in out] == [1, 2]
    assert out[1]["description"] == "ECG Monitoring Charges"


def test_real_items_that_look_like_summary_rows_are_kept():
    rows = [
        [(40, "15/11/2026"), (120, "Total Knee Replacement"), (480, "3,50,000.00")],
        [(40, "15/11/2026"), (120, "Room Service Charges"), (480, "1,200.00")],
        [(40, "15/11/2026"), (120, "ICU Bed Day 1"), (480, "18,500.00")],
        [(120, "Total"), (480, "3,69,700.00")],
    ]
    out = extract_bill_items(make_pdf([rows]))
    assert [i["description"] for i in out] == ["Total Knee Replacement", "Room Service Charges", "ICU Bed Day 1"]
    assert out[0]["amount_inr"] == 350000


def test_description_ending_in_digit_is_not_mangled():
    rows = [[(40, "15/11/2026"), (120, "ICU Bed & Nursing Charges - Day 1"), (480, "18500")]]
    assert extract_bill_items(make_pdf([rows]))[0]["description"] == "ICU Bed & Nursing Charges - Day 1"


def test_paise_rounded_and_negative_lines_skipped():
    rows = [
        [(40, "15/11/2026"), (120, "Syringe"), (480, "99.50")],
        [(40, "15/11/2026"), (120, "Pharmacy credit note"), (480, "-500.00")],
    ]
    out = extract_bill_items(make_pdf([rows]))
    assert len(out) == 1 and out[0]["amount_inr"] == 100


def test_noise_lines_are_not_items():
    rows = [
        [(40, "XYZ Multispeciality Hospital, Bengaluru - 560001")],
        [(40, "Patient: Rajesh Sharma   Policy: SH-IND-2020-88412")],
        [(40, "Bill Date: 18/11/2026   Phone 080 2345 6789")],
        [(40, "15/11/2026"), (120, "ICU Bed Day 1"), (480, "18,500.00")],
        [(40, "Page 1 of 3")],
    ]
    out = extract_bill_items(make_pdf([rows]))
    assert [i["description"] for i in out] == ["ICU Bed Day 1"]


def test_item_names_resembling_metadata_labels_are_kept():
    rows = [
        [(40, "15/11/2026"), (120, "Admission Charges"), (480, "1,500.00")],
        [(40, "18/11/2026"), (120, "Discharge Medicines"), (480, "3,200.00")],
    ]
    assert [i["description"] for i in extract_bill_items(make_pdf([rows]))] == ["Admission Charges", "Discharge Medicines"]


def test_identical_rows_are_never_merged():
    rows = [[(40, "15/11/2026"), (120, "Surgical Disposable Kit"), (480, "6,400.00")]] * 2
    assert len(extract_bill_items(make_pdf([rows]))) == 2


def test_end_to_end_into_auditor_duplicate_detection():
    items = extract_bill_items(table_pdf(SAMPLE))
    dupes = detect_duplicate_bill_items(items)
    assert len(dupes) == 2
    assert sum(d.amount_inr for d in dupes) == 8600
    assert detect_duplicate_bill_items(items) == detect_duplicate_bill_items(SAMPLE)


@pytest.mark.parametrize("bad", [b"", b"not a pdf at all", None, "string"])
def test_bad_input_raises(bad):
    with pytest.raises(PDFParseError):
        extract_bill_items(bad)


def test_pdf_without_text_layer_raises_clear_error():
    doc = fitz.open(); doc.new_page(); data = doc.tobytes(); doc.close()
    with pytest.raises(PDFParseError, match="text layer|scanned"):
        extract_bill_items(data)


def test_text_pdf_with_no_items_raises():
    with pytest.raises(PDFParseError, match="No dated line items"):
        extract_bill_items(make_pdf([[[(40, "Just some prose with no bill rows")]]]))


def test_stray_currency_glyph_does_not_pollute_description():
    # PyMuPDF's built-in Helvetica renders the rupee sign as a middle dot; real PDFs vary too.
    rows = [[(40, "15-Nov-2026  ICU Bed & Nursing Charges - Day 1   \u20b918,500")]]
    assert extract_bill_items(make_pdf([rows]))[0]["description"] == "ICU Bed & Nursing Charges - Day 1"


def test_committed_sample_bill_pdf_roundtrips_to_case_json():
    """sample_data/sample_bill_cb_204.pdf (ReportLab, bordered, Indian grouping) == case_cb_204.json."""
    pdf = (Path(__file__).resolve().parent.parent / "sample_data" / "sample_bill_cb_204.pdf").read_bytes()
    assert extract_bill_items(pdf) == SAMPLE


# --------------------------------------------------------------------------- #
# Second, unseen sample bill: sample_data/sample_bill_bengaluru.pdf
# (2 pages, dd/mm/yyyy dates, qty x rate column, repeated header, discount/advance rows)
# --------------------------------------------------------------------------- #
SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample_data"
BENGALURU_PDF = (SAMPLE_DIR / "sample_bill_bengaluru.pdf").read_bytes()
BENGALURU_EXPECTED = json.loads((SAMPLE_DIR / "sample_bill_bengaluru_expected.json").read_text(encoding="utf-8"))


def test_bengaluru_bill_extracts_exactly():
    out = extract_bill_items(BENGALURU_PDF)
    assert len(out) == 26
    assert out == BENGALURU_EXPECTED  # ids, ISO dates, descriptions, int amounts


def test_bengaluru_bill_skips_totals_and_header_rows():
    descs = [i["description"] for i in extract_bill_items(BENGALURU_PDF)]
    for noise in ("Sub Total", "Discount", "CGST", "Grand Total", "Advance Paid", "Balance Payable",
                  "Authorised Signatory", "Description of Service", "Sample Care Hospital"):
        assert not any(noise in d for d in descs), noise


def test_bengaluru_bill_qty_times_rate_row_uses_amount_not_rate():
    nursing = [i for i in extract_bill_items(BENGALURU_PDF) if i["description"] == "Nursing Charges"]
    assert len(nursing) == 1 and nursing[0]["amount_inr"] == 2400  # qty 2 x 1,200 -- not 1200, not "Nursing Charges 2"


def test_bengaluru_bill_auditor_finds_exactly_the_four_planted_duplicates():
    dupes = detect_duplicate_bill_items(extract_bill_items(BENGALURU_PDF))
    assert sorted((d.date, d.amount_inr) for d in dupes) == [
        ("2026-10-22", 9200), ("2026-10-23", 7200), ("2026-10-23", 18500), ("2026-10-24", 650)]
    assert sum(d.amount_inr for d in dupes) == 35550
    # same text on another day, or same item name with a different amount, must NOT be flagged
    flagged = {d.item_1 for d in dupes} | {d.item_2 for d in dupes}
    assert "Consultation - Dr. Meera Rao (Gastroenterology)" not in flagged
    assert "Pharmacy - IV Fluids & Antiemetics" not in flagged
