import io

from delta.diff.compare import compare
from delta.docx.parser import parse_docx
from delta.layout.blocks import Ctx, ParaBlock
from delta.layout.merged import merged_items
from delta.layout.pieces import LayoutOptions
from delta.layout.tables import PAD_X, TableRowBlock, table_blocks, table_maps, table_runs
from delta.testing.makedocx import DOC, P, STYLES, TBL, make_docx
from delta.testing.fakefonts import FakeResolver

FR = FakeResolver()                       # 5 pt per character at size 10, line height 12
STY = STYLES('<w:rFonts w:ascii="Fake"/><w:sz w:val="20"/>')


def _parse(body):
    return parse_docx(io.BytesIO(make_docx({"word/document.xml": DOC(body), "word/styles.xml": STY})))


def _items(body_a, body_b):
    c = compare(_parse(body_a), _parse(body_b))
    return c, merged_items(c)


def _ctx(c, content_w=200.0, avail_h=600.0, **opts):
    d = c.b_doc
    return Ctx(c, LayoutOptions(fonts=FR, **opts), FR, content_w, avail_h, d.default_font, d.default_size_pt,
               d.default_tab_pt)


def _blocks(c, items, **kw):
    (s, e), = table_runs(items, table_maps(c))
    return table_blocks(items[s:e], _ctx(c, **kw))


def _tbl(rows, grid=None, tblpr=""):
    return P("intro") + TBL(rows, grid, tblpr) + P("outro")


def test_table_runs_split_adjacent_tables_and_stop_at_body_text():
    body = P("i") + TBL([["a"]]) + TBL([["b"]]) + P("o") + TBL([["c", "d"]])
    c, items = _items(body, body)
    assert table_runs(items, table_maps(c)) == [(1, 2), (2, 3), (4, 6)]


def test_two_column_row_geometry():
    body = _tbl([["aaaa", "bb"]])
    c, items = _items(body, body)
    (blk,) = _blocks(c, items)
    assert isinstance(blk, TableRowBlock)
    assert (blk.x, blk.w, blk.height, blk.line_heights, blk.changed) == (0, 200, 12, [12], False)
    assert [(cell.x, cell.w) for cell in blk.cells] == [(0, 100), (100, 100)]
    assert [len(cell.paras) for cell in blk.cells] == [1, 1]


def test_row_height_is_the_tallest_cell():
    body = _tbl([["aaaa bbbb cccc dddd eeee ffff gggg hhhh", "x"]])   # cell text width 89.2 -> 3 lines
    c, items = _items(body, body)
    (blk,) = _blocks(c, items)
    assert blk.height == 36 and len(blk.cells[0].paras[0].lines) == 3


def test_grid_widths_scale_down_to_the_content_width():
    body = _tbl([["a", "b"]], grid=[6000, 2000])                         # 300 + 100 pt into 200 pt
    c, items = _items(body, body)
    (blk,) = _blocks(c, items)
    assert [(cell.x, cell.w) for cell in blk.cells] == [(0, 150), (150, 50)] and blk.w == 200


def test_grid_widths_are_kept_when_they_fit():
    body = _tbl([["a", "b"]], grid=[1440, 1440])
    c, items = _items(body, body)
    (blk,) = _blocks(c, items)
    assert [(cell.x, cell.w) for cell in blk.cells] == [(0, 72), (72, 72)] and blk.w == 144


def test_table_indent_shifts_the_row_and_narrows_it():
    body = _tbl([["a", "b"]], tblpr='<w:tblPr><w:tblInd w:w="720" w:type="dxa"/></w:tblPr>')
    c, items = _items(body, body)
    (blk,) = _blocks(c, items)
    assert blk.x == 36 and blk.w == 164 and [cell.w for cell in blk.cells] == [82, 82]


def test_grid_span_cell_covers_two_columns():
    body = (P("i") + '<w:tbl><w:tr><w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr>' + P("wide") + "</w:tc></w:tr>"
            "<w:tr><w:tc>" + P("a") + "</w:tc><w:tc>" + P("b") + "</w:tc></w:tr></w:tbl>" + P("o"))
    c, items = _items(body, body)
    r1, r2 = _blocks(c, items)
    assert [(cell.x, cell.w) for cell in r1.cells] == [(0, 200)]
    assert [(cell.x, cell.w) for cell in r2.cells] == [(0, 100), (100, 100)]


def test_row_heights_exact_and_at_least():
    body = (P("i") + '<w:tbl><w:tr><w:trPr><w:trHeight w:val="600" w:hRule="exact"/></w:trPr><w:tc>' + P("a")
            + "</w:tc></w:tr><w:tr><w:trPr><w:trHeight w:val=\"400\"/></w:trPr><w:tc>" + P("b")
            + "</w:tc></w:tr><w:tr><w:trPr><w:trHeight w:val=\"100\"/></w:trPr><w:tc>" + P("c")
            + "</w:tc></w:tr></w:tbl>" + P("o"))
    c, items = _items(body, body)
    assert [b.height for b in _blocks(c, items)] == [30, 20, 12]


def test_changed_cell_flags_the_row_and_collects_change_numbers():
    a = _tbl([["h", "x"], ["old value", "y"]])
    b = _tbl([["h", "x"], ["new value", "y"]])
    c, items = _items(a, b)
    r1, r2 = _blocks(c, items)
    assert (r1.changed, r1.cids) == (False, []) and (r2.changed, r2.cids) == (True, [1, 2])


def test_deleted_row_comes_from_the_original_table():
    a = _tbl([["h"], ["gone"]])
    b = _tbl([["h"]])
    c, items = _items(a, b)
    r1, r2 = _blocks(c, items)
    assert r2.changed and r2.cells[0].paras[0].lines[0].runs[0].piece.mode == "del"
    assert (r2.cells[0].x, r2.cells[0].w) == (0, 200)


def test_hidden_deleted_row_is_dropped_but_equal_rows_stay_under_hide_unchanged():
    a = _tbl([["h", "x"], ["gone", "y"]])
    b = _tbl([["h", "x"]])
    c, items = _items(a, b)
    assert len(_blocks(c, items, show_deletions=False)) == 1
    assert len(_blocks(c, items, show_equal=False)) == 2


def _raw_row(*cells):
    return "<w:tr>" + "".join("<w:tc>" + c + "</w:tc>" for c in cells) + "</w:tr>"


def test_page_tall_row_stays_a_row_cut_at_its_line_tops():
    # One cell of six one-line paragraphs (12 pt each), on a 40 pt page: the row keeps its cells
    # and borders and may break before any of its lines.
    body = P("intro") + "<w:tbl>" + _raw_row("".join(P(f"line{i}") for i in range(6))) + "</w:tbl>" + P("outro")
    c, items = _items(body, body)
    (blk,) = _blocks(c, items, avail_h=40)
    assert isinstance(blk, TableRowBlock) and blk.height == 72
    assert blk.line_heights == [12] * 6


def test_page_tall_row_is_cut_only_where_no_cell_has_a_line_across():
    # Cell B's lines sit 6 pt lower (space before), so they straddle A's line tops at 12 and 24;
    # the first cut where every cell is between lines is 36, after B has ended.
    spaced = P("b1", ppr='<w:spacing w:before="120"/>') + P("b2")
    body = (P("intro") + "<w:tbl>" + _raw_row("".join(P(f"a{i}") for i in range(6)), spaced) + "</w:tbl>"
            + P("outro"))
    c, items = _items(body, body)
    (blk,) = _blocks(c, items, avail_h=40)
    assert isinstance(blk, TableRowBlock)
    assert blk.line_heights == [36, 12, 12, 12]


def test_row_that_fits_a_page_is_one_piece():
    body = P("intro") + "<w:tbl>" + _raw_row(P("a") + P("b") + P("c")) + "</w:tbl>" + P("outro")
    c, items = _items(body, body)
    (blk,) = _blocks(c, items)
    assert blk.line_heights == [36]


def test_page_tall_row_with_nowhere_to_cut_degrades_to_stacked_paragraphs():
    body = _tbl([["aaaa", "bb"]])
    c, items = _items(body, body)
    blocks = _blocks(c, items, avail_h=20)          # any row taller than 8 pt is "page-tall"
    assert [type(b) for b in blocks] == [ParaBlock, ParaBlock]
    assert [(b.x, b.space_after) for b in blocks] == [(0, 2), (0, 2)]


def test_empty_cell_paragraph_still_gives_the_row_a_line():
    body = _tbl([["", "x"]])
    c, items = _items(body, body)
    (blk,) = _blocks(c, items)
    assert blk.height == 12 and blk.cells[0].paras[0].lines[0].runs == []


def test_first_row_inherits_a_page_break_before():
    body = P("i") + "<w:p><w:r><w:br w:type=\"page\"/></w:r></w:p>" + TBL([["a"]]) + P("o")
    c, items = _items(body, body)
    (blk,) = _blocks(c, items)
    assert blk.page_break_before


def test_deleted_paragraph_inside_a_cell_stays_in_its_row():
    a = (P("i") + "<w:tbl><w:tr><w:tc>" + P("keep me") + P("drop me") + "</w:tc><w:tc>" + P("second")
         + "</w:tc></w:tr></w:tbl>" + P("o"))
    b = _tbl([["keep me", "second"]])
    c, items = _items(a, b)
    (blk,) = _blocks(c, items)
    assert [len(cell.paras) for cell in blk.cells] == [2, 1] and blk.changed
    assert blk.cells[0].paras[1].lines[0].runs[0].piece.mode == "del"


def test_deleted_paragraph_in_the_last_cell_stays_in_its_row():
    a = (P("i") + "<w:tbl><w:tr><w:tc>" + P("first") + "</w:tc><w:tc>" + P("keep me") + P("drop me")
         + "</w:tc></w:tr></w:tbl>" + P("o"))
    b = _tbl([["first", "keep me"]])
    c, items = _items(a, b)
    (blk,) = _blocks(c, items)
    assert [len(cell.paras) for cell in blk.cells] == [1, 2] and blk.changed


def test_deleted_table_before_a_kept_table_keeps_its_own_geometry():
    a = P("i") + TBL([["gone"]]) + TBL([["k1", "k2"]]) + P("o")
    b = P("i") + TBL([["k1", "k2"]]) + P("o")
    c, items = _items(a, b)
    runs = table_runs(items, table_maps(c))
    assert len(runs) == 2
    (d,) = table_blocks(items[runs[0][0]:runs[0][1]], _ctx(c))
    assert [(cell.x, cell.w) for cell in d.cells] == [(0, 200)] and d.changed
    (k,) = table_blocks(items[runs[1][0]:runs[1][1]], _ctx(c))
    assert [(cell.x, cell.w) for cell in k.cells] == [(0, 100), (100, 100)] and not k.changed


def test_whole_deleted_row_stays_in_the_surviving_table():
    a = _tbl([["h", "x"], ["gone", "y"]])
    b = _tbl([["h", "x"]])
    c, items = _items(a, b)
    assert len(table_runs(items, table_maps(c))) == 1
    r1, r2 = _blocks(c, items)
    assert [(cell.x, cell.w) for cell in r2.cells] == [(0, 100), (100, 100)] and r2.changed


def test_overflow_cell_beyond_the_grid_gets_no_width():
    body = (P("i") + '<w:tbl><w:tblGrid><w:gridCol w:w="1440"/><w:gridCol w:w="1440"/></w:tblGrid><w:tr><w:tc>'
            + P("a") + "</w:tc><w:tc>" + P("b") + "</w:tc><w:tc>" + P("c") + "</w:tc></w:tr></w:tbl>" + P("o"))
    c, items = _items(body, body)
    (blk,) = _blocks(c, items)
    assert [(cell.x, cell.w) for cell in blk.cells] == [(0, 72), (72, 72), (144, 0)]


def _ntbl(rows, grid=None, jc=""):
    g = ("<w:tblGrid>" + "".join(f'<w:gridCol w:w="{w}"/>' for w in grid) + "</w:tblGrid>") if grid else ""
    pr = f'<w:tblPr><w:jc w:val="{jc}"/></w:tblPr>' if jc else ""
    return "<w:tbl>" + pr + g + "".join(
        "<w:tr>" + "".join(f"<w:tc>{P(c)}</w:tc>" for c in r) + "</w:tr>" for r in rows) + "</w:tbl>"


def _outer(cell_xml, grid=4000):
    return (P("intro") + f'<w:tbl><w:tblGrid><w:gridCol w:w="{grid}"/></w:tblGrid><w:tr><w:tc>' + cell_xml
            + "</w:tc></w:tr></w:tbl>" + P("outro"))


def test_a_nested_table_is_laid_out_as_rows_inside_its_cell():
    # outer cell 200 pt wide; nested grid 1000 + 2000 twips = 50 + 100 pt, left aligned in the cell
    body = _outer(P("top") + _ntbl([["n1", "n2"], ["n3", "n4"]], grid=[1000, 2000]) + P("end"))
    c, items = _items(body, body)
    (blk,) = _blocks(c, items)
    (cell,) = blk.cells
    kinds = [type(x).__name__ for x in cell.paras]
    assert kinds == ["ParaBlock", "NestedRow", "NestedRow", "ParaBlock"]
    assert blk.height == 48
    lines = {pb.lines[li].runs[0].text: (x, top) for x, _w, pb, li, _ln, top in blk.cell_lines()}
    content = PAD_X                       # the outer cell's content left, row-relative
    assert lines["top"] == (content, 0) and lines["end"] == (content, 36)
    assert lines["n1"] == (content + PAD_X, 12) and lines["n2"] == (content + 50 + PAD_X, 12)
    assert lines["n4"] == (content + 50 + PAD_X, 24)
    boxes = [(round(x, 2), top, w, h) for x, top, w, h, _vm in blk.nested_boxes()]
    assert boxes == [(content, 12, 50, 12), (content + 50, 12, 100, 12),
                     (content, 24, 50, 12), (content + 50, 24, 100, 12)]


def test_a_centred_nested_table_sits_in_the_middle_of_the_cell():
    body = _outer(_ntbl([["n1"]], grid=[1000], jc="center"))
    c, items = _items(body, body)
    (blk,) = _blocks(c, items)
    (x, _top, w, _h, _vm), = blk.nested_boxes()
    assert w == 50 and x == PAD_X + (200 - 2 * PAD_X - 50) / 2


def test_a_deleted_nested_row_is_its_own_nested_row_in_the_cell():
    a = _outer(_ntbl([["k1", "k2"], ["gone1", "gone2"]], grid=[1000, 2000]))
    b = _outer(_ntbl([["k1", "k2"]], grid=[1000, 2000]))
    c, items = _items(a, b)
    (blk,) = _blocks(c, items)
    rows = [x for x in blk.cells[0].paras if type(x).__name__ == "NestedRow"]
    assert len(rows) == 2
    texts = [[pb.lines[0].runs[0].text for cl in r.cells for pb in cl.paras] for r in rows]
    assert texts == [["k1", "k2"], ["gone1", "gone2"]]
    assert blk.changed


def test_a_page_tall_row_never_breaks_inside_a_nested_row():
    # the nested row's left cell holds three lines: no cut may fall at 24 or 36 (inside it)
    nested = "<w:tbl><w:tr><w:tc>" + P("a") + P("b") + P("c") + "</w:tc><w:tc>" + P("z") + "</w:tc></w:tr></w:tbl>"
    body = _outer(P("p0") + nested + P("p1") + P("p2"))
    c, items = _items(body, body)
    (blk,) = _blocks(c, items, avail_h=40)
    assert blk.bands == [0, 12, 48, 60, 72]
