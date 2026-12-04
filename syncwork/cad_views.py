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
IMAGE_SIZE = (900, 680)
BASE_COLOR = (86, 140, 168)          # steel blue
EDGE_COLOR = (40, 52, 64)
FEATURE_ANGLE = 0.5                  # radians between neighbouring faces that make a drawn edge
TIMEOUT = 300                        # seconds a conversion may take
MAX_SPLIT_FACES = 60000              # models with more triangles than this are already finely meshed
INFO = 'info.json'


class ViewError(ValueError):
    """The model could not be turned into pictures (the message is shown to the user)."""


def mesh_from_step(data):
    """Triangles of a STEP model: (vertices in mm as an (n, 3) array, faces as an (m, 3) array)."""
    import cascadio
    import numpy
    import trimesh
    if not data.lstrip(b'\xef\xbb\xbf \t\r\n').startswith(b'ISO-10303-21'):
        raise ViewError('not a STEP file')
    # relative tolerance: the mesh density follows the size of each edge, so big and small models alike stay drawable
    glb = cascadio.to_glb_bytes(bytes(data), tol_linear=0.02, tol_angular=0.4, tol_relative=True)
    scene = trimesh.load(io.BytesIO(glb), file_type='glb')
    mesh = scene if isinstance(scene, trimesh.Trimesh) else scene.to_geometry()   # every part, placed in the assembly
    if not isinstance(mesh, trimesh.Trimesh) or not len(mesh.faces):
        raise ViewError('no geometry')
    mesh.merge_vertices()
    vertices, faces = numpy.asarray(mesh.vertices, dtype=float) * 1000.0, numpy.asarray(mesh.faces, dtype=int)   # glTF is in metres
    # the painter's algorithm sorts whole triangles; long ones (flat CAD faces) are split so that sorting stays right
    diagonal = float(numpy.linalg.norm(vertices.max(axis=0) - vertices.min(axis=0)))
    if len(faces) < MAX_SPLIT_FACES and diagonal > 0:
        vertices, faces = trimesh.remesh.subdivide_to_size(vertices, faces, max_edge=diagonal / 25, max_iter=8)
    return vertices, faces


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


def render(vertices, faces, eye, up, size=IMAGE_SIZE, prepared=None):
    """One shaded, outlined picture of the mesh seen from direction `eye` (PNG bytes)."""
    import numpy
    from PySide6.QtCore import QBuffer, QIODevice, QPointF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF
    normals, edges = prepared or feature_edges(vertices, faces)
    forward = -numpy.asarray(eye, float); forward /= numpy.linalg.norm(forward)
    right = numpy.cross(forward, up); right /= numpy.linalg.norm(right)
    upward = numpy.cross(right, forward)
    xs, ys, depth = vertices @ right, vertices @ upward, vertices @ forward
    width, height = size
    margin = 0.07
    span = max(xs.max() - xs.min(), ys.max() - ys.min(), 1e-9)
    scale = min(width * (1 - 2 * margin) / max(xs.max() - xs.min(), span * 1e-3), height * (1 - 2 * margin) / max(ys.max() - ys.min(), span * 1e-3))
    px = (xs - (xs.max() + xs.min()) / 2) * scale + width / 2
    py = height / 2 - (ys - (ys.max() + ys.min()) / 2) * scale
    # light comes from the viewer, a little from the upper left; both sides of a face are lit alike
    light = -forward + 0.45 * upward - 0.30 * right
    light /= numpy.linalg.norm(light)
    shade = 0.30 + 0.70 * numpy.abs(normals @ light)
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
    edge_pen = QPen(QColor(*EDGE_COLOR)); edge_pen.setWidthF(1.1)
    for face in order.tolist():
        a, b, c = faces[face]
        if area[face] >= 0.05:                                   # skip triangles far below one pixel
            level = shade[face]
            color = QColor(*(int(min(255, channel * level + 40 * (1 - level))) for channel in BASE_COLOR))
            painter.setPen(QPen(color, 0.8))
            painter.setBrush(color)
            painter.drawPolygon(QPolygonF([QPointF(px[a], py[a]), QPointF(px[b], py[b]), QPointF(px[c], py[c])]))
        if face in drawn_after:
            painter.setPen(edge_pen)
            for p, q in drawn_after[face]:
                painter.drawLine(QPointF(px[p], py[p]), QPointF(px[q], py[q]))
    painter.end()
    buffer = QBuffer(); buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, 'PNG')
    return bytes(buffer.data())


def build_bundle(data):
    """All views of a STEP model as one ZIP: info.json (views, size in mm, triangle count) and one PNG per view."""
    vertices, faces = mesh_from_step(data)
    prepared = feature_edges(vertices, faces)
    size = (vertices.max(axis=0) - vertices.min(axis=0)).round(2).tolist()
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_STORED) as bundle:
        for key, _, eye, up in VIEWS:
            bundle.writestr(f'{key}.png', render(vertices, faces, eye, up, prepared=prepared))
        bundle.writestr(INFO, json.dumps(dict(views=[key for key, *_ in VIEWS], size_mm=size, triangles=int(len(faces)))))
    return out.getvalue()


def read_bundle(bundle):
    """(info dict, {view key: PNG bytes}) from build_bundle()'s ZIP; ViewError when it is not one."""
    try:
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            info = json.loads(archive.read(INFO))
            return info, {key: archive.read(f'{key}.png') for key in info['views'] if key in CAPTIONS}
    except (zipfile.BadZipFile, KeyError, ValueError) as exc:
        raise ViewError('bad bundle') from exc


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
    root = Path(__file__).resolve().parent.parent
    program, extra = interpreter()
    env = dict(os.environ, QT_QPA_PLATFORM='offscreen', PYTHONPATH=str(root) + os.pathsep + os.environ.get('PYTHONPATH', ''), **extra)
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    process = subprocess.Popen([program, '-m', 'syncwork.cad_views'], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, cwd=str(root), env=env, creationflags=flags)
    import threading
    result = {}
    def talk():
        result['out'], result['err'] = process.communicate(bytes(data))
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
    data = sys.stdin.buffer.read()
    try:
        bundle = build_bundle(data)
    except Exception as exc:   # the parent shows a translated message; this line only explains it
        print(f'{type(exc).__name__}: {exc}', file=sys.stderr)
        return 1
    sys.stdout.buffer.write(bundle)
    sys.stdout.buffer.flush()
    del app
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
