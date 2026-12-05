"""Paragraphs paired as one edited paragraph although under half their words are shared: one kept
whole (or nearly) inside a longer one, one whose opening sentence survives, and a table cell's
only paragraph replaced by another in the same cell."""
from delta.diff.compare import compare
from delta.docx.parser import parse_docx
from delta.testing.makedocx import DOC, P, make_docx


def _cmp(a, b):
    return compare(parse_docx(make_docx({"word/document.xml": DOC(a)})),
                   parse_docx(make_docx({"word/document.xml": DOC(b)})))


def _kinds(c):
    return [(r.type, r.oi, r.ni) for r in c.rows]


def _both_ways(a, b):
    f, s = _cmp(a, b), _cmp(b, a)
    assert f.summary["total"] == s.summary["total"]
    return f


# ---- a paragraph kept inside a longer one -------------------------------------------------------

def test_a_title_kept_whole_inside_a_longer_one_is_one_edited_paragraph():
    c = _both_ways(P("EXECUTIVE SUMMARY FOR CONTRACT APPROVAL") + P("Kept."),
                   P("PRIVILEGED & CONFIDENTIAL - EXECUTIVE SUMMARY FOR CONTRACT APPROVAL - "
                     "CHUBB FIRE & SECURITY CANADA INC.") + P("Kept."))
    assert _kinds(c)[0] == ("changed", 0, 0)
    assert "EXECUTIVE SUMMARY FOR CONTRACT APPROVAL" in "".join(s.t for s in c.rows[0].segments if s.m == "eq")


def test_a_sentence_that_grew_a_long_tail_is_one_edited_paragraph():
    c = _both_ways(P("The negotiations secured approximately $2.14M in identified value:"),
                   P("The negotiations secured approximately $2.14M in identified savings, over the course "
                     "of five years, as indicated in the below chart. Discounts and credits are measured "
                     "against baselines from how the supplier has been invoicing and quoting existing work."))
    assert _kinds(c) == [("changed", 0, 0)]


def test_words_found_only_here_and_there_in_a_long_paragraph_do_not_pair():
    c = _cmp(P("The Owner shall pay the Contractor promptly."),
             P("The Engineer may, where the Owner so directs, shall inspect the works and pay attention "
               "to the Contractor and the schedule, and report promptly on any defect found."))
    assert [r.type for r in c.rows] == ["deleted", "inserted"]


def test_a_two_word_heading_inside_a_long_paragraph_does_not_pair():
    c = _cmp(P("Executive takeaway"),
             P("The executive takeaway is that a vendor change did not provide enough benefit to justify "
               "the additional cost and implementation risk."))
    assert [r.type for r in c.rows] == ["deleted", "inserted"]


# ---- a paragraph whose opening sentence survives ------------------------------------------------

OPEN_OLD = ("Just as important, the new agreement puts stronger controls around the relationship. It "
            "introduces a new Cyber Schedule and SLA, stronger audit and vendor governance requirements, "
            "and enhanced liability provisions. The relationship will also receive greater oversight.")
OPEN_NEW = ("Just as important, the proposed new agreement puts stronger controls around the relationship. "
            "Whereas the existing contract is on the A18 standard, the proposed new contract is on the "
            "owner's form of Master Agreement, with input from external counsel.")


def test_a_paragraph_whose_opening_sentence_survives_is_one_edited_paragraph():
    c = _both_ways(P(OPEN_OLD), P(OPEN_NEW))
    assert _kinds(c) == [("changed", 0, 0)]
    eq = "".join(s.t for s in c.rows[0].segments if s.m == "eq")
    assert "puts stronger controls around the relationship." in eq


def test_a_short_shared_opening_does_not_pair():
    c = _cmp(P("The Contractor shall: deliver the goods to the site by the end of May at its own cost."),
             P("The Contractor shall: keep records of every hour worked and give them to the Owner monthly."))
    assert [r.type for r in c.rows] == ["deleted", "inserted"]


# ---- a table cell's only paragraph replaced -----------------------------------------------------

def TBL(rows):
    """A table of rows of cells, each cell given as its paragraphs' XML."""
    return "<w:tbl>" + "".join("<w:tr>" + "".join(f"<w:tc>{c}</w:tc>" for c in r) + "</w:tr>"
                               for r in rows) + "</w:tbl>"


def _row(label, value):
    return [P(label), P(value)]


def test_a_cells_only_paragraph_replaced_is_one_edited_paragraph_in_the_cell():
    for old, new in (("11,000,000", "$11M"), ("☒", "☐"),
                     ("Access Control Security Services", "Chubb MPSA for Security & Fire Monitoring Services")):
        c = _both_ways(TBL([_row("Name:", "Acme"), _row("Value:", old), _row("Term:", "5")]),
                       TBL([_row("Name:", "Acme"), _row("Value:", new), _row("Term:", "5")]))
        assert _kinds(c) == [("equal", 0, 0), ("equal", 1, 1), ("equal", 2, 2), ("changed", 3, 3),
                             ("equal", 4, 4), ("equal", 5, 5)], (old, new)
        if old != "Access Control Security Services":
            assert c.summary["total"] == 2       # the deletion and the insertion, as before


def test_a_deleted_row_and_an_inserted_row_do_not_pair_their_cells():
    c = _cmp(TBL([_row("Name:", "Acme"), _row("Supplier Code:", "CHUBBFIRES")]),
             TBL([_row("Name:", "Acme"), _row("Region:", "East")]))
    assert sorted(r.type for r in c.rows) == ["deleted", "deleted", "equal", "equal", "inserted", "inserted"]


def test_a_cell_with_more_than_one_paragraph_is_left_to_the_usual_pairing():
    c = _cmp(TBL([[P("Value:"), P("11,000,000") + P("Note one")]]),
             TBL([[P("Value:"), P("$11M") + P("Note one")]]))
    assert sorted(r.type for r in c.rows) == ["deleted", "equal", "equal", "inserted"]


# ---- change numbers follow the page --------------------------------------------------------------

def test_new_paragraphs_before_a_paired_one_come_first_so_numbers_run_in_page_order():
    old = "The Contractor shall deliver the goods to the site by the end of May at its own cost."
    new = "The Contractor shall deliver the goods to the site by the end of June at its own cost."
    c = _cmp(P("Start.") + P("Gone entirely here.") + P(old) + P("End."),
             P("Start.") + P("A new first note.") + P("A new second note.") + P(new) + P("End."))
    assert [(r.type, r.oi, r.ni) for r in c.rows] == [
        ("equal", 0, 0), ("deleted", 1, None), ("inserted", None, 1), ("inserted", None, 2),
        ("changed", 2, 3), ("equal", 3, 4)]
    cids = [cid for r in c.rows for cid in r.cids]
    assert cids == sorted(cids)
