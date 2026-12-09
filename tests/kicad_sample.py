"""A small KiCad board (.kicad_pcb) for screenshots and tests: a power connector, an SOIC-8, passives, a LED,
a pin header, mounting holes, tracks on both sides, vias and a ground zone. Generated, so no KiCad file is needed."""


def _pads(ref, x0, y0, angle, pads):
    """Absolute pad centres of a footprint (KiCad turns local points counter-clockwise)."""
    from math import cos, radians, sin
    c, s = cos(radians(angle)), sin(radians(angle))
    return {(ref, num): (round(x0 + x * c + y * s, 3), round(y0 - x * s + y * c, 3)) for num, x, y, *_ in pads}


def _footprint(name, ref, value, x0, y0, angle, pads, silk=(), fab=(), ref_at=(0, -1.8)):
    """pads: (number, x, y, kind, shape, w, h, drill)."""
    lines = [f'  (footprint "{name}" (layer "F.Cu") (at {x0} {y0} {angle})',
             f'    (property "Reference" "{ref}" (at {ref_at[0]} {ref_at[1]} 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))',
             f'    (property "Value" "{value}" (at 0 0 0) (layer "F.Fab") (effects (font (size 0.8 0.8) (thickness 0.12))))']
    for (sx, sy), (ex, ey) in silk:
        lines.append(f'    (fp_line (start {sx} {sy}) (end {ex} {ey}) (stroke (width 0.12) (type solid)) (layer "F.SilkS"))')
    for (sx, sy), (ex, ey) in fab:
        lines.append(f'    (fp_rect (start {sx} {sy}) (end {ex} {ey}) (stroke (width 0.1) (type solid)) (fill none) (layer "F.Fab"))')
    for num, x, y, kind, shape, w, h, drill in pads:
        layers = '"*.Cu" "*.Mask"' if kind != 'smd' else '"F.Cu" "F.Paste" "F.Mask"'
        extra = f' (drill {drill})' if drill else ''
        extra += ' (roundrect_rratio 0.25)' if shape == 'roundrect' else ''
        lines.append(f'    (pad "{num}" {kind} {shape} (at {x} {y} {angle}) (size {w} {h}){extra} (layers {layers}))')
    lines.append('  )')
    return '\n'.join(lines), _pads(ref, x0, y0, angle, pads)


def _route(a, b):
    """Points of a track from a to b: straight, then 45°."""
    (ax, ay), (bx, by) = a, b
    dx, dy = bx - ax, by - ay
    if abs(dx) >= abs(dy):
        bend = (round(bx - (abs(dy) if dx > 0 else -abs(dy)), 3), ay)
    else:
        bend = (ax, round(by - (abs(dx) if dy > 0 else -abs(dx)), 3))
    return [a, b] if bend in (a, b) else [a, bend, b]   # a straight or exactly 45° track needs no bend


def sample_board(title='POWER BOARD v1'):
    """The board as KiCad file bytes."""
    chip = 'smd', 'roundrect', 1.0, 1.25, None
    parts, pads = [], {}
    def add(*args, **kw):
        text, where = _footprint(*args, **kw); parts.append(text); pads.update(where)
    two = lambda: [(1, -0.95, 0, *chip), (2, 0.95, 0, *chip)]
    add('TerminalBlock:2P_5.0mm', 'J1', 'PWR', 106, 120, 0, [(1, 0, -2.5, 'thru_hole', 'rect', 2.4, 2.4, 1.2), (2, 0, 2.5, 'thru_hole', 'circle', 2.4, 2.4, 1.2)],
        silk=[((-2.8, -5.3), (2.8, -5.3)), ((2.8, -5.3), (2.8, 5.3)), ((2.8, 5.3), (-2.8, 5.3)), ((-2.8, 5.3), (-2.8, -5.3))], ref_at=(0, -6.4))
    add('Package_SO:SOIC-8', 'U1', 'LM2596', 130, 118, 0,
        [(i + 1, -2.475, round(-1.905 + 1.27 * i, 3), 'smd', 'roundrect', 1.95, 0.6, None) for i in range(4)] +
        [(i + 5, 2.475, round(1.905 - 1.27 * i, 3), 'smd', 'roundrect', 1.95, 0.6, None) for i in range(4)],
        silk=[((-1.95, -2.6), (1.95, -2.6)), ((-1.95, 2.6), (1.95, 2.6)), ((-3.7, -2.6), (-1.95, -2.6))], fab=[((-1.95, -2.45), (1.95, 2.45))], ref_at=(0, -3.6))
    for ref, value, x, y, angle in [('R1', '10k', 138, 114, 0), ('R2', '4k7', 138, 121, 0), ('C1', '10uF', 114, 112, 90), ('C2', '100nF', 122, 124, 90), ('D1', 'LED', 146, 110, 0)]:
        add(f'Resistor_SMD:{ref[0]}_0805', ref, value, x, y, angle, two(), silk=[((-0.25, -0.8), (0.25, -0.8)), ((-0.25, 0.8), (0.25, 0.8))],
            fab=[((-1.0, -0.62), (1.0, 0.62))], ref_at=(0, -1.7) if angle == 0 else (0, -2.3))   # turned 90°: local -y is the left side
    add('Connector:PinHeader_1x04', 'J2', 'SPI', 152, 114, 0,
        [(i + 1, 0, round(2.54 * i, 2), 'thru_hole', 'rect' if i == 0 else 'oval', 1.7, 1.7, 1.0) for i in range(4)],
        silk=[((-1.33, -1.33), (1.33, -1.33)), ((1.33, -1.33), (1.33, 8.95)), ((1.33, 8.95), (-1.33, 8.95)), ((-1.33, 8.95), (-1.33, -1.33))], ref_at=(0, -2.4))
    for index, (x, y) in enumerate([(104, 104), (156, 104), (104, 136), (156, 136)]):
        text, _ = _footprint('MountingHole:3.2mm', f'H{index + 1}', 'M3', x, y, 0, [('', 0, 0, 'np_thru_hole', 'circle', 3.2, 3.2, 3.2)], ref_at=(0, -3.2))
        parts.append(text.replace('(layer "F.SilkS") (effects', '(layer "F.SilkS") (hide yes) (effects'))
    tracks, vias = [], []
    def track(a, b, width=0.25, layer='F.Cu'):
        a, b = pads.get(a, a), pads.get(b, b)
        points = _route(a, b)
        for (sx, sy), (ex, ey) in zip(points, points[1:]):
            if (sx, sy) != (ex, ey):
                tracks.append(f'  (segment (start {sx} {sy}) (end {ex} {ey}) (width {width}) (layer "{layer}") (net 0))')
    def via(x, y):
        vias.append(f'  (via (at {x} {y}) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net 0))')
        return x, y
    track(('J1', 1), (110.5, 117.5), 0.6); track((110.5, 117.5), (114, 114), 0.6); track((114, 114), ('C1', 1), 0.6)
    track((114, 114), (124.5, 114), 0.6); track((124.5, 114), ('U1', 1), 0.6)
    track(('U1', 8), ('R1', 1)); track(('R1', 2), (142.5, 114)); track((142.5, 114), ('D1', 1)); track(('D1', 2), (150, 110)); track((150, 110), ('J2', 1))
    track(('U1', 7), (134.5, 117.365)); track((134.5, 117.365), ('R2', 1)); track(('R2', 2), (148.5, 121)); track((148.5, 121), ('J2', 2))
    track(('U1', 4), via(125.5, 122.5), 0.4); track(('C2', 1), (122, 122.5), 0.4); track((122, 122.5), (125.5, 122.5), 0.4)
    track(('C2', 2), via(122, 127.5), 0.4); track(('C1', 2), via(114, 108.5), 0.4); track(('J1', 2), via(110, 126), 0.6)
    track(('U1', 5), via(134.5, 124)); track((134.5, 124), (149.5, 124), layer='B.Cu'); track((149.5, 124), ('J2', 3), layer='B.Cu')
    track(('U1', 2), via(124.5, 117.365)); track((124.5, 117.365), (118, 117.365), layer='B.Cu'); track((118, 117.365), (118, 130), layer='B.Cu')
    track((118, 130), (150, 130), layer='B.Cu'); track((150, 130), ('J2', 4), layer='B.Cu')
    zone = ('  (zone (net 0) (net_name "GND") (layer "B.Cu") (hatch edge 0.5)\n'
            '    (filled_polygon (layer "B.Cu") (pts (xy 101 101) (xy 159 101) (xy 159 139) (xy 101 139))))')
    outline = '  (gr_rect (start 100 100) (end 160 140) (stroke (width 0.1) (type default)) (fill none) (layer "Edge.Cuts"))'
    label = f'  (gr_text "{title}" (at 130 135.5 0) (layer "F.SilkS") (effects (font (size 1.5 1.5) (thickness 0.25))))'
    text = '\n'.join(['(kicad_pcb (version 20240108) (generator "pcbnew")',
                      '  (general (thickness 1.6))',
                      '  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (37 "F.SilkS" user) (44 "Edge.Cuts" user) (49 "F.Fab" user))',
                      outline, zone, *parts, *tracks, *vias, label, ')', ''])
    return text.encode('utf-8')


if __name__ == '__main__':
    import sys
    sys.stdout.buffer.write(sample_board())
