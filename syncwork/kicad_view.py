"""KiCad schematics, boards and footprints drawn without KiCad, for the in-app viewer.

KiCad files are S-expressions. `parse()` reads one into nested lists (atoms and strings as str), and
`build()` turns a schematic (.kicad_sch), board (.kicad_pcb) or footprint (.kicad_mod) into a
QGraphicsScene in millimetres, with the items of each board layer kept apart so the viewer can hide
them. It is a preview: hierarchical sub-sheets that live in other files, 3D models, DRC and the like are
left out. `kicad_program()` finds the KiCad program that opens a file type, for "Open Externally".
"""
from __future__ import annotations

import math
import os
import re
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontDatabase, QFontMetricsF, QPainterPath, QPainterPathStroker, QPen, QPolygonF, QTransform
from PySide6.QtWidgets import QGraphicsPathItem, QGraphicsScene

TOKEN = re.compile(r'\(|\)|"((?:[^"\\]|\\.)*)"|[^\s()"]+', re.S)
ESCAPE = re.compile(r'\\(.)')

BOARD_BACKGROUND = '#001023'
COPPER = {'F.Cu': '#c83434', 'B.Cu': '#4d7fc4'}
INNER = ['#7fc87f', '#ce7d2c', '#4fcbcb', '#db628b', '#a7a5c6', '#28cccc', '#e3b72e', '#9e6800']
OTHER = {'F.SilkS': '#f2eda1', 'B.SilkS': '#e8b2a7', 'Edge.Cuts': '#d0d2cd', 'F.Fab': '#afafaf', 'B.Fab': '#585d84'}
HIDDEN_LAYERS = {'F.Fab', 'B.Fab'}         # drawn, but off until ticked
PAD_THT = '#c2a228'
VIA = '#c8c8c8'
VIAS = 'Vialar'                            # the viewer's name for the via layer (translated where shown)

SCH = dict(page='#f5f4ef', frame='#840000', line='#840000', fill='#ffffc2', wire='#009600', bus='#000084',
           junction='#009600', noconnect='#0000c8', label='#000000', global_label='#840000', hier_label='#9e6800',
           text='#000084', field='#006464', other_field='#840084', pin_name='#006464', pin_number='#a90000', sheet='#840084', sheet_label='#840000')
PAPERS = {'A5': (210, 148), 'A4': (297, 210), 'A3': (420, 297), 'A2': (594, 420), 'A1': (841, 594), 'A0': (1189, 841),
          'A': (279.4, 215.9), 'B': (431.8, 279.4), 'C': (558.8, 431.8), 'D': (863.6, 558.8), 'E': (1117.6, 863.6),
          'USLetter': (279.4, 215.9), 'USLegal': (355.6, 215.9), 'USLedger': (431.8, 279.4)}
SCH_LINE = 0.1524    # KiCad's default line width
# KiCad writes these characters as {name} in net names and texts
ESCAPES = {'slash': '/', 'backslash': '\\', 'lt': '<', 'gt': '>', 'colon': ':', 'dblquote': '"', 'quote': "'", 'tab': '    ',
           'return': '\n', 'brl': '{', 'brr': '}', 'space': ' ', 'comma': ',', 'dollar': '$', 'tilde': '~', 'caret': '^',
           'under': '_', 'bar': '|', 'amp': '&'}
KICAD_PROGRAMS = {'kicad_sch': 'eeschema.exe', 'kicad_pcb': 'pcbnew.exe', 'kicad_pro': 'kicad.exe'}


class KiCadError(ValueError):
    """The file could not be read as a KiCad file (the viewer shows a translated message)."""


# --- S-expressions -----------------------------------------------------------------------------------

def parse(data):
    """Nested lists of a KiCad S-expression; atoms and quoted strings are str (strings unescaped)."""
    text = data.decode('utf-8', 'replace') if isinstance(data, (bytes, bytearray)) else str(data)
    stack = [[]]
    for match in TOKEN.finditer(text.lstrip('﻿')):
        token = match.group()
        if token == '(':
            node = []
            stack[-1].append(node)
            stack.append(node)
        elif token == ')':
            if len(stack) < 2:
                raise KiCadError('unbalanced parentheses')
            stack.pop()
        elif token[0] == '"':
            stack[-1].append(ESCAPE.sub(lambda m: '\n' if m.group(1) == 'n' else m.group(1), match.group(1)))
        else:
            stack[-1].append(token)
    if len(stack) != 1 or len(stack[0]) != 1 or not isinstance(stack[0][0], list) or not stack[0][0]:
        raise KiCadError('not one S-expression')
    return stack[0][0]


def kids(node, key):
    return [c for c in node[1:] if type(c) is list and c and c[0] == key] if node else []


def kid(node, key):
    for child in (node or [])[1:]:
        if type(child) is list and child and child[0] == key:
            return child
    return None


def num(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def value(node, key, default=None):
    found = kid(node, key)
    return found[1] if found and len(found) > 1 else default


def point(node, key='at'):
    found = kid(node, key)
    return (num(found[1]), num(found[2])) if found and len(found) > 2 else None


def at(node):
    """(x, y, angle) of a node's (at x y [angle])."""
    found = kid(node, 'at')
    if not found or len(found) < 3:
        return 0.0, 0.0, 0.0
    return num(found[1]), num(found[2]), num(found[3]) if len(found) > 3 else 0.0


def hidden(node):
    """KiCad 8+ writes (hide yes); older files a bare hide atom, also inside (effects …)."""
    for part in (node, kid(node, 'effects')):
        if not part:
            continue
        if 'hide' in part[1:]:
            return True
        flag = kid(part, 'hide')
        if flag is not None and (len(flag) < 2 or flag[1] == 'yes'):
            return True
    return False


def points(node):
    return [(num(p[1]), num(p[2])) for p in kids(kid(node, 'pts'), 'xy')]


def stroke_width(node, default):
    stroke = kid(node, 'stroke')
    width = kid(stroke, 'width') if stroke else kid(node, 'width')
    width = num(width[1]) if width and len(width) > 1 else 0
    return width if width > 0 else default


def text_size(node, default=1.27):
    font = kid(kid(node, 'effects'), 'font')
    size = kid(font, 'size')
    return num(size[1], default) if size and len(size) > 1 else default


def justify(node):
    found = kid(kid(node, 'effects'), 'justify')
    return set(found[1:]) if found else set()


def filled(node):
    """'background', 'outline' or None for a (fill …) node (KiCad writes several forms)."""
    fill = kid(node, 'fill')
    if not fill:
        return None
    kind = value(fill, 'type') if kid(fill, 'type') else (fill[1] if len(fill) > 1 else None)
    return {'solid': 'outline', 'yes': 'outline', 'outline': 'outline', 'background': 'background'}.get(kind)


# --- drawing helpers ---------------------------------------------------------------------------------

_FONT = []


def font():
    if not _FONT:
        families = set(QFontDatabase.families())   # Arial on Windows; Segoe UI is what the app itself loads off screen
        family = next((name for name in ('Arial', 'Segoe UI', 'Liberation Sans', 'DejaVu Sans') if name in families), None)
        face = QFont(family) if family else QFont()
        face.setPixelSize(100)
        _FONT.append((face, QFontMetricsF(face)))
    return _FONT[0]


def plain(text):
    """KiCad text without its markup: ~{overbar}, ^{super}, _{sub} and {slash}-style escapes."""
    text = re.sub(r'[~^_]\{([^{}]*)\}', r'\1', str(text))
    return re.sub(r'\{(\w+)\}', lambda m: ESCAPES.get(m.group(1), m.group(0)), text)


def text_path(text, x, y, size, angle=0.0, just=(), mirror=False):
    """`text` as a path: cap height `size` mm, anchored at (x, y) as KiCad justifies it, turned `angle` degrees
    counter-clockwise, kept upright like KiCad does."""
    face, metrics = font()
    text = plain(text)
    just = set(just)
    angle %= 360
    if 90 < angle <= 270:                          # KiCad keeps text readable: turn it back and swap the anchor
        angle -= 180
        just = {{'left': 'right', 'right': 'left', 'top': 'bottom', 'bottom': 'top'}.get(j, j) for j in just}
    lines = str(text).split('\n')
    path = QPainterPath()
    for index, line in enumerate(lines):
        path.addText(0, metrics.ascent() + index * metrics.lineSpacing(), face, line)
    width = max((metrics.horizontalAdvance(line) for line in lines), default=0)
    top = metrics.ascent() - metrics.capHeight()
    bottom = metrics.ascent() + (len(lines) - 1) * metrics.lineSpacing()
    dx = 0 if 'left' in just else -width if 'right' in just else -width / 2
    dy = -top if 'top' in just else -bottom if 'bottom' in just else -(top + bottom) / 2
    scale = size / (metrics.capHeight() or 70)
    transform = QTransform()
    transform.translate(x, y)
    transform.rotate(-angle)
    transform.scale(-scale if mirror else scale, scale)
    transform.translate(dx, dy)
    return transform.map(path)


def arc_path(start, mid, end):
    """The circular arc from `start` through `mid` to `end`."""
    (x1, y1), (x2, y2), (x3, y3) = start, mid, end
    path = QPainterPath(QPointF(x1, y1))
    d = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(d) < 1e-12:
        path.lineTo(x3, y3)
        return path
    ux = ((x1 * x1 + y1 * y1) * (y2 - y3) + (x2 * x2 + y2 * y2) * (y3 - y1) + (x3 * x3 + y3 * y3) * (y1 - y2)) / d
    uy = ((x1 * x1 + y1 * y1) * (x3 - x2) + (x2 * x2 + y2 * y2) * (x1 - x3) + (x3 * x3 + y3 * y3) * (x2 - x1)) / d
    radius = math.hypot(x1 - ux, y1 - uy)
    angle = lambda x, y: math.degrees(math.atan2(-(y - uy), x - ux))   # Qt measures counter-clockwise on screen
    a1, a2, a3 = angle(x1, y1), angle(x2, y2), angle(x3, y3)
    sweep = (a3 - a1) % 360
    if (a2 - a1) % 360 > sweep:
        sweep -= 360
    path.arcTo(QRectF(ux - radius, uy - radius, 2 * radius, 2 * radius), a1, sweep)
    return path


def polygon_path(pts, close=True):
    path = QPainterPath()
    if pts:
        path.addPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
        if close:
            path.closeSubpath()
    return path


def pen(color, width):
    line = QPen(QColor(color))
    line.setWidthF(width)
    line.setCapStyle(Qt.PenCapStyle.RoundCap)
    line.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return line


class Canvas:
    """A scene plus the items of each layer (for the viewer's check boxes)."""

    def __init__(self, background):
        self.scene = QGraphicsScene()
        self.scene.setBackgroundBrush(QColor(background))
        self.layers = {}

    def path(self, path, layer, z, line=None, fill=None):
        item = QGraphicsPathItem(path)
        item.setPen(line if line is not None else QPen(Qt.PenStyle.NoPen))
        item.setBrush(QBrush(QColor(fill)) if isinstance(fill, str) else fill if fill is not None else QBrush(Qt.BrushStyle.NoBrush))
        item.setZValue(z)
        self.scene.addItem(item)
        if layer is not None:
            self.layers.setdefault(layer, []).append(item)
        return item

    def bounds(self, layers, lines=True):
        """The area of these layers' items; `lines=False` measures their centre lines (KiCad's board size)."""
        rect = QRectF()
        for layer in layers:
            for item in self.layers.get(layer, []):
                rect = rect.united(item.sceneBoundingRect() if lines else item.path().boundingRect())
        return rect


# --- boards and footprints ---------------------------------------------------------------------------

def layer_color(layer):
    if layer in COPPER:
        return COPPER[layer]
    inner = re.fullmatch(r'In(\d+)\.Cu', layer or '')
    if inner:
        return INNER[(int(inner.group(1)) - 1) % len(INNER)]
    return OTHER.get(layer)


def layer_z(layer):
    if layer == 'B.Cu':
        return 2
    if layer == 'F.Cu':
        return 12
    if layer and layer.startswith('In'):
        return 5
    return {'B.Fab': 20, 'B.SilkS': 21, 'F.SilkS': 22, 'F.Fab': 23, 'Edge.Cuts': 24}.get(layer, 19)


def draw_shape(canvas, node, kind, place):
    """gr_* / fp_* graphics (line, rect, circle, arc, poly, curve) on a drawable layer; `place` maps local points."""
    layer = value(node, 'layer')
    color = layer_color(layer)
    if not color:
        return
    width = stroke_width(node, 0.1)
    path = None
    if kind == 'line' and point(node, 'start') and point(node, 'end'):
        path = QPainterPath(QPointF(*place(point(node, 'start'))))
        path.lineTo(QPointF(*place(point(node, 'end'))))
    elif kind == 'rect' and point(node, 'start') and point(node, 'end'):
        (sx, sy), (ex, ey) = point(node, 'start'), point(node, 'end')
        path = polygon_path([place(p) for p in [(sx, sy), (ex, sy), (ex, ey), (sx, ey)]])
    elif kind == 'circle' and point(node, 'center') and point(node, 'end'):
        center, end = point(node, 'center'), point(node, 'end')
        path = QPainterPath()
        path.addEllipse(QPointF(*place(center)), math.dist(center, end), math.dist(center, end))
    elif kind == 'arc' and point(node, 'start') and point(node, 'mid') and point(node, 'end'):
        path = arc_path(place(point(node, 'start')), place(point(node, 'mid')), place(point(node, 'end')))
    elif kind == 'poly':
        path = polygon_path([place(p) for p in points(node)])
    elif kind == 'curve' and len(points(node)) == 4:
        a, b, c, d = [place(p) for p in points(node)]
        path = QPainterPath(QPointF(*a))
        path.cubicTo(QPointF(*b), QPointF(*c), QPointF(*d))
    if path is not None:
        canvas.path(path, layer, layer_z(layer), pen(color, width), color if filled(node) and kind in ('rect', 'circle', 'poly') else None)


def draw_text(canvas, node, text, place, layer):
    color = layer_color(layer)
    if not color or not text or hidden(node):
        return
    x, y, angle = at(node)
    sx, sy = place((x, y))
    path = text_path(text, sx, sy, text_size(node, 1.0), angle, justify(node) - {'mirror'}, 'mirror' in justify(node))
    canvas.path(path, layer, layer_z(layer) + 0.5, None, color)


def pad_shape(pad):
    """A pad's outline centred on (0, 0), before turning."""
    shape = pad[3] if len(pad) > 3 and isinstance(pad[3], str) else 'rect'
    size = kid(pad, 'size')
    w, h = (num(size[1]), num(size[2])) if size and len(size) > 2 else (1.0, 1.0)
    rect = QRectF(-w / 2, -h / 2, w, h)
    path = QPainterPath()
    if shape == 'circle':
        path.addEllipse(QPointF(0, 0), w / 2, w / 2)
    elif shape == 'oval':
        path.addRoundedRect(rect, min(w, h) / 2, min(w, h) / 2)
    elif shape == 'roundrect':
        radius = num(value(pad, 'roundrect_rratio'), 0.25) * min(w, h)
        path.addRoundedRect(rect, radius, radius)
    elif shape == 'custom':
        anchor = value(kid(pad, 'options'), 'anchor', 'rect')
        if anchor == 'circle':
            path.addEllipse(QPointF(0, 0), w / 2, w / 2)
        else:
            path.addRect(rect)
        for primitive in (kid(pad, 'primitives') or [])[1:]:
            if type(primitive) is not list:
                continue
            width = stroke_width(primitive, 0)
            if primitive[0] == 'gr_poly':
                outline = polygon_path(points(primitive))
            elif primitive[0] == 'gr_circle' and point(primitive, 'center') and point(primitive, 'end'):
                outline = QPainterPath()
                outline.addEllipse(QPointF(*point(primitive, 'center')), math.dist(point(primitive, 'center'), point(primitive, 'end')),
                                   math.dist(point(primitive, 'center'), point(primitive, 'end')))
            elif primitive[0] == 'gr_rect' and point(primitive, 'start') and point(primitive, 'end'):
                outline = QPainterPath(); outline.addRect(QRectF(QPointF(*point(primitive, 'start')), QPointF(*point(primitive, 'end'))).normalized())
            elif primitive[0] == 'gr_line' and point(primitive, 'start') and point(primitive, 'end'):
                outline = QPainterPath(QPointF(*point(primitive, 'start'))); outline.lineTo(QPointF(*point(primitive, 'end')))
                width = width or 0.1
            else:
                continue
            if width:
                stroker = QPainterPathStroker(); stroker.setWidth(width); stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
                outline = outline.united(stroker.createStroke(outline))
            path = path.united(outline)
    else:                                   # rect, trapezoid, chamfered rect: a rectangle is close enough
        path.addRect(rect)
    return path


def draw_pad(canvas, pad, place, counts):
    kind = pad[2] if len(pad) > 2 else 'smd'
    x, y, angle = at(pad)
    cx, cy = place((x, y))
    turn = QTransform()
    turn.translate(cx, cy)
    turn.rotate(-angle)                     # a pad's angle in the board file already includes the footprint's
    layers = set((kid(pad, 'layers') or [])[1:])
    counts['pads'] += 1
    if kind != 'np_thru_hole':
        outline = turn.map(pad_shape(pad))
        sides = ['F.Cu', 'B.Cu'] if layers & {'*.Cu', 'F&B.Cu'} else [l for l in layers if l.endswith('.Cu')]
        for side in sides:
            color = PAD_THT if kind == 'thru_hole' else layer_color(side) or PAD_THT
            canvas.path(outline, side, layer_z(side) + 1, None, QColor(color).lighter(115))
    drill = kid(pad, 'drill')
    if drill and len(drill) > 1:
        hole = QPainterPath()
        if drill[1] == 'oval':
            w, h = num(drill[2]), num(drill[3] if len(drill) > 3 else drill[2])
            hole.addRoundedRect(QRectF(-w / 2, -h / 2, w, h), min(w, h) / 2, min(w, h) / 2)
        else:
            hole.addEllipse(QPointF(0, 0), num(drill[1]) / 2, num(drill[1]) / 2)
        if not hole.isEmpty():
            canvas.path(turn.map(hole), None, 30, None, BOARD_BACKGROUND)


def draw_footprint(canvas, footprint, counts, origin=True):
    """A footprint (with its pads, graphics and texts); its own (at …) places it unless `origin` is False."""
    x0, y0, angle = at(footprint) if origin else (0.0, 0.0, 0.0)
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    place = lambda p: (x0 + p[0] * cos + p[1] * sin, y0 - p[0] * sin + p[1] * cos)
    fields = {p[1]: p[2] for p in kids(footprint, 'property') if len(p) > 2}
    for text in kids(footprint, 'fp_text'):
        if len(text) > 2 and text[1] in ('reference', 'value'):
            fields.setdefault(text[1].capitalize(), text[2])
    resolve = lambda text: re.sub(r'\$\{(\w+)\}', lambda m: fields.get(m.group(1).capitalize(), m.group(0)), text)
    counts['footprints'] += 1
    for child in footprint[1:]:
        if type(child) is not list or not child:
            continue
        head = child[0]
        if head.startswith('fp_') and head != 'fp_text':
            draw_shape(canvas, child, head[3:], place)
        elif head == 'pad':
            draw_pad(canvas, child, place, counts)
        elif head == 'property' and len(child) > 2 and child[1] in ('Reference', 'Value'):
            draw_text(canvas, child, child[2], place, value(child, 'layer'))
        elif head == 'fp_text' and len(child) > 2:
            draw_text(canvas, child, resolve(child[2]), place, value(child, 'layer'))


def board_scene(root):
    canvas = Canvas(BOARD_BACKGROUND)
    counts = dict(footprints=0, pads=0, tracks=0, vias=0)
    same = lambda p: p
    for node in root[1:]:
        if type(node) is not list or not node:
            continue
        head = node[0]
        if head in ('footprint', 'module'):
            draw_footprint(canvas, node, counts)
        elif head == 'segment' and point(node, 'start') and point(node, 'end'):
            layer = value(node, 'layer')
            if layer_color(layer):
                path = QPainterPath(QPointF(*point(node, 'start'))); path.lineTo(QPointF(*point(node, 'end')))
                canvas.path(path, layer, layer_z(layer), pen(layer_color(layer), stroke_width(node, 0.25)))
                counts['tracks'] += 1
        elif head == 'arc' and point(node, 'start') and point(node, 'mid') and point(node, 'end'):
            layer = value(node, 'layer')
            if layer_color(layer):
                canvas.path(arc_path(point(node, 'start'), point(node, 'mid'), point(node, 'end')), layer, layer_z(layer),
                            pen(layer_color(layer), stroke_width(node, 0.25)))
                counts['tracks'] += 1
        elif head == 'via' and point(node):
            x, y = point(node)
            size, drill = num(value(node, 'size'), 0.8), num(value(node, 'drill'), 0.4)
            ring = QPainterPath(); ring.addEllipse(QPointF(x, y), size / 2, size / 2)
            canvas.path(ring, VIAS, 28, None, VIA)
            hole = QPainterPath(); hole.addEllipse(QPointF(x, y), drill / 2, drill / 2)
            canvas.path(hole, VIAS, 29, None, BOARD_BACKGROUND)
            counts['vias'] += 1
        elif head == 'zone':
            for area in kids(node, 'filled_polygon'):
                layer = value(area, 'layer')
                if layer_color(layer):
                    color = QColor(layer_color(layer)); color.setAlpha(110)
                    canvas.path(polygon_path(points(area)), layer, layer_z(layer) - 1, None, QBrush(color))
        elif head.startswith('gr_') and head not in ('gr_text', 'gr_text_box'):
            draw_shape(canvas, node, head[3:], same)
        elif head == 'gr_text' and len(node) > 1:
            draw_text(canvas, node, node[1], same, value(node, 'layer'))
    for layer in HIDDEN_LAYERS:
        for item in canvas.layers.get(layer, []):
            item.setVisible(False)
    copper = [entry for entry in (kid(root, 'layers') or [])[1:] if type(entry) is list and len(entry) > 1 and str(entry[1]).endswith('.Cu')]
    outline, size = canvas.bounds(['Edge.Cuts']), canvas.bounds(['Edge.Cuts'], lines=False)
    view = outline if not outline.isEmpty() else canvas.scene.itemsBoundingRect()
    info = dict(kind='board', width=round(size.width(), 2), height=round(size.height(), 2), copper=len(copper) or 2, **counts)
    return canvas, info, view


def footprint_scene(root):
    canvas = Canvas(BOARD_BACKGROUND)
    counts = dict(footprints=0, pads=0, tracks=0, vias=0)
    draw_footprint(canvas, root, counts, origin=False)
    for layer in HIDDEN_LAYERS:
        for item in canvas.layers.get(layer, []):
            item.setVisible(False)
    return canvas, dict(kind='footprint', name=root[1] if len(root) > 1 and isinstance(root[1], str) else '', pads=counts['pads']), \
        canvas.scene.itemsBoundingRect()


# --- schematics --------------------------------------------------------------------------------------

def sch_text(canvas, text, x, y, size, angle, just, color, z=8):
    if text:
        canvas.path(text_path(text, x, y, size, angle, just), None, z, None, color)


def draw_graphic(canvas, node, place, color, width, z=3, symbol=False):
    """Schematic or symbol graphics: rectangle, polyline, circle, arc, bezier."""
    head = node[0]
    width = stroke_width(node, width)
    path = None
    if head == 'rectangle' and point(node, 'start') and point(node, 'end'):
        (sx, sy), (ex, ey) = point(node, 'start'), point(node, 'end')
        path = polygon_path([place(p) for p in [(sx, sy), (ex, sy), (ex, ey), (sx, ey)]])
    elif head == 'polyline':
        pts = [place(p) for p in points(node)]
        path = polygon_path(pts, close=False)
    elif head == 'circle' and point(node, 'center'):
        center, radius = place(point(node, 'center')), num(value(node, 'radius'), 1)
        path = QPainterPath(); path.addEllipse(QPointF(*center), radius, radius)
    elif head == 'arc' and point(node, 'start') and point(node, 'mid') and point(node, 'end'):
        path = arc_path(place(point(node, 'start')), place(point(node, 'mid')), place(point(node, 'end')))
    elif head == 'bezier' and len(points(node)) == 4:
        a, b, c, d = [place(p) for p in points(node)]
        path = QPainterPath(QPointF(*a)); path.cubicTo(QPointF(*b), QPointF(*c), QPointF(*d))
    if path is None:
        return
    fill = filled(node)
    brush = SCH['fill'] if fill == 'background' else color if fill == 'outline' else None
    canvas.path(path, None, z - (1 if brush == SCH['fill'] else 0), pen(color, width), brush)


def draw_pin(canvas, pin, place, names, numbers):
    if hidden(pin) or not point(pin):
        return
    x, y, angle = at(pin)
    length = num(value(pin, 'length'), 2.54)
    rad = math.radians(angle)
    start, end = place((x, y)), place((x + length * math.cos(rad), y + length * math.sin(rad)))
    dx, dy = end[0] - start[0], end[1] - start[1]
    span = math.hypot(dx, dy) or 1.0
    ux, uy = dx / span, dy / span                 # along the pin, towards the body
    style = pin[2] if len(pin) > 2 and isinstance(pin[2], str) else 'line'
    line = pen(SCH['line'], SCH_LINE)
    stop = end
    if 'inverted' in style and span > 1.3:        # a bubble where the pin meets the body
        radius = 0.635
        stop = (end[0] - 2 * ux * radius, end[1] - 2 * uy * radius)
        bubble = QPainterPath(); bubble.addEllipse(QPointF(end[0] - ux * radius, end[1] - uy * radius), radius, radius)
        canvas.path(bubble, None, 4, line)
    if 'clock' in style:                          # a small triangle inside the body
        c = 0.635
        mark = QPainterPath(QPointF(end[0] - uy * c, end[1] + ux * c))
        mark.lineTo(end[0] + ux * c, end[1] + uy * c); mark.lineTo(end[0] + uy * c, end[1] - ux * c)
        canvas.path(mark, None, 4, line)
    path = QPainterPath(QPointF(*start)); path.lineTo(QPointF(*stop))
    canvas.path(path, None, 4, line)
    horizontal = abs(dx) >= abs(dy)
    shown = 0 if horizontal else 90
    mx, my = (start[0] + end[0]) / 2, (start[1] + end[1]) / 2
    above, below = ((mx, my - 0.3), (mx, my + 0.3)) if horizontal else ((mx - 0.3, my), (mx + 0.3, my))
    name, number = kid(pin, 'name'), kid(pin, 'number')
    name = name[1] if names['show'] and name and len(name) > 1 and name[1] not in ('', '~') else ''
    number_node = kid(pin, 'number')
    number = number_node[1] if numbers and number_node and len(number_node) > 1 else ''
    outside = names['offset'] <= 0
    if name:
        size = text_size(kid(pin, 'name'), 1.27)
        if outside:                               # KiCad puts the name above the pin and the number below
            sch_text(canvas, name, *above, size, shown, {'bottom'}, SCH['pin_name'])
        else:                                     # inside the body, past the pin's end
            gap = names['offset']
            just = {'left' if dx > 0 else 'right'} if horizontal else {'left' if dy < 0 else 'right'}
            sch_text(canvas, name, end[0] + ux * gap, end[1] + uy * gap, size, shown, just, SCH['pin_name'])
    if number:
        size = text_size(number_node, 1.27)
        spot, just = (below, {'top'}) if name and outside else (above, {'bottom'})
        sch_text(canvas, number, *spot, size, shown, just, SCH['pin_number'])


def field_layout(angle, just, turn):
    """How a symbol field is shown. Its angle and justification are kept in the symbol's own frame
    (a field of a symbol turned 90° turns with it), but its text stays horizontal or vertical."""
    a = math.radians(angle)
    run, up = turn(math.cos(a), -math.sin(a)), turn(-math.sin(a), -math.cos(a))
    shown = 0 if abs(run[0]) >= abs(run[1]) else 90
    screen_run, screen_up = ((1, 0), (0, -1)) if shown == 0 else ((0, -1), (-1, 0))
    along = run[0] * screen_run[0] + run[1] * screen_run[1] > 0
    rising = up[0] * screen_up[0] + up[1] * screen_up[1] > 0
    placed = set()
    if 'left' in just or 'right' in just:
        placed.add('left' if ('left' in just) == along else 'right')
    if 'top' in just or 'bottom' in just:
        placed.add('top' if ('top' in just) == rising else 'bottom')
    return shown, placed


def draw_symbol(canvas, instance, libraries, counts):
    name = value(instance, 'lib_name') or value(instance, 'lib_id')
    library = libraries.get(name)
    x0, y0, angle = at(instance)
    mirror = value(instance, 'mirror')
    unit = int(num(value(instance, 'unit'), 1))
    style = int(num(value(instance, 'body_style') or value(instance, 'convert'), 1))
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))

    def place(p):                                 # library points are y-up; the sheet is y-down
        x, y = p[0] * cos - p[1] * sin, p[0] * sin + p[1] * cos
        if mirror == 'x':
            y = -y
        elif mirror == 'y':
            x = -x
        return x0 + x, y0 - y

    def turn(vx, vy):                             # a direction in the symbol's own frame (y-down), on the sheet
        x, y = vx * cos + vy * sin, vx * sin - vy * cos
        if mirror == 'x':
            y = -y
        elif mirror == 'y':
            x = -x
        return x, -y

    units = 1
    if library:
        if not kid(library, 'power'):
            counts['symbols'] += 1
        pin_names, pin_numbers = kid(library, 'pin_names'), kid(library, 'pin_numbers')
        names = dict(show=not hidden(pin_names) if pin_names else True, offset=num(value(pin_names, 'offset'), 0.508) if pin_names else 0.508)
        numbers = not hidden(pin_numbers) if pin_numbers else True
        for part in kids(library, 'symbol'):
            match = re.search(r'_(\d+)_(\d+)$', part[1] if len(part) > 1 else '')
            units = max(units, int(match.group(1))) if match else units
            if match and (int(match.group(1)) not in (0, unit) or int(match.group(2)) not in (0, style)):
                continue
            for item in part[1:]:
                if type(item) is not list or not item:
                    continue
                if item[0] == 'pin':
                    draw_pin(canvas, item, place, names, numbers)
                elif item[0] == 'text' and len(item) > 1 and not hidden(item):
                    tx, ty, ta = at(item)
                    sch_text(canvas, item[1], *place((tx, ty)), text_size(item), ta, justify(item), SCH['line'])
                else:
                    draw_graphic(canvas, item, place, SCH['line'], 0.254)
    for field in kids(instance, 'property'):
        if len(field) < 3 or not field[2] or hidden(field) or field[1].startswith('ki_'):
            continue
        text = field[2]
        if field[1] == 'Reference' and units > 1 and not text.endswith('?'):   # U2A, U2B … for parts of one package
            text += chr(ord('A') + unit - 1) if 1 <= unit <= 26 else str(unit)
        fx, fy, fa = at(field)
        shown, just = field_layout(fa, justify(field), turn)
        sch_text(canvas, text, fx, fy, text_size(field), shown, just,
                 SCH['field'] if field[1] in ('Reference', 'Value') else SCH['other_field'], z=9)


def schematic_scene(root):
    canvas = Canvas('#d8d8d8')
    paper = kid(root, 'paper')
    size = PAPERS.get(paper[1] if paper and len(paper) > 1 else 'A4', PAPERS['A4'])
    if paper and len(paper) > 3 and paper[1] == 'User':
        size = (num(paper[2], 297), num(paper[3], 210))
    if paper and 'portrait' in paper[1:]:
        size = (size[1], size[0])
    page = QRectF(0, 0, *size)
    sheet = QPainterPath(); sheet.addRect(page)
    canvas.path(sheet, None, -10, pen('#a0a0a0', 0.3), SCH['page'])
    frame = QPainterPath(); frame.addRect(page.adjusted(10, 10, -10, -10))
    canvas.path(frame, None, -9, pen(SCH['frame'], 0.2))
    libraries = {item[1]: item for item in kids(kid(root, 'lib_symbols'), 'symbol') if len(item) > 1}
    counts = dict(symbols=0, sheets=0)
    for node in root[1:]:
        if type(node) is not list or not node:
            continue
        head = node[0]
        if head == 'symbol':
            draw_symbol(canvas, node, libraries, counts)
        elif head in ('wire', 'bus'):
            pts = points(node)
            if len(pts) > 1:
                bus = head == 'bus'
                canvas.path(polygon_path(pts, close=False), None, 5, pen(SCH['bus' if bus else 'wire'], stroke_width(node, 0.3048 if bus else SCH_LINE)))
        elif head == 'junction' and point(node):
            radius = num(value(node, 'diameter'), 0) or 0.9144
            dot = QPainterPath(); dot.addEllipse(QPointF(*point(node)), radius / 2, radius / 2)
            canvas.path(dot, None, 6, None, SCH['junction'])
        elif head == 'no_connect' and point(node):
            x, y = point(node)
            cross = QPainterPath(QPointF(x - 0.635, y - 0.635)); cross.lineTo(x + 0.635, y + 0.635)
            cross.moveTo(x - 0.635, y + 0.635); cross.lineTo(x + 0.635, y - 0.635)
            canvas.path(cross, None, 6, pen(SCH['noconnect'], SCH_LINE))
        elif head == 'bus_entry' and point(node):
            x, y = point(node)
            size_ = kid(node, 'size')
            dx, dy = (num(size_[1]), num(size_[2])) if size_ and len(size_) > 2 else (2.54, 2.54)
            line = QPainterPath(QPointF(x, y)); line.lineTo(x + dx, y + dy)
            canvas.path(line, None, 5, pen(SCH['wire'], SCH_LINE))
        elif head in ('label', 'global_label', 'hierarchical_label', 'text') and len(node) > 1:
            x, y, angle = at(node)
            color = {'label': SCH['label'], 'global_label': SCH['global_label'], 'hierarchical_label': SCH['hier_label']}.get(head, SCH['text'])
            # labels keep the justification as shown: at 180° a label reads left to right and ends at its point
            shown = angle % 180
            just = justify(node) or ({'left', 'bottom'} if head in ('label', 'text') else {'left'})
            size = text_size(node)
            run = ((1, 0) if shown == 0 else (0, -1)) if 'right' not in just else ((-1, 0) if shown == 0 else (0, 1))
            gap = size * 0.8 if head in ('global_label', 'hierarchical_label') else 0
            path = text_path(node[1], x + run[0] * gap, y + run[1] * gap, size, shown, just)
            canvas.path(path, None, 8, None, color)
            if head == 'global_label':                # a frame from the connection point around the text
                box = path.boundingRect().adjusted(-0.4, -0.4, 0.4, 0.4).united(QRectF(x, y, 0, 0))
                outline = QPainterPath(); outline.addRect(box)
                canvas.path(outline, None, 7, pen(color, SCH_LINE))
            elif head == 'hierarchical_label':        # a small flag between the point and the text
                half, depth = size * 0.4, gap * 0.8
                flag = polygon_path([(x - run[1] * half, y + run[0] * half), (x + run[0] * depth - run[1] * half, y + run[1] * depth + run[0] * half),
                                     (x + run[0] * depth + run[1] * half, y + run[1] * depth - run[0] * half), (x + run[1] * half, y - run[0] * half)])
                canvas.path(flag, None, 7, pen(color, SCH_LINE))
        elif head == 'text_box' and len(node) > 1:
            x, y, angle = at(node)
            box = kid(node, 'size')
            w, h = (num(box[1]), num(box[2])) if box and len(box) > 2 else (10, 5)
            outline = QPainterPath(); outline.addRect(QRectF(x, y, w, h))
            canvas.path(outline, None, 7, pen(SCH['text'], stroke_width(node, SCH_LINE)))
            canvas.path(text_path(node[1], x + 0.5, y + 0.5, text_size(node), 0, {'left', 'top'}), None, 8, None, SCH['text'])
        elif head == 'sheet' and point(node):
            x, y = point(node)
            box = kid(node, 'size')
            w, h = (num(box[1]), num(box[2])) if box and len(box) > 2 else (20, 20)
            outline = QPainterPath(); outline.addRect(QRectF(x, y, w, h))
            canvas.path(outline, None, 3, pen(SCH['line'], 0.3))
            counts['sheets'] += 1
            for field in kids(node, 'property'):
                if len(field) > 2 and not hidden(field):
                    fx, fy, fa = at(field)
                    sch_text(canvas, field[2], fx, fy, text_size(field), fa, justify(field) or {'left', 'bottom'}, SCH['sheet'])
            for pin in kids(node, 'pin'):             # the side of the sheet decides where its pin's name goes: inside
                if len(pin) > 1:
                    px, py, pa = at(pin)
                    side = round(pa) % 360
                    shown, just, step = {0: (0, {'right'}, (-0.6, 0)), 180: (0, {'left'}, (0.6, 0)),
                                         90: (90, {'right'}, (0, 0.6)), 270: (90, {'left'}, (0, -0.6))}.get(side, (0, {'left'}, (0.6, 0)))
                    sch_text(canvas, pin[1], px + step[0], py + step[1], text_size(pin), shown, just, SCH['sheet_label'])
        elif head in ('polyline', 'rectangle', 'circle', 'arc', 'bezier'):
            draw_graphic(canvas, node, lambda p: p, SCH['text'], SCH_LINE)
    title = value(kid(root, 'title_block'), 'title', '')
    drawn = QRectF()                              # the viewer opens on the circuit itself, not the whole page
    for item in canvas.scene.items():
        if item.zValue() > -9:
            drawn = drawn.united(item.sceneBoundingRect())
    view = drawn.adjusted(-5, -5, 5, 5).intersected(page) if not drawn.isEmpty() else page
    return canvas, dict(kind='schematic', title=title, **counts), view if not view.isEmpty() else page


# --- entry points ------------------------------------------------------------------------------------

def build(name, data):
    """(scene, info, {layer: [items]}, view rectangle) of a KiCad schematic, board or footprint file."""
    root = parse(data)
    head = root[0]
    if head == 'kicad_pcb':
        canvas, info, view = board_scene(root)
    elif head == 'kicad_sch':
        canvas, info, view = schematic_scene(root)
    elif head in ('footprint', 'module'):
        canvas, info, view = footprint_scene(root)
    else:
        raise KiCadError(f'not a schematic, board or footprint: {head}')
    if view.isEmpty():
        view = canvas.scene.itemsBoundingRect()
    return canvas.scene, info, canvas.layers, view


def version_key(name):
    return tuple(int(part) for part in re.findall(r'\d+', name)) or (0,)


def kicad_program(ext, roots=None):
    """The KiCad program that opens this file type (newest installed version), or None (then the file's own
    Windows association is used)."""
    program = KICAD_PROGRAMS.get(ext)
    if not program:
        return None
    if roots is None:
        roots = [Path(os.environ[name]) / sub for name, sub in (('LOCALAPPDATA', 'Programs/KiCad'), ('ProgramFiles', 'KiCad'),
                                                              ('ProgramFiles(x86)', 'KiCad')) if os.environ.get(name)]
    found = []
    for root in roots:
        try:
            versions = [p for p in Path(root).iterdir() if p.is_dir()]
        except OSError:
            continue
        for version in versions:
            candidate = version / 'bin' / program
            if candidate.is_file():
                found.append((version_key(version.name), str(candidate)))
    return max(found)[1] if found else None
