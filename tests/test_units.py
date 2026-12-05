from delta.diff.units import Loc, units
from delta.docx.parser import parse_docx
from delta.testing.makedocx import DOC, P, make_docx


def _doc(body, **parts):
    return parse_docx(make_docx({"word/document.xml": DOC(body), **parts}))


def _tbl(rows):
    return "<w:tbl>" + "".join(
        "<w:tr>" + "".join(f"<w:tc>{P(c)}</w:tc>" for c in r) + "</w:tr>" for r in rows) + "</w:tbl>"


def test_units_skip_empty_paragraphs_and_tag_table_cells():
    d = _doc(P("Intro") + P("") + _tbl([["a", "b"], ["c", "d"]]) + P("Outro"))
    us = units(d)
    assert [u.text for u in us] == ["Intro", "a", "b", "c", "d", "Outro"]
    assert [u.index for u in us] == list(range(6))
    assert us[0].loc is None and us[5].loc is None
    assert us[1].loc == Loc(0, 0, 0, 2) and us[4].loc == Loc(0, 1, 1, 2)
    assert us[0].marker == "" and us[0].bold_runs == [] and us[0].fmt_spans[0].e == 5
    assert us[0].para is d.blocks[0]


def test_units_second_table_increments_ti():
    d = _doc(_tbl([["a"]]) + _tbl([["b", "c"], ["d"]]))
    us = units(d)
    assert [u.loc for u in us] == [Loc(0, 0, 0, 1), Loc(1, 0, 0, 2), Loc(1, 0, 1, 2), Loc(1, 1, 0, 2)]


def test_loc_as_dict():
    from delta.diff.units import Loc
    assert Loc(1, 2, 3, 4).as_dict() == {"ti": 1, "ri": 2, "ci": 3, "cols": 4}


def test_note_paragraphs_follow_their_anchor_paragraph_in_the_stream():
    from delta.diff.units import walk
    from delta.model import NoteRef
    from delta.testing.makedocx import ENDNOTES, ENREF, FNREF, FOOTNOTES, PR, R
    body = (PR(R("First") + FNREF(1) + R(" para") + FNREF(2)) + P("Second") +
            PR(R("Third") + ENREF(1) + FNREF(1)))          # note 1 referenced again: its body appears once
    d = _doc(body, **{"word/footnotes.xml": FOOTNOTES({1: "Note one.\nStill one.", 2: "Note two."}),
                      "word/endnotes.xml": ENDNOTES({1: "End."})})
    w = [(p.text, where.stream, where.note) for p, _loc, where in walk(d)]
    assert w == [("First para", "body", None),
                 ("Note one.", "footnote", NoteRef("footnote", 1)), ("Still one.", "footnote", NoteRef("footnote", 1)),
                 ("Note two.", "footnote", NoteRef("footnote", 2)),
                 ("Second", "body", None),
                 ("Third", "body", None), ("End.", "endnote", NoteRef("endnote", 1))]
    us = units(d)
    assert [(u.stream, u.note) for u in us][:2] == [("body", None), ("footnote", NoteRef("footnote", 1))]
    assert us[0].note_refs == [(5, NoteRef("footnote", 1)), (10, NoteRef("footnote", 2))]


def test_a_reference_to_a_missing_note_yields_nothing():
    from delta.diff.units import walk
    from delta.testing.makedocx import FNREF, PR, R
    d = _doc(PR(R("x") + FNREF(7)))
    assert [p.text for p, _l, _w in walk(d)] == ["x"]


def _nested(rows):
    return "<w:tbl>" + "".join(
        "<w:tr>" + "".join(f"<w:tc>{c}</w:tc>" for c in r) + "</w:tr>" for r in rows) + "</w:tbl>"


def test_a_nested_table_paragraph_carries_its_place_inside_the_outer_cell():
    inner = _nested([[P("n1"), P("n2")], [P("n3"), P("n4")]])
    deeper = _nested([[P("d1")]])
    d = _doc(_nested([[P("before") + inner + P("between") + _nested([[deeper + P("x")]]) + P("after"), P("side")]]))
    got = [(u.text, u.loc) for u in units(d)]
    assert got == [
        ("before", Loc(0, 0, 0, 2)),
        ("n1", Loc(0, 0, 0, 2, ((0, 0, 0, 2),))), ("n2", Loc(0, 0, 0, 2, ((0, 0, 1, 2),))),
        ("n3", Loc(0, 0, 0, 2, ((0, 1, 0, 2),))), ("n4", Loc(0, 0, 0, 2, ((0, 1, 1, 2),))),
        ("between", Loc(0, 0, 0, 2)),
        ("d1", Loc(0, 0, 0, 2, ((1, 0, 0, 1), (0, 0, 0, 1)))), ("x", Loc(0, 0, 0, 2, ((1, 0, 0, 1),))),
        ("after", Loc(0, 0, 0, 2)), ("side", Loc(0, 0, 1, 2))]
    assert Loc(0, 0, 0, 2, ((0, 0, 1, 2),)).as_dict() == {"ti": 0, "ri": 0, "ci": 0, "cols": 2}
