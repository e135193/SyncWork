"""Pictures of a STEP 3D model from every axis, for the in-app viewer.

The STEP data is turned into a triangle mesh by OpenCascade (`cascadio`, entirely in memory) and drawn
from seven directions with a small painter's-algorithm renderer: isometric plus front, back, top, bottom,
left and right. The work runs in a separate process (`python -m syncwork.cad_views`, STEP bytes on
stdin, a ZIP of PNG pictures on stdout), so a large or broken model can neither freeze nor crash the
application, and no plaintext copy of the model is written to disk.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

# key, caption (Turkish; translated where shown), where the eye is, which way is up.
# Z is up, as in most CAD programs; the front view looks along +Y.
VIEWS = (
    ('iso', 'İzometrik', (1.0, -1.0, 0.8), (0.0, 0.0, 1.0)),
    ('front', 'Ön', (0.0, -1.0, 0.0), (0.0, 0.0, 1.0)),
    ('back', 'Arka', (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
    ('top', 'Üst', (0.0, 0.0, 1.0), (0.0, 1.0, 0.0)),
    ('bottom', 'Alt', (0.0, 0.0, -1.0), (0.0, -1.0, 0.0)),
    ('left', 'Sol', (-1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    ('right', 'Sağ', (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
)
CAPTIONS = {key: caption for key, caption, _, _ in VIEWS}
IMAGE_SIZE = (1800, 1360)            # twice the first 900 × 680, so the large view stays sharp when zoomed in
LINE_WIDTH_AT = 900                  # line widths below are for a picture this wide; they grow with the picture
BASE_COLOR = (86, 140, 168)          # steel blue, for models without colours
PLAIN_COLOR = (190, 190, 190)        # light grey, for the parts without a colour in a coloured model (as CAD programs show them)
EDGE_DARKEN = 0.45                   # outlines are the face's own colour this much darker...
DARK_FACE = 70                       # ...or, on faces darker than this (black IC bodies), lighter by EDGE_LIGHTEN
EDGE_LIGHTEN = 95
MIN_ALPHA = 40                       # see-through parts (LED lenses, glass) never vanish completely
VERSION = 2                          # 2: the model's own colours (1, without a version in info.json: all steel blue)
FEATURE_ANGLE = 0.5                  # radians between neighbouring faces that make a drawn edge
TIMEOUT = 300                        # seconds a conversion may take
MAX_SPLIT_FACES = 60000              # models with more triangles than this are already finely meshed
INFO = 'info.json'


class ViewError(ValueError):
    """The model could not be turned into pictures (the message is shown to the user)."""


def srgb(colors):
    """glTF colours are linear light; STEP files (and the screen) use sRGB. RGBA uint8 in, RGBA uint8 out."""
    import numpy
    colors = numpy.asarray(colors, dtype=float)
    linear = colors[..., :3] / 255.0
    shown = numpy.where(linear <= 0.0031308, 12.92 * linear, 1.055 * numpy.power(linear, 1 / 2.4) - 0.055)
    return numpy.concatenate([numpy.clip(numpy.round(shown * 255.0), 0, 255), colors[..., 3:]], axis=-1).astype(numpy.uint8)


def part_colors(mesh):
    """RGBA (uint8, sRGB) of every triangle of one glTF part as the STEP file coloured it (OpenCascade turns STEP
    colours into one material per colour, or face colours), or None when it gave the part no colour."""
    import numpy
    visual = mesh.visual
    if getattr(visual, 'kind', None) in ('face', 'vertex'):
        return srgb(numpy.asarray(visual.face_colors, dtype=numpy.uint8)[:, :4])
    material = getattr(visual, 'material', None)
    color = getattr(material, 'baseColorFactor', None) if material is not None else None
    if color is None and material is not None:
        color = getattr(material, 'diffuse', None)   # a simple (non-PBR) material
    if color is None:
        return None
    color = numpy.asarray(color, dtype=float).ravel()
    if color.size == 3:
        color = numpy.append(color, 255.0)
    if color.size != 4:
        return None
    if color.max() <= 1.0:   # 0…1 factors
        color = color * 255.0
    return numpy.tile(srgb(numpy.clip(numpy.round(color), 0, 255)), (len(mesh.faces), 1))


def mesh_from_step(data):
    """Triangles of a STEP model: (vertices in mm as an (n, 3) array, faces as an (m, 3) array, the colour of
    every face as an (m, 4) RGBA uint8 array: the model's own, BASE_COLOR when it has none, PLAIN_COLOR for its
    uncoloured parts)."""
    import cascadio
    import numpy
    import trimesh
    if not data.lstrip(b'\xef\xbb\xbf \t\r\n').startswith(b'ISO-10303-21'):
        raise ViewError('not a STEP file')
    # relative tolerance: the mesh density follows the size of each edge, so big and small models alike stay drawable
    glb = cascadio.to_glb_bytes(bytes(data), tol_linear=0.02, tol_angular=0.4, tol_relative=True)
    scene = trimesh.load(io.BytesIO(glb), file_type='glb')
    if isinstance(scene, trimesh.Trimesh):
        scene = trimesh.Scene(scene)
    points, triangles, colors, offset = [], [], [], 0
    for node in scene.graph.nodes_geometry:   # every part, placed in the assembly, keeping its own colours
        transform, name = scene.graph[node]
        part = scene.geometry.get(name)
        if not isinstance(part, trimesh.Trimesh) or not len(part.faces):
            continue
        points.append(trimesh.transform_points(numpy.asarray(part.vertices, dtype=float), transform))
        triangles.append(numpy.asarray(part.faces, dtype=int) + offset)
        colors.append(part_colors(part))
        offset += len(part.vertices)
    if not triangles:
        raise ViewError('no geometry')
    plain = numpy.array((*(PLAIN_COLOR if any(c is not None for c in colors) else BASE_COLOR), 255), dtype=numpy.uint8)
    colors = [c if c is not None else numpy.tile(plain, (len(t), 1)) for c, t in zip(colors, triangles)]
    mesh = trimesh.Trimesh(numpy.vstack(points), numpy.vstack(triangles), process=False)
    mesh.merge_vertices()   # only renumbers the corners; the faces and so their colours stay in order
    vertices, faces = numpy.asarray(mesh.vertices, dtype=float) * 1000.0, numpy.asarray(mesh.faces, dtype=int)   # glTF is in metres
    colors = numpy.vstack(colors)
    # the painter's algorithm sorts whole triangles; long ones (flat CAD faces) are split so that sorting stays right
    diagonal = float(numpy.linalg.norm(vertices.max(axis=0) - vertices.min(axis=0)))
    if len(faces) < MAX_SPLIT_FACES and diagonal > 0:
        vertices, faces, source = trimesh.remesh.subdivide_to_size(vertices, faces, max_edge=diagonal / 25, max_iter=8, return_index=True)
        colors = colors[source]
    return vertices, faces, colors


def feature_edges(vertices, faces):
    """Edges worth drawing: where neighbouring faces meet at an angle, plus open borders. [(a, b, face)]"""
    import numpy
    tri = vertices[faces]
    normals = numpy.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    lengths = numpy.linalg.norm(normals, axis=1)
    normals = numpy.divide(normals, lengths[:, None], out=numpy.zeros_like(normals), where=lengths[:, None] > 0)
    owners = {}
    for index, (a, b, c) in enumerate(faces.tolist()):
        for edge in ((a, b), (b, c), (c, a)):
            owners.setdefault((min(edge), max(edge)), []).append(index)
    edges = []
    for (a, b), touching in owners.items():
        if len(touching) == 2:
            if float(numpy.dot(normals[touching[0]], normals[touching[1]])) > numpy.cos(FEATURE_ANGLE):
                continue
        edges.append((a, b, touching))
    return normals, edges


def render(vertices, faces, eye, up, size=IMAGE_SIZE, prepared=None, colors=None):
    """One shaded, outlined picture of the mesh seen from direction `eye` (PNG bytes). `colors` are the faces'
    RGBA colours (mesh_from_step), BASE_COLOR for all when not given."""
    import numpy
    from PySide6.QtCore import QBuffer, QIODevice, QPointF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF
    normals, edges = prepared or feature_edges(vertices, faces)
    forward = -numpy.asarray(eye, float); forward /= numpy.linalg.norm(forward)
    right = numpy.cross(forward, up); right /= numpy.linalg.norm(right)
    upward = numpy.cross(right, forward)
    xs, ys, depth = vertices @ right, vertices @ upward, vertices @ forward
    width, height = size
    unit = width / LINE_WIDTH_AT
    margin = 0.07
    span = max(xs.max() - xs.min(), ys.max() - ys.min(), 1e-9)
    scale = min(width * (1 - 2 * margin) / max(xs.max() - xs.min(), span * 1e-3), height * (1 - 2 * margin) / max(ys.max() - ys.min(), span * 1e-3))
    px = (xs - (xs.max() + xs.min()) / 2) * scale + width / 2
    py = height / 2 - (ys - (ys.max() + ys.min()) / 2) * scale
    # light comes from the viewer, a little from the upper left; both sides of a face are lit alike
    light = -forward + 0.45 * upward - 0.30 * right
    light /= numpy.linalg.norm(light)
    shade = 0.30 + 0.70 * numpy.abs(normals @ light)
    if colors is None:
        colors = numpy.tile(numpy.array((*BASE_COLOR, 255), dtype=numpy.uint8), (len(faces), 1))
    base = colors[:, :3].astype(float)
    fill = numpy.minimum(255, base * shade[:, None] + 40 * (1 - shade[:, None])).astype(int)
    alpha = numpy.maximum(colors[:, 3].astype(int), MIN_ALPHA)
    dark = base @ numpy.array((0.299, 0.587, 0.114)) < DARK_FACE
    outline = numpy.where(dark[:, None], numpy.minimum(255, base + EDGE_LIGHTEN), base * EDGE_DARKEN).astype(int)
    order = numpy.argsort(-depth[faces].mean(axis=1))          # far to near
    rank = numpy.empty(len(order), dtype=int); rank[order] = numpy.arange(len(order))
    drawn_after = {}
    for a, b, touching in edges:                                 # an edge is drawn with the nearest face that has it
        drawn_after.setdefault(max(touching, key=lambda f: rank[f]), []).append((a, b))
    area = numpy.abs((px[faces[:, 1]] - px[faces[:, 0]]) * (py[faces[:, 2]] - py[faces[:, 0]])
                     - (px[faces[:, 2]] - px[faces[:, 0]]) * (py[faces[:, 1]] - py[faces[:, 0]]))
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor('white'))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    edge_pens = {}
    for face in order.tolist():
        a, b, c = faces[face]
        if area[face] >= 0.05:                                   # skip triangles far below one pixel
            color = QColor(*fill[face].tolist(), int(alpha[face]))
            # a pen of the face's colour hides the seams between triangles; see-through faces would show it twice
            painter.setPen(QPen(color, 0.8 * unit) if alpha[face] >= 255 else Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawPolygon(QPolygonF([QPointF(px[a], py[a]), QPointF(px[b], py[b]), QPointF(px[c], py[c])]))
        if face in drawn_after:
            key = tuple(outline[face].tolist())
            if key not in edge_pens:
                edge_pens[key] = QPen(QColor(*key)); edge_pens[key].setWidthF(1.1 * unit)
            painter.setPen(edge_pens[key])
            for p, q in drawn_after[face]:
                painter.drawLine(QPointF(px[p], py[p]), QPointF(px[q], py[q]))
    painter.end()
    buffer = QBuffer(); buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, 'PNG')
    return bytes(buffer.data())


def build_bundle(data):
    """All views of a STEP model as one ZIP: info.json (views, size in mm, triangle count) and one PNG per view."""
    vertices, faces, colors = mesh_from_step(data)
    prepared = feature_edges(vertices, faces)
    size = (vertices.max(axis=0) - vertices.min(axis=0)).round(2).tolist()
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_STORED) as bundle:
        for key, _, eye, up in VIEWS:
            bundle.writestr(f'{key}.png', render(vertices, faces, eye, up, prepared=prepared, colors=colors))
        bundle.writestr(INFO, json.dumps(dict(views=[key for key, *_ in VIEWS], size_mm=size, triangles=int(len(faces)),
                                              image_size=list(IMAGE_SIZE), version=VERSION)))
    return out.getvalue()


def read_bundle(bundle):
    """(info dict, {view key: PNG bytes}) from build_bundle()'s ZIP; ViewError when it is not one."""
    try:
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            info = json.loads(archive.read(INFO))
            return info, {key: archive.read(f'{key}.png') for key in info['views'] if key in CAPTIONS}
    except (zipfile.BadZipFile, KeyError, ValueError) as exc:
        raise ViewError('bad bundle') from exc


def outdated(info):
    """True for views drawn by an earlier version: smaller than IMAGE_SIZE (the first ones were 900 × 680 and their
    info.json has no image_size) or all in steel blue instead of the model's own colours (no version)."""
    return list(info.get('image_size') or (0, 0))[0] < IMAGE_SIZE[0] or int(info.get('version') or 1) < VERSION


def needs_drawing(bundle):
    """True when stored views (a build_bundle ZIP or None) are missing, unreadable or outdated."""
    if bundle is None:
        return True
    try:
        return outdated(read_bundle(bundle)[0])
    except ViewError:
        return True


def interpreter():
    """(program, extra environment) for running Python here without a console window. On Windows a venv's own
    launcher (uv's pythonw.exe included) starts the console python.exe, whose new window CREATE_NO_WINDOW cannot
    hide; so the base interpreter is run directly, as this venv (__PYVENV_LAUNCHER__), with CREATE_NO_WINDOW."""
    base = getattr(sys, '_base_executable', '') or sys.executable
    if os.name != 'nt' or not base or os.path.normcase(os.path.abspath(base)) == os.path.normcase(os.path.abspath(sys.executable)):
        return sys.executable, {}
    console = Path(base).with_name('python.exe')
    return str(console if console.exists() else base), {'__PYVENV_LAUNCHER__': sys.executable}


def make_views(data, timeout=TIMEOUT, cancelled=lambda: False):
    """Run build_bundle() in a separate process. Raises ViewError if the model cannot be drawn,
    TimeoutError when it takes too long, InterruptedError when `cancelled()` becomes true."""
    if getattr(sys, 'frozen', False):   # the compiled program has no python.exe: a copy of itself draws (SyncWork.py --cad-views)
        root = Path(sys.executable).resolve().parent
        command, env = [sys.executable, '--cad-views'], dict(os.environ, QT_QPA_PLATFORM='offscreen')
    else:
        root = Path(__file__).resolve().parent.parent
        program, extra = interpreter()
        command = [program, '-m', 'syncwork.cad_views']
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen', PYTHONPATH=str(root) + os.pathsep + os.environ.get('PYTHONPATH', ''), **extra)
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, cwd=str(root), env=env, creationflags=flags)
    import threading
    result = {}
    def talk():
        try:
            result['out'], result['err'] = process.communicate(bytes(data))
        except Exception as exc:   # a broken pipe, for example: the child would wait for its input forever
            process.kill()
            result['err'] = str(exc).encode()
    worker = threading.Thread(target=talk, daemon=True)
    worker.start()
    waited = 0.0
    while worker.is_alive():
        worker.join(0.2); waited += 0.2
        if cancelled() or waited > timeout:
            process.kill(); worker.join()
            raise InterruptedError() if cancelled() else TimeoutError()
    if process.returncode != 0 or not result.get('out'):
        lines = (result.get('err') or b'').decode('utf-8', 'replace').strip().splitlines()
        raise ViewError(lines[-1] if lines else 'failed')
    return result['out']


def main():
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication(sys.argv[:1])   # QPainter needs Qt's GUI side, even off screen
    # A windowed exe (the compiled program) may start without sys.stdin/stdout; the pipes are still file 0 and 1.
    stream = lambda std, number, mode: std.buffer if std is not None else open(number, mode, closefd=False)
    data = stream(sys.stdin, 0, 'rb').read()
    try:
        bundle = build_bundle(data)
    except Exception as exc:   # the parent shows a translated message; this line only explains it
        if sys.stderr is not None:
            print(f'{type(exc).__name__}: {exc}', file=sys.stderr)
        return 1
    out = stream(sys.stdout, 1, 'wb')
    out.write(bundle)
    out.flush()
    del app
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
