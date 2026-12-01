"""
Generate the committed sample PDFs in sample_data/ (needs ReportLab: pip install reportlab).

    python scripts/make_sample_bills.py

Creates:
  sample_data/sample_bill_bengaluru.pdf     second, unseen hospital bill (2 pages, 26 items)
  sample_data/sample_bill_bengaluru_expected.json   ground truth for the tests
  sample_data/sample_policy_cb_204.pdf      health-policy schedule for policy_parser.py
"""
import json
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

OUT = Path(__file__).resolve().parent.parent / "sample_data"


def _find_fonts():
    """Return (regular, bold) TTF paths that contain the rupee glyph, on Linux/macOS/Windows."""
    candidates = [
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
        ("C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/segoeuib.ttf"),
        ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
        ("/Library/Fonts/Arial.ttf", "/Library/Fonts/Arial Bold.ttf"),
    ]
    for reg, bold in candidates:
        if Path(reg).exists() and Path(bold).exists():
            return reg, bold
    raise SystemExit("No suitable TTF font found. Edit _find_fonts() in this script and add a font "
                     "that has the rupee glyph (e.g. DejaVuSans.ttf).")


_REG, _BOLD = _find_fonts()
pdfmetrics.registerFont(TTFont("Body", _REG))
pdfmetrics.registerFont(TTFont("Body-Bold", _BOLD))

H1 = ParagraphStyle("h1", fontName="Body-Bold", fontSize=14, leading=18)
P = ParagraphStyle("p", fontName="Body", fontSize=9, leading=12)


def inr(n: int, paise: bool = True) -> str:
    """Indian digit grouping: 1,45,000.00"""
    s = str(n)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts + [tail])
    return s + (".00" if paise else "")


# (date dd/mm/yyyy, description, qty, unit rate)  -- amount = qty * rate
BILL = [
    ("22/10/2026", "Admission & Registration Charges", 1, 1500),
    ("22/10/2026", "Private Room Charges - Day 1", 1, 6500),
    ("22/10/2026", "Consultation - Dr. Meera Rao (Gastroenterology)", 1, 1800),
    ("22/10/2026", "CT Abdomen & Pelvis with Contrast", 1, 9200),
    ("22/10/2026", "CT Abdomen & Pelvis with Contrast", 1, 9200),        # exact duplicate
    ("22/10/2026", "Pharmacy - IV Fluids & Antiemetics", 1, 3450),
    ("22/10/2026", "Pharmacy - IV Fluids & Antiemetics", 1, 1200),       # same name, other amount: NOT a dup
    ("23/10/2026", "Private Room Charges - Day 2", 1, 6500),
    ("23/10/2026", "Laparoscopic Cholecystectomy - Surgeon Fees", 1, 42000),
    ("23/10/2026", "Operation Theatre Charges", 1, 18500),
    ("23/10/2026", "Operation Theatre Charges (OT)", 1, 18500),           # near duplicate
    ("23/10/2026", "Anaesthesia Charges", 1, 8500),
    ("23/10/2026", "Surgical Disposable Kit", 1, 7200),
    ("23/10/2026", "Disposable Surgical Kit", 1, 7200),                   # re-ordered words duplicate
    ("23/10/2026", "Pharmacy - Post-op Antibiotics", 1, 4180),
    ("24/10/2026", "Private Room Charges - Day 3", 1, 6500),
    ("24/10/2026", "Nursing Charges", 2, 1200),                           # qty 2 x rate
    ("24/10/2026", "Complete Blood Count (CBC)", 1, 650),
    ("24/10/2026", "Complete Blood Count", 1, 650),                       # near duplicate
    ("24/10/2026", "Liver Function Test", 1, 1100),
    ("24/10/2026", "Pharmacy - Oral Medications", 1, 2260),
    ("25/10/2026", "Private Room Charges - Day 4", 1, 6500),
    ("25/10/2026", "Dressing & Wound Care", 1, 950),
    ("25/10/2026", "Consultation - Dr. Meera Rao (Gastroenterology)", 1, 1800),  # other day: NOT a dup
    ("25/10/2026", "Discharge Summary & Medicines", 1, 3150),
    ("25/10/2026", "Ambulance Service - Hospital to Home", 1, 1750),
]


def build_bill(path: Path) -> None:
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=15 * mm, bottomMargin=15 * mm, title="Sample Care Hospital - Final Bill")
    story = [
        Paragraph("Sample Care Hospital, Indiranagar, Bengaluru - 560038", H1),
        Paragraph("Final In-Patient Bill (Synthetic - for demo/testing only)", P),
        Spacer(1, 4 * mm),
        Paragraph("Patient: Ananya Iyer &nbsp;&nbsp; Policy: SH-IND-2021-55307", P),
        Paragraph("Bill No: SCH/2026/204511 &nbsp;&nbsp; Bill Date: 26/10/2026 &nbsp;&nbsp; Phone: 080 4112 7788", P),
        Paragraph("Admission Date: 22/10/2026 &nbsp;&nbsp; Discharge Date: 25/10/2026", P),
        Spacer(1, 6 * mm),
    ]
    rows = [["Sl", "Date", "Description of Service", "Qty", "Rate (₹)", "Amount (₹)"]]
    total = 0
    for i, (d, desc, qty, rate) in enumerate(BILL, 1):
        amt = qty * rate
        total += amt
        rows.append([str(i), d, desc, str(qty), inr(rate), inr(amt)])
    rows.append(["", "", "Sub Total", "", "", inr(total)])
    rows.append(["", "", "Discount", "", "", "-" + inr(500)])
    rows.append(["", "", "CGST @2.5%", "", "", "0.00"])
    rows.append(["", "", "Grand Total", "", "", inr(total - 500)])
    rows.append(["", "", "Advance Paid", "", "", inr(50000)])
    rows.append(["", "", "Balance Payable", "", "", inr(total - 500 - 50000)])
    t = Table(rows, colWidths=[10 * mm, 24 * mm, 80 * mm, 10 * mm, 25 * mm, 28 * mm], repeatRows=1)
    t.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), "Body"), ("FONTNAME", (0, 0), (-1, 0), "Body-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5), ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8EEF4")),
        ("ALIGN", (3, 0), (-1, -1), "RIGHT"), ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    story += [t, Spacer(1, 10 * mm), Paragraph("Authorised Signatory", P)]
    doc.build(story)


def build_policy(path: Path) -> None:
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=18 * mm, bottomMargin=18 * mm, title="Sample Health Insurance - Policy Schedule")
    rows = [
        ["Policy Number", "SH-IND-2020-88412"],
        ["Policyholder", "Rajesh Sharma"],
        ["Policy Period", "10/05/2025 to 09/05/2026"],
        ["Sum Insured", "₹10,00,000"],
        ["Room Rent Limit", "1% of Sum Insured per day (Single Private A/C Room)"],
        ["Co-payment", "10% on every admissible claim"],
    ]
    t = Table(rows, colWidths=[45 * mm, 120 * mm])
    t.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, -1), "Body"), ("FONTNAME", (0, 0), (0, -1), "Body-Bold"),
                           ("FONTSIZE", (0, 0), (-1, -1), 9.5), ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                           ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    st = getSampleStyleSheet()["Normal"]
    st.fontName, st.fontSize = "Body", 8.5
    doc.build([Paragraph("Sample Health Insurance Co. - Policy Schedule (Synthetic)", H1), Spacer(1, 6 * mm), t,
               Spacer(1, 6 * mm),
               Paragraph("Waiting period for pre-existing diseases: 36 months. This is a synthetic document "
                         "created for demonstration only.", st)])


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    build_bill(OUT / "sample_bill_bengaluru.pdf")
    build_policy(OUT / "sample_policy_cb_204.pdf")
    expected = [{"id": i, "date": f"{d[6:]}-{d[3:5]}-{d[:2]}", "description": desc, "amount_inr": q * r}
                for i, (d, desc, q, r) in enumerate(BILL, 1)]
    (OUT / "sample_bill_bengaluru_expected.json").write_text(json.dumps(expected, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("wrote", OUT / "sample_bill_bengaluru.pdf", "and", OUT / "sample_policy_cb_204.pdf")
