"""Word's text highlight (w:highlight): read with the run, drawn as a box of its colour behind the
highlighted words on the blackline, the side panes and the PDF; never compared."""
import io

from delta.diff.compare import compare
from delta.docx.parser import parse_docx
from delta.layout.engine import layout
from delta.layout.pieces import LayoutOptions
from delta.pdf.draw import draw_page
from delta.pdf.draw import PdfOptions
from delta.pdf.rendersets import STANDARD
from delta.testing.fakefonts import FakeResolver
from delta.testing.makedocx import DOC, P, PR, R, STYLES, make_docx
from delta.testing.recpaint import RecordingPainter

FR = FakeResolver()                       # 5 pt per character at size 10, line height 12
STY = STYLES('<w:rFonts w:ascii="Fake"/><w:sz w:val="20"/>')
YELLOW = '<w:highlight w:val="yellow"/>'


def _parse(body, sty=STY):
    return parse_docx(io.BytesIO(make_docx({"word/document.xml": DOC(body), "word/styles.xml": sty})))


def _runs(doc):
    return [(r.text, r.props.highlight) for p in doc.paragraphs() for r in p.runs]


def _boxes(a, b, **opts):
    L = layout(compare(_parse(a), _parse(b)), LayoutOptions(fonts=FR, **opts))
    p = RecordingPainter()
    draw_page(L.pages[0], L.fonts, STANDARD, PdfOptions(change_bars=False), p, FR.face(None))
    return L, p


def test_the_highlight_colour_is_read_with_the_run():
    d = _parse(PR(R("plain ") + R("marked", YELLOW) + R(" dark", '<w:highlight w:val="darkBlue"/>')
                  + R(" off", '<w:highlight w:val="none"/>')))
    assert _runs(d) == [("plain ", None), ("marked", "ffff00"), (" dark", "000080"), (" off", None)]


def test_a_paragraph_styles_highlight_reaches_its_runs():
    sty = STYLES('<w:rFonts w:ascii="Fake"/><w:sz w:val="20"/>',
                 '<w:style w:type="paragraph" w:styleId="Note"><w:rPr>' + YELLOW + '</w:rPr></w:style>')
    d = _parse(P("styled", ppr='<w:pStyle w:val="Note"/>'), sty)
    assert _runs(d) == [("styled", "ffff00")]


def test_adding_or_removing_a_highlight_is_not_a_change():
    c = compare(_parse(P("Same words here.")), _parse(P("Same words here.", rpr=YELLOW)))
    assert [(r.type, r.fmt_changed) for r in c.rows] == [("equal", False)]
    assert c.summary["total"] == 0 and c.summary["formatting"] == 0


def test_highlighted_words_get_a_box_of_their_colour_behind_them_before_their_text():
    body = PR(R("aa ") + R("bbbb", YELLOW) + R(" cc"))
    L, p = _boxes(body, body)
    ln = L.pages[0].lines[0]
    run = next(g for g in ln.runs if g.text == "bbbb")
    assert run.highlight == "ffff00"
    boxes = [o for o in p.ops if o[0] == "box"]
    assert boxes == [("box", round(run.x, 2), round(ln.top, 2), round(run.w, 2), round(ln.height, 2), "ffff00")]
    k_box = p.ops.index(boxes[0])
    k_text = next(k for k, o in enumerate(p.ops) if o[0] == "text" and o[3] == "bbbb")
    assert k_box < k_text


def test_inserted_and_deleted_highlighted_text_is_highlighted_too():
    L, p = _boxes(PR(R("keep ") + R("gone", YELLOW)), PR(R("keep ") + R("new", YELLOW)))
    runs = {g.text: g for g in L.pages[0].lines[0].runs}
    boxes = [o for o in p.ops if o[0] == "box" and o[5] == "ffff00"]
    # "gone", the plain space drawn between a replaced word and its replacement, and "new": one band
    assert [b[1] for b in boxes] == [round(runs["gone"].x, 2), round(runs["gone"].x + runs["gone"].w, 2),
                                     round(runs["new"].x, 2)]
    assert round(boxes[-1][1] + boxes[-1][3], 2) == round(runs["new"].x + runs["new"].w, 2)


def test_the_page_model_carries_the_highlight_only_where_there_is_one():
    body = PR(R("aa ") + R("bbbb", YELLOW))
    L, _ = _boxes(body, body)
    runs = L.to_dict()["pages"][0]["lines"][0]["runs"]
    assert {r["t"]: r.get("hl") for r in runs} == {"aa": None, " ": None, "bbbb": "ffff00"}
    assert all("hl" not in r for r in runs if r["t"] != "bbbb")


def test_the_side_panes_draw_the_highlight():
    body = PR(R("aa ") + R("bbbb", YELLOW))
    for side in ("original", "modified"):
        _, p = _boxes(body, body, side=side)
        assert [o[5] for o in p.ops if o[0] == "box"] == ["ffff00"], side
