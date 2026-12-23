"""The two PDFs the Telegram bot sends for a draw, styled like the AdisBeauty website (plum, gold, cream).

* "locked":  bidding just closed. Everyone who bid, with the phone hidden in the middle and the bid shown as **.**
* "result":  the result is out. All bids ranked, best first; the winner is highlighted.

Amharic needs a font that has Ethiopic letters. Put NotoSansEthiopic-Regular.ttf and NotoSansEthiopic-Bold.ttf in
draws/fonts/ (free, SIL Open Font License). Without them the PDF looks for a system font (Ebrima/Nyala on Windows,
Noto on Linux); if none exists the PDF is written in English only.
"""
import io
import re
from functools import lru_cache
from pathlib import Path

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .models import Draw
from .ranking import participants, ranking

INK, PLUM, GOLD = colors.HexColor("#1d1233"), colors.HexColor("#3a1d5c"), colors.HexColor("#e2b04a")
CREAM, TINT, LINE = colors.HexColor("#fbf6f1"), colors.HexColor("#f4ece6"), colors.HexColor("#e6dcd3")
MUTED, ROSE, WIN = colors.HexColor("#6d647a"), colors.HexColor("#e0476b"), colors.HexColor("#fff3cf")

FONT_DIR = Path(__file__).parent / "fonts"
_ETHIOPIC = re.compile(r"([\u1200-\u139f\u2d80-\u2ddf\uab00-\uab2f]+)")
_CANDIDATES = [  # (regular, bold)
    (FONT_DIR / "NotoSansEthiopic-Regular.ttf", FONT_DIR / "NotoSansEthiopic-Bold.ttf"),
    (Path("C:/Windows/Fonts/ebrima.ttf"), Path("C:/Windows/Fonts/ebrimabd.ttf")),
    (Path("C:/Windows/Fonts/nyala.ttf"), Path("C:/Windows/Fonts/nyala.ttf")),
    (Path("/usr/share/fonts/truetype/noto/NotoSansEthiopic-Regular.ttf"), Path("/usr/share/fonts/truetype/noto/NotoSansEthiopic-Bold.ttf")),
    (Path("/usr/share/fonts/opentype/noto/NotoSansEthiopic-Regular.ttf"), Path("/usr/share/fonts/opentype/noto/NotoSansEthiopic-Bold.ttf")),
]

TEXT = {
    "en": {
        "locked_title": "Bidding is closed", "result_title": "Draw result",
        "locked_note": "Nobody can bid any more. Bid amounts stay hidden until the result is announced.",
        "draw_date": "Result at", "bidders": "Bidders", "bids": "Bids", "winning": "Winning bid", "winner": "Winner",
        "n": "#", "rank": "Rank", "who": "Participant", "phone": "Phone", "bid": "Bid (ETB)", "state": "Result",
        "winner_tag": "WINNER", "unique": "Unique", "shared": "Shared",
        "rule": "The lowest bid that only one person made wins. The winner pays exactly their bid.",
        "foot": "Names and phone numbers are shortened to protect privacy.", "made": "Generated",
        "none": "Nobody bid on this draw.",
    },
    "am": {
        "locked_title": "ጨረታው ተዘግቷል", "result_title": "የዕጣ ውጤት",
        "locked_note": "ከዚህ በኋላ ማንም መጫረት አይችልም። ውጤቱ እስኪታወጅ ድረስ የጨረታ መጠኖች ተደብቀው ይቆያሉ።",
        "draw_date": "ውጤት የሚወጣበት", "bidders": "ተጫራቾች", "bids": "ጨረታዎች", "winning": "አሸናፊ ጨረታ", "winner": "አሸናፊ",
        "n": "#", "rank": "ደረጃ", "who": "ተሳታፊ", "phone": "ስልክ", "bid": "ጨረታ (ብር)", "state": "ውጤት",
        "winner_tag": "አሸናፊ", "unique": "ልዩ", "shared": "የጋራ",
        "rule": "በአንድ ሰው ብቻ የተሰጠው ዝቅተኛ ጨረታ ያሸንፋል። አሸናፊው የሚከፍለው ልክ ጨረታውን ነው።",
        "foot": "ግላዊነትን ለመጠበቅ ስሞች እና ስልኮች ተቀንሰው ይታያሉ።", "made": "የተዘጋጀው",
        "none": "በዚህ ዕጣ ላይ ማንም አልጫረተም።",
    },
}


@lru_cache(maxsize=1)
def _register_ethiopic() -> bool:
    """Register an Ethiopic font under the names "Ethiopic" and "Ethiopic-Bold". True when one was found."""
    for regular, bold in _CANDIDATES:
        if regular.exists():
            try:
                pdfmetrics.registerFont(TTFont("Ethiopic", str(regular)))
                pdfmetrics.registerFont(TTFont("Ethiopic-Bold", str(bold if bold.exists() else regular)))
                return True
            except Exception:  # a broken font file: try the next one
                continue
    return False


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def rich(text: str, bold: bool = False) -> str:
    """Escape for ReportLab and put Ethiopic letters in the Ethiopic font (Latin text keeps Helvetica)."""
    text = _esc(text)
    if not _register_ethiopic():
        return _ETHIOPIC.sub("?", text)
    face = "Ethiopic-Bold" if bold else "Ethiopic"
    return _ETHIOPIC.sub(lambda m: f'<font name="{face}">{m.group(1)}</font>', text)


def _logo(canvas, x, y, size):
    """The AdisBeauty mark: a rounded square with a bold gold A."""
    canvas.saveState()
    canvas.setFillColor(colors.Color(1, 1, 1, alpha=0.12))
    canvas.roundRect(x, y, size, size, size * 0.25, stroke=0, fill=1)
    canvas.setFillColor(GOLD)
    canvas.setFont("Helvetica-Bold", size * 0.7)
    canvas.drawCentredString(x + size / 2, y + size * 0.2, "A")
    canvas.restoreState()


def _page(label: str, made: str, foot: str):
    def draw(canvas, doc):
        w, h = A4
        canvas.saveState()
        canvas.setFillColor(CREAM)
        canvas.rect(0, 0, w, h, stroke=0, fill=1)
        band = 30 * mm
        canvas.setFillColor(INK)
        canvas.rect(0, h - band, w, band, stroke=0, fill=1)
        canvas.setFillColor(PLUM)  # a soft second colour on the right, like the website's hero
        canvas.rect(w * 0.55, h - band, w * 0.45, band, stroke=0, fill=1)
        _logo(canvas, 18 * mm, h - band + 7 * mm, 16 * mm)
        canvas.setFillColor(colors.white)
        canvas.setFont("Helvetica-Bold", 22)
        canvas.drawString(38 * mm, h - band + 12.5 * mm, "Adis")
        canvas.setFillColor(GOLD)
        canvas.drawString(38 * mm + canvas.stringWidth("Adis", "Helvetica-Bold", 22), h - band + 12.5 * mm, "Beauty")
        canvas.setFillColor(colors.HexColor("#d9cfe8"))
        canvas.setFont("Helvetica", 9)
        canvas.drawRightString(w - 18 * mm, h - band + 12.5 * mm, label)
        canvas.setFillColor(MUTED)
        canvas.setFont("Helvetica", 8)
        canvas.drawString(18 * mm, 11 * mm, made)
        canvas.drawRightString(w - 18 * mm, 11 * mm, f"{doc.page}")
        canvas.setStrokeColor(LINE)
        canvas.line(18 * mm, 16 * mm, w - 18 * mm, 16 * mm)
        canvas.restoreState()
    return draw


def _styles(am: bool):
    base = dict(fontName="Helvetica", textColor=INK, leading=14)
    return {
        "h1": ParagraphStyle("h1", fontName="Times-Bold", fontSize=26, leading=30, textColor=INK, spaceAfter=4),
        "sub": ParagraphStyle("sub", fontSize=10.5, textColor=MUTED, leading=15, spaceAfter=10, fontName="Helvetica"),
        "cell": ParagraphStyle("cell", fontSize=10, **{**base, "leading": 13}),
        "cellb": ParagraphStyle("cellb", fontSize=10, **{**base, "fontName": "Helvetica-Bold", "leading": 13}),
        "head": ParagraphStyle("head", fontSize=9, fontName="Helvetica-Bold", textColor=colors.white, leading=12),
        "note": ParagraphStyle("note", fontSize=9.5, textColor=PLUM, leading=14, fontName="Helvetica"),
        "tiny": ParagraphStyle("tiny", fontSize=8.5, textColor=MUTED, leading=12, alignment=TA_CENTER, fontName="Helvetica"),
        "big": ParagraphStyle("big", fontSize=15, fontName="Helvetica-Bold", textColor=PLUM, leading=19),
    }


def _stat_boxes(pairs, st, width):
    """A row of small cards: [(label, value), ...]."""
    cells = [[Paragraph(f'<font size="8" color="#6d647a">{rich(k)}</font>', st["cell"]), Paragraph(rich(v, True), st["big"])]
             for k, v in pairs]
    t = Table([[c for c in cells]], colWidths=[width / len(cells)] * len(cells))
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, LINE), ("INNERGRID", (0, 0), (-1, -1), 0.6, LINE),
                           ("BACKGROUND", (0, 0), (-1, -1), colors.white), ("TOPPADDING", (0, 0), (-1, -1), 8),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 8), ("LEFTPADDING", (0, 0), (-1, -1), 10),
                           ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return t


def _table(header, rows, widths, st, highlight=()):
    data = [[Paragraph(rich(h, True), st["head"]) for h in header]] + rows
    t = Table(data, colWidths=widths, repeatRows=1)
    style = [("BACKGROUND", (0, 0), (-1, 0), PLUM), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
             ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
             ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
             ("LINEBELOW", (0, 1), (-1, -1), 0.4, LINE), ("BOX", (0, 0), (-1, -1), 0.6, LINE)]
    for i in range(1, len(data)):
        style.append(("BACKGROUND", (0, i), (-1, i), colors.white if i % 2 else TINT))
    for i in highlight:  # winner row
        style += [("BACKGROUND", (0, i), (-1, i), WIN), ("LINEABOVE", (0, i), (-1, i), 1.2, GOLD),
                  ("LINEBELOW", (0, i), (-1, i), 1.2, GOLD)]
    t.setStyle(TableStyle(style))
    return t


def build_pdf(draw: Draw, stage: str, lang: str = "en") -> bytes:
    """The PDF for one draw. stage = "locked" or "result". `lang` falls back to English without an Ethiopic font."""
    lang = lang if lang in TEXT and (lang == "en" or _register_ethiopic()) else "en"
    tx, st = TEXT[lang], _styles(lang == "am")
    width = A4[0] - 36 * mm
    title = draw.item.name_for(lang)
    when = timezone.localtime(draw.draw_date).strftime("%d %b %Y, %H:%M")
    made = f"{TEXT['en']['made']} {timezone.localtime(timezone.now()):%d %b %Y, %H:%M} · AdisBeauty"  # canvas text: Latin only
    story = [Spacer(1, 4 * mm), Paragraph(rich(tx["locked_title" if stage == "locked" else "result_title"]), st["sub"]),
             Paragraph(rich(title), st["h1"])]

    people = draw.bids.values("customer").distinct().count()

    if stage == "locked":
        rows_data = participants(draw)
        story += [Spacer(1, 2 * mm),
                  _stat_boxes([(tx["bidders"], str(people)), (tx["bids"], str(len(rows_data))), (tx["draw_date"], when)], st, width),
                  Spacer(1, 4 * mm), Paragraph(f"🔒 {rich(tx['locked_note'])}".replace("🔒 ", ""), st["note"]), Spacer(1, 5 * mm)]
        if rows_data:
            rows = [[Paragraph(str(r["number"]), st["cell"]), Paragraph(rich(r["name"], True), st["cellb"]),
                     Paragraph(_esc(r["phone"]), st["cell"]), Paragraph("**.**", st["cellb"])] for r in rows_data]
            story.append(_table([tx["n"], tx["who"], tx["phone"], tx["bid"]], rows,
                                [14 * mm, width - 14 * mm - 52 * mm - 32 * mm, 52 * mm, 32 * mm], st))
        else:
            story.append(Paragraph(rich(tx["none"]), st["note"]))
    else:
        ranked = ranking(draw)
        win = next((r for r in ranked if r["status"] == "winner"), None)
        boxes = [(tx["bidders"], str(people)), (tx["bids"], str(len(ranked)))]
        if win:
            boxes += [(tx["winner"], win["name"]), (tx["winning"], f"{win['amount']} ETB")]
        story += [Spacer(1, 2 * mm), _stat_boxes(boxes, st, width), Spacer(1, 4 * mm),
                  Paragraph(rich(tx["rule"]), st["note"]), Spacer(1, 5 * mm)]
        tags = {"winner": f"🏆 {tx['winner_tag']}".replace("🏆 ", ""), "unique": tx["unique"], "shared": tx["shared"]}
        rows = [[Paragraph(str(r["rank"]), st["cellb"] if r["status"] == "winner" else st["cell"]),
                 Paragraph(rich(r["name"], True), st["cellb"]), Paragraph(_esc(r["phone"]), st["cell"]),
                 Paragraph(r["amount"], st["cellb"]), Paragraph(rich(tags[r["status"]], r["status"] == "winner"), st["cellb"] if r["status"] == "winner" else st["cell"])]
                for r in ranked]
        if rows:
            story.append(_table([tx["rank"], tx["who"], tx["phone"], tx["bid"], tx["state"]], rows,
                                [16 * mm, width - 16 * mm - 48 * mm - 30 * mm - 30 * mm, 48 * mm, 30 * mm, 30 * mm], st,
                                highlight=[i for i, r in enumerate(ranked, 1) if r["status"] == "winner"]))
        else:
            story.append(Paragraph(rich(tx["none"]), st["note"]))
    story += [Spacer(1, 8 * mm), Paragraph(rich(tx["foot"]), st["tiny"])]

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=38 * mm, bottomMargin=22 * mm,
                            title=f"AdisBeauty · {draw.item.name_en}", author="AdisBeauty")
    label = {"locked": "Bidders list", "result": "Result & ranking"}[stage]
    page = _page(label, made, "")
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return buf.getvalue()
