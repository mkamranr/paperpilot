"""Generates the sample documents in this folder (fictional companies and people).

    cd backend && python ../samples/make_samples.py

Requires WeasyPrint (already a backend dependency)."""

from pathlib import Path

from weasyprint import HTML

OUT = Path(__file__).parent
CSS = """
@page { size: A4; margin: 22mm 20mm; @bottom-center { content: counter(page) " / " counter(pages);
  font-size: 8pt; color: #888; } }
body { font-family: "DejaVu Sans", sans-serif; font-kerning: none; font-size: 10.5pt; line-height: 1.55; color: #111; }
h1 { font-size: 17pt; text-align: center; margin: 0 0 2mm; letter-spacing: .5px; }
.sub { text-align: center; color: #555; margin-bottom: 8mm; }
h2 { font-size: 11.5pt; margin: 6mm 0 1.5mm; }
p { margin: 0 0 2.2mm; text-align: justify; }
table { width: 100%; border-collapse: collapse; margin: 3mm 0; }
td, th { border: 1px solid #bbb; padding: 1.5mm 2.5mm; font-size: 10pt; }
th { background: #f1f3f5; text-align: start; }
.num { text-align: end; }
.sig { margin-top: 14mm; display: flex; justify-content: space-between; }
.sig div { width: 45%; border-top: 1px solid #333; padding-top: 2mm; font-size: 9.5pt; }
"""


def pdf(name: str, body: str, rtl: bool = False) -> None:
    html = (f'<!DOCTYPE html><html dir="{"rtl" if rtl else "ltr"}" lang="{"ar" if rtl else "en"}">'
            f"<head><meta charset='utf-8'><style>{CSS}</style></head><body>{body}</body></html>")
    HTML(string=html).write_pdf(OUT / name)
    print("wrote", name)


def clauses(items: list[tuple[str, list[str]]]) -> str:
    return "".join(f"<h2>{h}</h2>" + "".join(f"<p>{p}</p>" for p in ps) for h, ps in items)


# --------------------------------------------------------------------------- employment (EN)
EMP_EN = [
    ("1. Parties", [
        "This Employment Agreement is made on 1 March 2025 between <b>Al Noor Engineering "
        "Consultants LLC</b>, Dubai, United Arab Emirates (the “Employer”) and <b>Ms. Layla "
        "Haddad</b> (the “Employee”)."]),
    ("2. Position and Start Date", [
        "2.1 The Employee is appointed as Senior Project Engineer and shall report to the "
        "Engineering Director.",
        "2.2 Employment commences on 1 April 2025. This is an unlimited-term contract."]),
    ("3. Probation", [
        "3.1 The probation period is six (6) months from the start date.",
        "3.2 During probation either party may terminate this Agreement with fourteen (14) "
        "days written notice."]),
    ("4. Remuneration", [
        "4.1 The Employee shall receive a monthly basic salary of AED 18,500, payable on the "
        "last working day of each month.",
        "4.2 The Employee is entitled to a monthly housing allowance of AED 6,000 and a "
        "transport allowance of AED 1,500.",
        "4.3 Salary is reviewed annually; any increase is at the Employer’s discretion."]),
    ("5. Working Hours and Leave", [
        "5.1 Normal working hours are forty (40) hours per week, Monday to Friday.",
        "5.2 The Employee is entitled to thirty (30) calendar days of paid annual leave per "
        "year of service."]),
    ("6. Confidentiality", [
        "6.1 The Employee must not disclose any confidential information of the Employer, "
        "during or after employment, except as required by law.",
        "6.2 All documents and data remain the property of the Employer and shall be returned "
        "on termination."]),
    ("7. Termination", [
        "7.1 After probation, either party may terminate this Agreement by giving thirty (30) "
        "days written notice.",
        "7.2 The Employer may terminate without notice in the cases listed in Article 44 of "
        "the UAE Labour Law."]),
    ("8. Governing Law", [
        "This Agreement is governed by the laws of the United Arab Emirates. Disputes shall be "
        "referred to the competent courts of Dubai."]),
]
SIG = '<div class="sig"><div>For the Employer</div><div>The Employee</div></div>'
pdf("employment-contract-en.pdf",
    "<h1>EMPLOYMENT AGREEMENT</h1><p class='sub'>Al Noor Engineering Consultants LLC</p>"
    + clauses(EMP_EN) + SIG)

# --------------------------------------------------------------------------- employment (AR)
# Arabic original of the same contract (used as the source in the translation-check demo).
EMP_AR = [
    ("1. الأطراف", [
        "أُبرمت اتفاقية العمل هذه بتاريخ 1 مارس 2025 بين <b>شركة النور للاستشارات الهندسية ذ.م.م</b>، "
        "دبي، الإمارات العربية المتحدة («صاحب العمل») و<b>السيدة ليلى حداد</b> («الموظف»)."]),
    ("2. الوظيفة وتاريخ المباشرة", [
        "2.1 يُعيَّن الموظف بوظيفة مهندس مشاريع أول ويتبع مدير الهندسة.",
        "2.2 تبدأ مدة العمل في 1 أبريل 2025. هذا العقد غير محدد المدة."]),
    ("3. فترة التجربة", [
        "3.1 مدة فترة التجربة ستة (6) أشهر من تاريخ المباشرة.",
        "3.2 يجوز لأي من الطرفين خلال فترة التجربة إنهاء هذه الاتفاقية بإشعار كتابي مدته أربعة عشر (14) يوماً."]),
    ("4. الأجر", [
        "4.1 يتقاضى الموظف راتباً أساسياً شهرياً قدره 18,500 درهم يُدفع في آخر يوم عمل من كل شهر.",
        "4.2 يستحق الموظف بدل سكن شهري قدره 6,000 درهم وبدل مواصلات قدره 1,500 درهم.",
        "4.3 يُراجع الراتب سنوياً، وأي زيادة تخضع لتقدير صاحب العمل."]),
    ("5. ساعات العمل والإجازات", [
        "5.1 ساعات العمل الاعتيادية أربعون (40) ساعة أسبوعياً من الاثنين إلى الجمعة.",
        "5.2 يستحق الموظف إجازة سنوية مدفوعة الأجر مدتها ثلاثون (30) يوماً عن كل سنة خدمة."]),
    ("6. السرية", [
        "6.1 لا يجوز للموظف إفشاء أي معلومات سرية خاصة بصاحب العمل أثناء العمل أو بعده، إلا بما يقتضيه القانون.",
        "6.2 تبقى جميع المستندات والبيانات ملكاً لصاحب العمل وتُعاد عند انتهاء العمل."]),
    ("7. إنهاء العقد", [
        "7.1 بعد فترة التجربة، يجوز لأي من الطرفين إنهاء هذه الاتفاقية بإشعار كتابي مدته ثلاثون (30) يوماً.",
        "7.2 يجوز لصاحب العمل الإنهاء دون إشعار في الحالات الواردة في المادة 44 من قانون العمل الإماراتي."]),
    ("8. القانون الواجب التطبيق", [
        "تخضع هذه الاتفاقية لقوانين دولة الإمارات العربية المتحدة، وتُحال النزاعات إلى المحاكم المختصة في دبي."]),
]
def docx_rtl(name: str, title: str, subtitle: str, items: list[tuple[str, list[str]]]) -> None:
    """Arabic samples are Word files: PDF text layers of Arabic vary a lot between producers,
    while DOCX text is exact (see docs/models.md on Docling for Arabic PDFs)."""
    import re

    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt

    d = docx.Document()
    d.styles["Normal"].font.name = "Arial"
    d.styles["Normal"].font.size = Pt(12)

    def rtl(p):  # type: ignore[no-untyped-def]
        bidi = OxmlElement("w:bidi")
        bidi.set(qn("w:val"), "1")
        p._p.get_or_add_pPr().append(bidi)
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        for r in p.runs:
            el = OxmlElement("w:rtl")
            el.set(qn("w:val"), "1")
            r._r.get_or_add_rPr().append(el)
        return p

    rtl(d.add_heading(title, 0))
    rtl(d.add_paragraph(subtitle))
    for heading, paras in items:
        rtl(d.add_heading(heading, 2))
        for para in paras:
            rtl(d.add_paragraph(re.sub(r"</?b>", "", para)))
    d.save(OUT / name)
    print("wrote", name)


docx_rtl("employment-contract-ar.docx", "اتفاقية عمل", "شركة النور للاستشارات الهندسية ذ.م.م",
         EMP_AR)

# English translation of the Arabic contract with three seeded errors: salary 18,500 -> 15,800,
# "must not disclose" -> "may disclose", and clause 7.2 left out.
TR = [list(c) for c in EMP_EN]
TR[3] = ("4. Remuneration", [
    "4.1 The Employee shall receive a monthly basic salary of AED 15,800, payable on the last "
    "working day of each month.",  # 18,500 -> 15,800
    TR[3][1][1], TR[3][1][2]])
TR[5] = ("6. Confidentiality", [
    "6.1 The Employee may disclose confidential information of the Employer during or after "
    "employment.",  # must not -> may
    TR[5][1][1]])
TR[6] = ("7. Termination", [TR[6][1][0]])  # clause 7.2 omitted
pdf("employment-contract-en-translation.pdf",
    "<h1>EMPLOYMENT AGREEMENT</h1><p class='sub'>Translation from Arabic</p>"
    + clauses([tuple(c) for c in TR]) + SIG)

# --------------------------------------------------------------------------- lease v1 / v2
def lease(rent: str, notice: str, sublet: str, late: str, deposit: str) -> str:
    return "<h1>TENANCY CONTRACT</h1><p class='sub'>Marina Heights Tower, Apartment 1204</p>" + clauses([
        ("1. Parties", ["Landlord: <b>Mr. Khalid Saeed Al Mansoori</b>. Tenant: <b>Ms. Priya "
                        "Raman</b>."]),
        ("2. Property and Term", [
            "2.1 The Landlord leases Apartment 1204, Marina Heights Tower, Dubai Marina, for "
            "residential use only.",
            "2.2 The term is one (1) year from 1 June 2025 to 31 May 2026."]),
        ("3. Rent", [f"3.1 The annual rent is {rent}, payable in four (4) cheques.", late]),
        ("4. Security Deposit", [f"4.1 The Tenant shall pay a security deposit of {deposit}, "
                                 "refundable at the end of the term less any damages."]),
        ("5. Use and Subletting", [sublet]),
        ("6. Maintenance", ["6.1 Minor maintenance below AED 500 is the Tenant’s "
                            "responsibility; major maintenance is the Landlord’s."]),
        ("7. Termination and Renewal", [
            f"7.1 Either party must give {notice} written notice before the end of the term "
            "if it does not wish to renew.",
            "7.2 Renewal is subject to the applicable rent index of the Dubai Land Department."]),
    ]) + '<div class="sig"><div>Landlord</div><div>Tenant</div></div>'


pdf("lease-v1.pdf", lease("AED 96,000", "ninety (90) days", "5.1 The Tenant may sublet the "
    "property with the Landlord’s written consent.", "", "AED 5,000"))
pdf("lease-v2.pdf", lease("AED 104,000", "sixty (60) days", "5.1 The Tenant may not sublet "
    "the property.", "3.2 A late payment fee of 2% per month applies to any overdue cheque.",
    "AED 5,000"))

# --------------------------------------------------------------------------- invoice
ROWS = [("Ergonomic office chair", 10, 450.00), ("Standing desk 160 cm", 4, 1250.00),
        ("Monitor arm, dual", 6, 320.00), ("Delivery and installation", 1, 300.00)]
sub = sum(q * p for _, q, p in ROWS)
rows = "".join(f"<tr><td>{d}</td><td class='num'>{q}</td><td class='num'>{p:,.2f}</td>"
               f"<td class='num'>{q * p:,.2f}</td></tr>" for d, q, p in ROWS)
pdf("invoice-gulf-office-supplies.pdf", f"""
<h1>TAX INVOICE</h1><p class='sub'>Gulf Office Supplies L.L.C. · Al Quoz Industrial 3, Dubai</p>
<p>Vendor: Gulf Office Supplies L.L.C.<br>TRN: 100234567800003<br>
Bill to: Al Noor Engineering Consultants<br>Invoice No: INV-2025-0412<br>
Invoice date: 03/04/2025<br>Due date: 3 May 2025<br>Currency: AED<br>Payment terms: 30 days</p>
<table><tr><th>Description</th><th class='num'>Qty</th><th class='num'>Unit price</th>
<th class='num'>Amount</th></tr>{rows}</table>
<p>Subtotal: {sub:,.2f}<br>VAT 5%: {sub * 0.05:,.2f}<br>
<b>Total due: AED {sub * 1.05:,.2f}</b></p>
<p>Bank: Emirates Commercial Bank · IBAN AE07 0331 2345 6789 0123 456</p>
""")

# --------------------------------------------------------------------------- invoice (AR)
docx_rtl("invoice-ar.docx", "فاتورة ضريبية", "مؤسسة الخليج للأدوات المكتبية", [
    ("بيانات الفاتورة", [
        "المورد: مؤسسة الخليج للأدوات المكتبية", "الرقم الضريبي: 100987654300003",
        "فاتورة إلى: شركة النور للاستشارات الهندسية", "رقم الفاتورة: ف-2025-117",
        "تاريخ الفاتورة: 12 مارس 2025", "تاريخ الاستحقاق: 11 أبريل 2025", "العملة: درهم"]),
    ("البنود", ["الوصف | الكمية | سعر الوحدة | المبلغ", "ورق طباعة A4 | 20 | 25 | 500",
                "حبر طابعة | 5 | 180 | 900", "دفاتر ملاحظات | 30 | 12 | 360"]),
    ("الإجمالي", ["المجموع الفرعي: 1,760", "ضريبة القيمة المضافة: 88", "الإجمالي: 1,848 درهم"]),
])
