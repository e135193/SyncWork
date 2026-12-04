"""SyncWork logo (design C2): a steel gear whose inside is a round green PCB with an IC, and “SyncWork” under the
mark with S and W three times the size of the other letters.

Change the colours in COLORS below, then run from the project folder:
    .\\.venv\\Scripts\\python.exe logo\\make_logo.py
It rewrites syncwork/assets/ (syncwork-icon.svg, syncwork-icon-small.svg, syncwork-logo.svg,
syncwork-logo-dark.svg, syncwork.ico, logo.ico, syncwork-icon-256.png) and the preview logo/onizleme.png.
syncwork.ico is the mark alone; logo.ico is the whole logo with the name from 128 px up and the mark below that,
where the name could not be read.
Letters are turned into paths, so the SVG files need no font."""
import math, os, struct
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF, QGuiApplication, QImage, QPainter, QPainterPath
from PySide6.QtSvg import QSvgRenderer

# ---- Renkler / colours (#rrggbb) -----------------------------------------------------------------------------
COLORS = {
    'background': '#2b4a78',      # ikon ve logo zemini (açık lacivert) / icon and logo background
    'metal': ['#fbfcfd', '#c3cad2', '#eef1f4', '#97a2ae', '#626d7a'],   # dişli: açıktan koyuya parlaklık geçişi / gear
    'metal_edge': '#56616d',      # dişlinin dış çizgisi / gear outline
    'metal_groove': '#8a95a1',    # dişlideki ince halka / thin ring on the gear
    'pcb': ['#239a4e', '#0c5629'],    # kart: açık köşe → koyu köşe / board, light corner to dark corner
    'pcb_edge': '#083d1c',        # kart kenarı / board edge
    'trace': '#4cc673',           # devre yolları / traces
    'gold': ['#fbe08a', '#c38f1c'],   # padler: açık → koyu / pads, light to dark
    'hole': '#0e1a26',            # pad delikleri / pad holes
    'chip': '#1b1f26',            # entegre gövdesi / IC body
    'chip_dot': '#4a525d',        # entegrenin 1. bacak noktası / pin-1 dot
    'pin': '#cfd6dd',             # entegre bacakları / IC pins
    'sync': '#ffffff',            # “Sync” yazısı / the word “Sync”
    'work': 'metal',              # “Work” yazısı: 'metal' = aşağıdaki metalik geçiş, ya da bir renk kodu / or a colour
    'work_metal': ['#ffd9b8', '#e39a62', '#b4602f', '#eaa877', '#c0703f'],   # bakır yazı: yukarıdan aşağıya / copper, top to bottom
    'work_edge': '#7a3b18',       # bakır yazının ince kenar çizgisi / outline of the copper letters
    'dark_background': '#13253d', # koyu logonun zemini (kenar çubuğu) / dark logo background (sidebar)
}
SMALL, BIG = 32, 96   # letter sizes in px: S and W are three times the size of the other letters
# ---------------------------------------------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / 'syncwork' / 'assets'
C = COLORS
app = QGuiApplication.instance() or QGuiApplication([])
FONTS = {name: QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(rf'C:\Windows\Fonts\{name}'))[0]
         for name in ('segoeuib.ttf', 'seguisb.ttf', 'segoeui.ttf')}


def stops(colors):
    return ''.join(f'<stop offset="{i / (len(colors) - 1):.2f}" stop-color="{c}"/>' for i, c in enumerate(colors))


DEFS = ('<defs>'
        f'<linearGradient id="metal" x1="0" y1="0" x2="1" y2="1">{stops(C["metal"])}</linearGradient>'
        f'<linearGradient id="pcb" x1="0" y1="0" x2="1" y2="1">{stops(C["pcb"])}</linearGradient>'
        f'<linearGradient id="gold" x1="0" y1="0" x2="1" y2="1">{stops(C["gold"])}</linearGradient>'
        f'<linearGradient id="metal_text" x1="0" y1="0" x2="0" y2="1">{stops(C["work_metal"])}</linearGradient>'
        '</defs>')


def line(points):
    return ' '.join(f'{x:.2f},{y:.2f}' for x, y in points)


def polar(cx, cy, r, deg):
    a = math.radians(deg - 90)
    return cx + r * math.cos(a), cy + r * math.sin(a)


def gear(cx, cy, outer, root, teeth, fill, stroke, width=1.2):
    """A gear with a tooth centred on every multiple of 360/teeth degrees, the first at the top."""
    step, points = 360 / teeth, []
    for k in range(teeth):
        a = (k - 0.34) * step
        for share, r in ((0, root), (0.18, outer), (0.5, outer), (0.68, root)):
            points.append(polar(cx, cy, r, a + share * step))
    return (f'<polygon points="{line(points)}" fill="{fill}" stroke="{stroke}" stroke-width="{width}" '
            'stroke-linejoin="round"/>')


def circle(cx, cy, r, fill, stroke=None, width=1.0):
    edge = f' stroke="{stroke}" stroke-width="{width}"' if stroke else ''
    return f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r:.2f}" fill="{fill}"{edge}/>'


def rect(x, y, w, h, fill, rx=0.6, stroke=None, width=1.0):
    edge = f' stroke="{stroke}" stroke-width="{width}"' if stroke else ''
    return f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" rx="{rx:.2f}" fill="{fill}"{edge}/>'


def trace(points, width=2.2):
    return (f'<polyline points="{line(points)}" fill="none" stroke="{C["trace"]}" stroke-width="{width}" '
            'stroke-linecap="round" stroke-linejoin="round"/>')


def pad(x, y, r=2.8):
    return circle(x, y, r, 'url(#gold)') + circle(x, y, r * 0.42, C['hole'])


def chip(cx, cy, size, pins=3, length=4.0, thick=2.6):
    """A square IC with `pins` legs on each side and a pin-1 dot."""
    h, gap, legs = size / 2, size / (pins + 0.5), []
    for i in range(pins):
        o = (i - (pins - 1) / 2) * gap
        legs += [rect(cx + o - thick / 2, cy - h - length, thick, length + 1, C['pin']),
                 rect(cx + o - thick / 2, cy + h - 1, thick, length + 1, C['pin']),
                 rect(cx - h - length, cy + o - thick / 2, length + 1, thick, C['pin']),
                 rect(cx + h - 1, cy + o - thick / 2, length + 1, thick, C['pin'])]
    return (''.join(legs) + rect(cx - h, cy - h, size, size, C['chip'], size * 0.12, '#000', 0.6) +
            circle(cx - h + size * 0.2, cy - h + size * 0.2, size * 0.07, C['chip_dot']))


def mark(small=False):
    """The steel gear with the round PCB inside; `small` (≤32 px) leaves out the traces and enlarges the IC."""
    body = (gear(60, 60, 50, 43.5, 12, 'url(#metal)', C['metal_edge']) +
            circle(60, 60, 40.5, 'none', C['metal_groove'], 0.8) + circle(60, 60, 37, 'url(#pcb)', C['pcb_edge'], 1.4))
    if small:
        return body + chip(60, 60, 30, 3, 5, 4)
    side = (trace([(52.57, 43), (52.57, 38), (46, 31.5)]) + pad(46, 31.5) +
            trace([(60, 43), (60, 30)]) + pad(60, 29.5) +
            trace([(67.43, 43), (67.43, 39), (72, 34.4)]) + pad(72, 34.4, 2.1))
    body += ''.join(f'<g transform="rotate({a} 60 60)">{side}</g>' for a in (0, 90, 180, 270))
    return body + chip(60, 60, 26)


def svg(width, height, body, title='SyncWork'):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img">'
            f'<title>{title}</title>{DEFS}{body}</svg>\n')


def icon(small=False):
    return svg(120, 120, rect(4, 4, 112, 112, C['background'], 26) + mark(small))


def letters(text, size, file='seguisb.ttf', weight=QFont.Weight.DemiBold):
    """SVG path data of `text` with its baseline at y=0, its bounding box and its advance."""
    font = QFont(FONTS[file]); font.setPixelSize(size); font.setWeight(weight)
    path = QPainterPath(); path.addText(0, 0, font, text)
    parts, i, n = [], 0, path.elementCount()
    while i < n:
        e = path.elementAt(i)
        if e.type == QPainterPath.ElementType.MoveToElement:
            parts.append(f'M{e.x:.2f} {e.y:.2f}'); i += 1
        elif e.type == QPainterPath.ElementType.LineToElement:
            parts.append(f'L{e.x:.2f} {e.y:.2f}'); i += 1
        else:   # CurveTo, then two CurveToData elements
            c2, end = path.elementAt(i + 1), path.elementAt(i + 2)
            parts.append(f'C{e.x:.2f} {e.y:.2f} {c2.x:.2f} {c2.y:.2f} {end.x:.2f} {end.y:.2f}'); i += 3
    return ' '.join(parts), path.boundingRect(), QFontMetricsF(font).horizontalAdvance(text)


def paint(color):
    """Fill (and outline) of a word: a colour code, or 'metal' for the metal gradient."""
    if color == 'metal':
        return f'fill="url(#metal_text)" stroke="{C["work_edge"]}" stroke-width="0.8"'
    return f'fill="{color}"'


def logo(on_dark=False):
    """The mark on top, “SyncWork” centred below it, on the turquoise ground (or the dark one, for the sidebar)."""
    width, side, top = 300, 160, 20
    first, second = C['sync'], C['work']
    runs, x = [], 0.0
    for text, size, color, kern in (('S', BIG, first, 1), ('ync', SMALL, first, 3), ('W', BIG, second, -7), ('ork', SMALL, second, 0)):
        d, box, advance = letters(text, size)
        runs.append((d, x, box, color)); x += advance + kern
    left = min(x0 + box.left() for _, x0, box, _ in runs)
    right = max(x0 + box.right() for _, x0, box, _ in runs)
    rise = min(box.top() for _, _, box, _ in runs)
    drop = max(box.bottom() for _, _, box, _ in runs)
    shift, baseline = (width - (right - left)) / 2 - left, top + side + 18 - rise
    height = math.ceil(baseline + drop + 20)
    scale = side / 100   # the mark fills 10..110 of its 120 grid
    body = f'<g transform="translate({(width - side) / 2 - 10 * scale:.2f} {top - 10 * scale:.2f}) scale({scale})">{mark()}</g>'
    body += ''.join(f'<path transform="translate({shift + x0:.2f} {baseline:.2f})" d="{d}" {paint(color)}/>'
                    for d, x0, _, color in runs)
    return svg(width, height, rect(0, 0, width, height, C['dark_background' if on_dark else 'background'], 22) + body)


def image(path, width, height=None):
    renderer = QSvgRenderer(str(path)); size = renderer.defaultSize()
    height = height or round(width * size.height() / size.width())
    picture = QImage(width, height, QImage.Format.Format_ARGB32); picture.fill(Qt.GlobalColor.transparent)
    painter = QPainter(picture); painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, width, height)); painter.end()
    return picture


def png(picture):
    data = QByteArray(); buffer = QBuffer(data); buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    picture.save(buffer, 'PNG'); buffer.close()
    return bytes(data)


def square(path, side):
    """`path` drawn as large as fits in a transparent side × side square, centred (the logo is not quite square)."""
    renderer = QSvgRenderer(str(path)); size = renderer.defaultSize()
    scale = side / max(size.width(), size.height())
    width, height = size.width() * scale, size.height() * scale
    picture = QImage(side, side, QImage.Format.Format_ARGB32); picture.fill(Qt.GlobalColor.transparent)
    painter = QPainter(picture); painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF((side - width) / 2, (side - height) / 2, width, height)); painter.end()
    return picture


def mark_icon(side):
    """The mark on its tile; the small drawing is used up to 32 px."""
    return image(ASSETS / ('syncwork-icon-small.svg' if side <= 32 else 'syncwork-icon.svg'), side, side)


LOGO_ICON_MIN = 128   # logo.ico shows the whole logo from this size; below it the name cannot be read


def logo_icon(side):
    return square(ASSETS / 'syncwork-logo.svg', side) if side >= LOGO_ICON_MIN else mark_icon(side)


def write_ico(path, draw=mark_icon, sizes=(16, 20, 24, 32, 40, 48, 64, 128, 256)):
    """A Windows icon with PNG entries; `draw(side)` makes the picture of each size."""
    entries = [png(draw(s)) for s in sizes]
    offset, table = 6 + 16 * len(sizes), b''
    for s, data in zip(sizes, entries):
        table += struct.pack('<BBBBHHII', s % 256, s % 256, 0, 0, 1, 32, len(data), offset); offset += len(data)
    path.write_bytes(struct.pack('<HHH', 0, 1, len(sizes)) + table + b''.join(entries))


def preview(path):
    """Icon, the small sizes and both logos on one sheet."""
    sheet = QImage(760, 700, QImage.Format.Format_ARGB32); sheet.fill(QColor('#f4f5f7'))
    painter = QPainter(sheet); painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    note = QFont(FONTS['segoeui.ttf']); note.setPixelSize(14)
    painter.drawImage(30, 30, image(ASSETS / 'syncwork-icon.svg', 190, 190))
    x = 30
    for s in (64, 48, 32, 16):
        painter.drawImage(x, 250 + (64 - s) // 2, image(ASSETS / ('syncwork-icon-small.svg' if s <= 32 else 'syncwork-icon.svg'), s, s))
        x += s + 18
    painter.setFont(note); painter.setPen(QColor('#5f6b78'))
    painter.drawText(QRectF(30, 322, 220, 20), Qt.AlignmentFlag.AlignLeft, '64 · 48 · 32 · 16 px')
    light = image(ASSETS / 'syncwork-logo.svg', 300)
    painter.fillRect(QRectF(260, 20, 470, light.height() + 20), QColor('#ffffff'))
    painter.drawImage(345, 30, light)
    painter.drawImage(345, light.height() + 60, image(ASSETS / 'syncwork-logo-dark.svg', 300))
    painter.end()
    sheet.save(str(path))


if __name__ == '__main__':
    for name, content in (('syncwork-icon.svg', icon()), ('syncwork-icon-small.svg', icon(small=True)),
                          ('syncwork-logo.svg', logo()), ('syncwork-logo-dark.svg', logo(on_dark=True))):
        (ASSETS / name).write_text(content, encoding='utf-8')
    write_ico(ASSETS / 'syncwork.ico')
    write_ico(ASSETS / 'logo.ico', logo_icon)
    image(ASSETS / 'syncwork-icon.svg', 256, 256).save(str(ASSETS / 'syncwork-icon-256.png'))
    preview(Path(__file__).resolve().parent / 'onizleme.png')
    print('SyncWork logo files written to', ASSETS)
