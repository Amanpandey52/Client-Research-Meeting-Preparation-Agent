from io import BytesIO
from xml.sax.saxutils import escape
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, KeepTogether


def build_pdf(report: dict) -> bytes:
    if report.get("status") == "incomplete":
        raise ValueError("Incomplete reports cannot be exported")
    output = BytesIO()
    doc = SimpleDocTemplate(output, pagesize=letter, rightMargin=34, leftMargin=34, topMargin=30, bottomMargin=30)
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="BriefTitle", parent=styles["Title"], fontSize=18, leading=20, alignment=TA_CENTER, spaceAfter=4))
    styles.add(ParagraphStyle(name="Small", parent=styles["BodyText"], fontSize=7.2, leading=8.5, spaceAfter=2))
    styles.add(ParagraphStyle(name="Section", parent=styles["Heading2"], fontSize=9, leading=10, spaceBefore=4, spaceAfter=2))
    story = [Paragraph(escape(report["company_name"] + " | Meeting Brief"), styles["BriefTitle"])]
    meta = "Meeting date: " + escape(report.get("meeting_date") or "Not specified")
    story += [Paragraph(meta, styles["Small"]), Paragraph("Executive summary", styles["Section"]), Paragraph(escape(report.get("executive_summary", "")), styles["Small"])]
    sections = [("Key insights", report.get("key_insights", [])), ("Use cases", report.get("use_cases", [])), ("Discovery questions", report.get("discovery_questions", [])), ("Talking points", report.get("talking_points", []))]
    for title, items in sections:
        if not items:
            continue
        story.append(Paragraph(escape(title), styles["Section"]))
        for item in items:
            if isinstance(item, dict):
                txt = f"<b>{escape(str(item.get('title', 'Use case')))}</b>: {escape(str(item.get('proposed_solution', '')))} (Value: {escape(str(item.get('expected_value', '')))}; offering: {escape(str(item.get('offering_match', '')))})."
                citations = item.get("evidence_source_ids", [])
                txt += " " + escape(" ".join(f"[{x}]" for x in citations))
            else:
                txt = escape(str(item))
            story.append(Paragraph("• " + txt, styles["Small"]))
    story += [Paragraph("Competitors", styles["Section"])]
    for item in report.get("competitors", []):
        if isinstance(item, dict):
            story.append(Paragraph("• " + escape(str(item.get("name", item.get("title", "Company")))) + ": " + escape(str(item.get("reason_comparable", ""))), styles["Small"]))
    story += [Paragraph("Recent news", styles["Section"])]
    for item in report.get("recent_news", []):
        if isinstance(item, dict):
            story.append(Paragraph("• " + escape(str(item.get("date", "Date unverified"))) + " — " + escape(str(item.get("title", ""))), styles["Small"]))
    story += [Paragraph("Sources", styles["Section"])]
    for source in report.get("sources", [])[:10]:
        url = escape(source.get("url", ""), {'"': "&quot;"})
        title = escape(source.get("title", source.get("id", "Source")))
        story.append(Paragraph(f"[{escape(source.get('id',''))}] <link href=\"{url}\" color=\"blue\">{title}</link>", styles["Small"]))
    doc.build(story)
    return output.getvalue()
