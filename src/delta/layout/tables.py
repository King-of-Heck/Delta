"""Table rows as atomic layout blocks.

A table is a run of consecutive merged items carrying a table location, grouped into visual rows
by the revised-side table and row each item belongs to -- an original-side table or row joins the
revised one holding any paragraph the two still share, and is its own only when nothing survives,
so a deleted paragraph or row from the original sits inside the revised row it was part of. Column geometry comes from the revised-side table (the original
side only when the whole table was deleted): grid widths, scaled down when wider than the content
width, equal columns when there is no grid; a cell's x/width follow the model row's grid spans.
Row height is the tallest cell (Word's default cell margins: 5.4 pt left/right, none top/bottom),
raised to trHeight for atLeast, fixed for exact. A row that fits a page never splits across pages.
A row taller than the page may break before any line top that no cell has a line across (`cuts`):
it is placed as one boxed piece per page. Only when there is no such place does it degrade to
stacked paragraphs so line-level breaking applies (never off-page).
Equal rows stay in the table under hide-unchanged; hidden inserted/deleted rows are dropped.

A table nested in a cell is laid out the same way inside the cell's content box, its rows
(`NestedRow`) stacked among the cell's paragraphs and its cell boxes drawn with the row's own;
a page-tall row never breaks inside a nested row. A table's w:jc places it left, centred or right
in its container.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..model import Table
from .blocks import collapse_spacing, Ctx, ParaBlock, para_block
from .merged import Item
from .pieces import visible

PAD_X = 5.4        # Word default cell margins: 108 twips left and right
PAD_Y = 0.0        # none top/bottom
MIN_CELL_W = 20.0


@dataclass
class CellLayout:
    x: float
    w: float
    paras: list                 # ParaBlock and NestedRow, top to bottom
    v_merge_continue: bool

    @property
    def height(self) -> float:
        return sum(p.space_before + p.height + p.space_after for p in self.paras)


@dataclass
class NestedRow:
    """One row of a table nested in a cell, stacked among the cell's paragraphs."""
    x: float                    # the nested table's left edge, from the containing cell's content left
    w: float
    cells: list[CellLayout]     # x from the nested table's left edge
    height: float
    changed: bool
    cids: list[int]
    space_before: float = 0.0
    space_after: float = 0.0


def _flow_lines(paras: list, x: float, w: float, y: float):
    cy = y
    for el in paras:
        if isinstance(el, NestedRow):
            for nc in el.cells:
                yield from _flow_lines(nc.paras, x + el.x + nc.x + PAD_X, max(MIN_CELL_W, nc.w - 2 * PAD_X), cy + PAD_Y)
            cy += el.height
            continue
        cy += el.space_before
        for li, line in enumerate(el.lines):
            yield x, w, el, li, line, cy
            cy += line.height
        cy += el.space_after


def _flow_boxes(paras: list, x: float, y: float):
    cy = y
    for el in paras:
        if isinstance(el, NestedRow):
            for nc in el.cells:
                yield x + el.x + nc.x, cy, nc.w, el.height, nc.v_merge_continue
                yield from _flow_boxes(nc.paras, x + el.x + nc.x + PAD_X, cy + PAD_Y)
            cy += el.height
        else:
            cy += el.space_before + el.height + el.space_after


@dataclass
class TableRowBlock:
    cells: list[CellLayout]
    x: float
    w: float
    height: float
    section: int
    changed: bool
    cids: list[int]
    space_before: float = 0.0
    space_after: float = 0.0
    keep_next: bool = False
    keep_lines: bool = False
    page_break_before: bool = False
    line_notes: list | None = None    # per band: the footnote keys first referenced in it (engine)
    cuts: list[float] | None = None   # page-tall row: [0, ..., height], the places it may break (row offsets)

    @property
    def bands(self) -> list[float]:
        """[0, ..., height]: the row's break points, just its top and bottom for a row kept whole."""
        return self.cuts if self.cuts else [0.0, self.height]

    @property
    def line_heights(self) -> list[float]:
        b = self.bands
        return [b[i + 1] - b[i] for i in range(len(b) - 1)]

    def cell_lines(self):
        """(x, avail width, para block, line index, line, top) for every line, in cell order, nested
        tables' lines in place: x is the left of the line's cell content and top its offset, both
        from the row's top left."""
        for c in self.cells:
            yield from _flow_lines(c.paras, c.x + PAD_X, max(MIN_CELL_W, c.w - 2 * PAD_X), PAD_Y)

    def nested_boxes(self):
        """(x, top, w, h, v_merge_continue) of every nested table cell, from the row's top left."""
        for c in self.cells:
            yield from _flow_boxes(c.paras, c.x + PAD_X, PAD_Y)


def row_cuts(cells: list[CellLayout], height: float) -> list[float] | None:
    """[0, ..., height]: the line tops (after the first) where a row may break -- no cell has a line
    across them -- or None when there is none."""
    row = TableRowBlock(cells, 0.0, 0.0, height, 0, False, [])
    spans = [(top, top + line.height) for _x, _w, _pb, _li, line, top in row.cell_lines()]
    tops = {t for t, _b in spans}
    spans += [(top, top + h) for _x, top, _w, h, _vm in row.nested_boxes()]     # never inside a nested row
    eps = 1e-6
    tops = sorted({round(t, 6) for t in tops if eps < t < height - eps})
    ok = [t for t in tops if not any(a + eps < t < b - eps for a, b in spans)]
    return [0.0, *ok, height] if ok else None


def table_maps(cmp) -> tuple[dict[int, int], dict[tuple[int, int], tuple[int, int]]]:
    """Original-side -> revised-side table and row correspondence, from the paired rows: an
    original table (row) maps to the revised table (row) holding any paragraph the two still
    share. Unmapped ones exist only in the original (a deleted table or a deleted row).

    Only body rows take part: a header or footer table counts its own table indices from 0 within
    its part, so its Locs would claim body coordinates."""
    tmap: dict[int, int] = {}
    rmap: dict[tuple[int, int], tuple[int, int]] = {}
    for r in cmp.rows:
        if r.oi is None or r.ni is None or cmp.unit_for(r).stream != "body":
            continue
        la, lb = cmp.a_units[r.oi].loc, cmp.b_units[r.ni].loc
        if la is None or lb is None:
            continue
        tmap.setdefault(la.ti, lb.ti)
        rmap.setdefault((la.ti, la.ri), (lb.ti, lb.ri))
    return tmap, rmap


def _table_key(it: Item, tmap) -> tuple:
    if it.side == "b":
        return ("b", it.loc.ti)
    return ("b", tmap[it.loc.ti]) if it.loc.ti in tmap else ("a", it.loc.ti)


def _row_key(it: Item, rmap) -> tuple:
    if it.side == "b":
        return ("b", it.loc.ti, it.loc.ri)
    k = (it.loc.ti, it.loc.ri)
    return ("b", *rmap[k]) if k in rmap else ("a", it.loc.ti, it.loc.ri)


def ctx_maps(ctx: Ctx) -> tuple:
    """The correspondence maps the engine built once for this layout, or fresh ones for a caller
    that did not build them."""
    return ctx.maps if ctx.maps is not None else table_maps(ctx.cmp)


def table_runs(items: list[Item], maps: tuple) -> list[tuple[int, int]]:
    """[start, end) index ranges of consecutive items forming one table (its revised-side table,
    or an original-only one). `maps` comes from table_maps(comparison)."""
    tmap, _ = maps
    out: list[tuple[int, int]] = []
    i, n = 0, len(items)
    while i < n:
        if items[i].loc is None:
            i += 1
            continue
        key = _table_key(items[i], tmap)
        j = i
        while j < n and items[j].loc is not None and _table_key(items[j], tmap) == key:
            j += 1
        out.append((i, j))
        i = j
    return out


def _path(loc) -> tuple:
    """(ti, ri, ci, k1, r1, c1, ...): the item's cell, then (table index among the cell's tables, row,
    cell) per nesting level. At depth d its table is path[:3d+1], its row path[:3d+2], its cell path[3d+2]."""
    return (loc.ti, loc.ri, loc.ci) + tuple(v for (k, r, c, _cols) in loc.inner for v in (k, r, c))


def nested_maps(cmp) -> dict:
    """Original-side -> revised-side nested table and row prefixes (see _path), from the paired rows,
    as table_maps does for top-level tables."""
    out: dict = {}
    for r in cmp.rows:
        if r.oi is None or r.ni is None:
            continue
        la, lb = cmp.a_units[r.oi].loc, cmp.b_units[r.ni].loc
        if la is None or lb is None or not la.inner or not lb.inner or cmp.unit_for(r).stream != "body":
            continue
        pa, pb = _path(la), _path(lb)
        for d in range(1, min(len(la.inner), len(lb.inner)) + 1):
            out.setdefault(pa[:3 * d + 1], pb[:3 * d + 1])
            out.setdefault(pa[:3 * d + 2], pb[:3 * d + 2])
    return out


def _grid(table: Table, avail: float) -> tuple[float, list[float], int]:
    """(left edge in the container, column edges from that edge, column count) for `table` laid out
    in a container `avail` wide: grid widths scaled down to fit, equal columns with no grid, placed
    by tblInd (left) or w:jc (centred, right)."""
    cols = max(1, len(table.grid_pt) or max((len(r.cells) for r in table.rows), default=0))
    left = table.ind_pt if table.align == "left" else 0.0
    room = max(MIN_CELL_W, avail - left)
    grid = list(table.grid_pt) if len(table.grid_pt) == cols and sum(table.grid_pt) > 0 else [room / cols] * cols
    total = sum(grid)
    if total > room:
        grid = [g * room / total for g in grid]
    col_x = [0.0]
    for g in grid:
        col_x.append(col_x[-1] + g)
    if table.align == "center":
        left = max(0.0, (avail - col_x[-1]) / 2)
    elif table.align == "right":
        left = max(0.0, avail - col_x[-1])
    return left, col_x, cols


class _Tables:
    """Model lookup and item keys for one table group: top-level tables by side and index, nested
    ones by side and path prefix."""

    def __init__(self, ctx: Ctx):
        self.ctx = ctx
        self.docs = {"a": ctx.cmp.a_doc, "b": ctx.cmp.b_doc}
        self.tops: dict = {}
        self.tmap, self.rmap = ctx_maps(ctx)
        self._nmap = None

    @property
    def nmap(self) -> dict:
        if self._nmap is None:
            if self.ctx.nested is None:
                self.ctx.nested = nested_maps(self.ctx.cmp)
            self._nmap = self.ctx.nested
        return self._nmap

    def top(self, s: str, i: int) -> Table:
        # table_by_ti, with each side's top-level tables listed once per group, not once per row
        got = self.tops.get(s)
        if got is None:
            got = self.tops[s] = [b for b in self.docs[s].blocks if isinstance(b, Table)]
        return got[i]

    def table(self, s: str, prefix: tuple) -> Table:
        t = self.top(s, prefix[0])
        rest = prefix[1:]
        while rest:
            ri, ci, k = rest[:3]
            row = t.rows[min(ri, len(t.rows) - 1)]
            cell = row.cells[min(ci, len(row.cells) - 1)]
            t = [b for b in cell.blocks if isinstance(b, Table)][k]
            rest = rest[3:]
        return t

    def key(self, it: Item, depth: int, own: bool, n: int) -> tuple:
        """(side, prefix) of the item's table (n = 1) or row (n = 2) at nesting `depth` >= 1; `own`:
        the enclosing row is original-only, so its nested tables are the original's too."""
        pre = _path(it.loc)[:3 * depth + n]
        if it.side == "b":
            return ("b", pre)
        if not own and pre in self.nmap:
            return ("b", self.nmap[pre])
        return ("a", pre)


def _rows(its_rows: list[tuple[tuple, list[Item], object]], depth: int, own_of, avail_w: float,
          tabs: _Tables, ctx: Ctx, table: Table):
    """Lay out grouped rows of one table (`table` gives the geometry) in a container `avail_w`
    wide: [(left, col edges, cells, height, items, model row)]."""
    left, col_x, cols = _grid(table, avail_w)
    out = []
    for key, its, mrow in its_rows:
        by_ci: dict[int, list[Item]] = {}
        for it in its:
            by_ci.setdefault(min(_path(it.loc)[3 * depth + 2], len(mrow.cells) - 1), []).append(it)
        cells: list[CellLayout] = []
        gc = 0
        for ci, cell in enumerate(mrow.cells):
            span = max(1, cell.grid_span)
            c0, c1 = min(gc, cols), min(gc + span, cols)
            cx, cw = col_x[c0], max(0.0, col_x[c1] - col_x[c0])
            gc += span
            paras = _cell_flow(by_ci.get(ci, []), depth, own_of(key), max(MIN_CELL_W, cw - 2 * PAD_X), tabs, ctx)
            cells.append(CellLayout(cx, cw, paras, cell.v_merge == "continue"))
        h = max((c.height for c in cells), default=0.0) + 2 * PAD_Y
        if mrow.height_rule == "exact" and mrow.height_pt:
            h = mrow.height_pt
        elif mrow.height_pt:
            h = max(h, mrow.height_pt)
        out.append((left, col_x, cells, h, its, mrow))
    return out


def _cell_flow(items: list[Item], depth: int, own: bool, avail_w: float, tabs: _Tables, ctx: Ctx) -> list:
    """A cell's content top to bottom: its own paragraphs, and the rows of the tables nested in it."""
    out: list = []
    i, n = 0, len(items)
    while i < n:
        if len(items[i].loc.inner) <= depth:
            j = i
            while j < n and len(items[j].loc.inner) <= depth:
                j += 1
            run = items[i:j]
            out.extend(collapse_spacing([para_block(it, run[k - 1] if k else None,
                                                    run[k + 1] if k + 1 < len(run) else None, ctx, avail_w=avail_w)
                                         for k, it in enumerate(run)], ctx))
            i = j
            continue
        d = depth + 1
        tk = tabs.key(items[i], d, own, 1)
        j = i
        while j < n and len(items[j].loc.inner) > depth and tabs.key(items[j], d, own, 1) == tk:
            j += 1
        groups: list[tuple[tuple, list[Item], object]] = []
        for it in items[i:j]:
            rk = tabs.key(it, d, own, 2)
            if not groups or groups[-1][0] != rk:
                groups.append((rk, [], tabs.table(rk[0], rk[1][:-1]).rows[rk[1][-1]]))
            groups[-1][1].append(it)
        for left, _cx, cells, h, its, _m in _rows(groups, d, lambda k: own or k[0] == "a", avail_w, tabs, ctx,
                                                  tabs.table(*tk)):
            paras = [p for c in cells for p in c.paras]
            out.append(NestedRow(left, _cx[-1], cells, h, any(p.changed for p in paras),
                                 list(dict.fromkeys(c for p in paras for c in p.cids))))
        i = j
    return out


def table_blocks(group: list[Item], ctx: Ctx) -> list:
    tabs = _Tables(ctx)
    side, ti = _table_key(group[0], tabs.tmap)
    table = tabs.top(side, ti)

    row_groups: list[tuple[tuple, list[Item], object]] = []
    for it in group:
        if it.row is not None and not (visible(it.row, ctx.opts) or it.row.type == "equal"):
            continue
        k = _row_key(it, tabs.rmap)
        if not row_groups or row_groups[-1][0] != k:
            row_groups.append((k, [], tabs.top(k[0], k[1]).rows[k[2]]))
        row_groups[-1][1].append(it)

    out: list = []
    laid = _rows(row_groups, 0, lambda k: k[0] == "a", ctx.content_w, tabs, ctx, table)
    for gi, (tx, col_x, cells, h, its, _mrow) in enumerate(laid):
        paras_all = [p for c in cells for p in c.paras]
        changed = any(p.changed for p in paras_all)
        cids = list(dict.fromkeys(c for p in paras_all for c in p.cids))
        pbb = gi == 0 and bool(its[0].para.props.page_break_before) and not its[0].para.props.section_page_break
        cuts = row_cuts(cells, h) if h > ctx.avail_h - 12 else None
        if cuts is None and h > ctx.avail_h - 12:
            # Page-tall with nowhere to break: an unsplittable row cannot render; degrade to stacked paragraphs.
            avail_w = max(MIN_CELL_W, ctx.content_w - tx)
            for n, it in enumerate(its):
                pb = para_block(it, None, None, ctx, avail_w=avail_w)
                pb.x += tx
                pb.space_before, pb.space_after = 0.0, 2.0
                pb.page_break_before = pbb and n == 0
                out.append(pb)
            continue
        out.append(TableRowBlock(cells, tx, col_x[-1], h, its[0].section, changed, cids, page_break_before=pbb,
                                 cuts=cuts))
    return out
