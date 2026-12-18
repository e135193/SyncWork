"""Encrypted attachments, all kept in one pack file next to the vault (data/<vault>.attachments.bin).

Each attachment is a separate record with its own random 256-bit key kept inside the
encrypted vault, so a password change never rewrites attachments. Records are immutable
and only appended; the vault stores each record's offset and length.
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import shutil
import stat
import struct
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .i18n import tr

MAGIC_ATT = b"WCALATT\x01"
HEADER_LEN = len(MAGIC_ATT) + 16
OVERHEAD = HEADER_LEN + 12 + 16
MAX_ATTACHMENT_BYTES = 100 * 1024 * 1024   # per file; pack scans and backup checks use the same limit
MAX_ATTACHMENT_MB = MAX_ATTACHMENT_BYTES // (1024 * 1024)   # for messages
MAX_STAGED_BYTES = 200 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
THUMBNAIL_SIZE = (240, 180)
MAX_THUMBNAIL_BYTES = 64 * 1024
TEMP_PREFIX = 'SyncWork-'
OLD_TEMP_PREFIXES = ('IsTakibim-',)   # the app's name before SyncWork: copies left by it are cleaned too
FILE_ID = re.compile(r'^[0-9a-f]{32}$')
STORED_NAME = re.compile(r'^[0-9a-f]{32}\.bin$')
PACK_HEADER = b'WCALPACK\x01' + bytes(7)   # 16 bytes: magic, format version, reserved
LENGTH = struct.Struct('<Q')

IMAGE_EXTENSIONS = {'png', 'jpg', 'jpeg', 'webp', 'bmp', 'gif', 'svg'}
IMAGE_FORMATS = ('png', 'jpeg', 'webp', 'bmp', 'gif', 'svg')   # as QImageReader names them
SVG_RENDER_SIDE = 2400   # vector images are drawn this large (longest side) for viewing, never stored as pixels
FILE_TYPES = {
    **{ext: 'Resim' for ext in IMAGE_EXTENSIONS},
    'pdf': 'PDF', 'doc': 'Word', 'docx': 'Word',
    'xls': 'Excel', 'xlsx': 'Excel', 'csv': 'Excel', 'ppt': 'PowerPoint', 'pptx': 'PowerPoint', 'txt': 'Metin',
    'step': 'CAD', 'stp': 'CAD',   # STEP (ISO 10303-21) 3D models, opened with the CAD program on the computer
    # KiCad schematic, board, footprint, project and symbol library: shown in the app, opened externally in KiCad
    'kicad_sch': 'KiCad', 'kicad_pcb': 'KiCad', 'kicad_mod': 'KiCad', 'kicad_pro': 'KiCad', 'kicad_sym': 'KiCad',
    'zip': 'Arşiv', '7z': 'Arşiv', 'rar': 'Arşiv',   # archives: stored as they are, opened with the archive program
}
ARCHIVE_HEADS = {'zip': (b'PK\x03\x04', b'PK\x05\x06', b'PK\x07\x08'),   # a ZIP, an empty ZIP, a split ZIP
                 '7z': (b"7z\xbc\xaf'\x1c",), 'rar': (b'Rar!\x1a\x07\x00', b'Rar!\x1a\x07\x01\x00')}   # RAR 4 and RAR 5
KICAD_HEADS = {'kicad_sch': (b'(kicad_sch',), 'kicad_pcb': (b'(kicad_pcb',), 'kicad_mod': (b'(footprint', b'(module'),
               'kicad_sym': (b'(kicad_symbol_lib',), 'kicad_pro': (b'{',)}   # how each file starts, after a BOM and white space
ALLOWED_DESCRIPTION = 'resim (PNG, JPEG, WebP, BMP, GIF, SVG), PDF, Word (DOC, DOCX), Excel (XLS, XLSX, CSV), PowerPoint (PPT, PPTX), metin (TXT), CAD (STEP, STP), KiCad (şema, kart, footprint, proje, sembol kütüphanesi) ve arşiv (ZIP, 7Z, RAR)'
DAMAGED = 'Ek dosyası hasarlı veya değiştirilmiş.'
MISSING = 'Ekin verisi ek dosyasında bulunamadı. Yedekten geri yükleyebilirsiniz.'
OLE_SIGNATURE = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'
RESERVED_NAMES = {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)), *(f'LPT{i}' for i in range(1, 10))}


class MissingAttachmentsError(ValueError):
    def __init__(self, count):
        super().__init__(tr('{count} ekin verisi ne bu yedekte ne de bilgisayardaki ek dosyasında sağlam olarak bulunamadı.', count=count))
        self.count = count


def dialog_filter():
    return ';;'.join([tr('Desteklenen dosyalar')+' ('+' '.join('*.'+e for e in sorted(FILE_TYPES))+')',
                      tr('Resimler')+' (*.png *.jpg *.jpeg *.webp *.bmp *.gif *.svg)', 'PDF (*.pdf)', 'Word (*.doc *.docx)',
                      'Excel (*.xls *.xlsx *.csv)', 'PowerPoint (*.ppt *.pptx)', tr('Metin')+' (*.txt)', 'CAD - STEP (*.step *.stp)',
                      'KiCad (*.kicad_sch *.kicad_pcb *.kicad_mod *.kicad_pro *.kicad_sym)', tr('Arşiv')+' (*.zip *.7z *.rar)'])


def extension(name):
    return Path(str(name or '')).suffix.lower().lstrip('.')


def type_label(name):
    return FILE_TYPES.get(extension(name), 'Dosya')


def clean_name(name, default='ek'):
    text = Path(str(name or '').replace('\\', '/')).name.strip()
    text = ''.join(ch for ch in text if ch >= ' ')
    return text or default


MAX_NAME_LENGTH = 200


def renamed(old, new):
    """New display name for an attachment. The extension never changes, because it decides how the file opens:
    'tatil' -> 'tatil.png', 'rapor.v2' -> 'rapor.v2.pdf'. Path separators become '_'."""
    text = ''.join(ch for ch in str(new or '') if ch >= ' ').replace('/', '_').replace('\\', '_').strip().rstrip(' .')
    if not text:
        raise ValueError(tr('Ek adı boş olamaz.'))
    ext = extension(old)
    if ext and extension(text) != ext:
        text = f'{text}.{ext}'
    if len(text) > MAX_NAME_LENGTH:
        raise ValueError(tr('Ek adı en fazla 200 karakter olabilir.'))
    return text


def safe_filename(name):
    """A Windows-safe file name that keeps the original extension."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', clean_name(name)).rstrip(' .') or 'ek'
    stem, dot, ext = text.rpartition('.')
    if not dot:
        stem, ext = text, ''
    if stem.split('.')[0].upper() in RESERVED_NAMES:
        stem = '_' + stem
    ext = ext[:16]
    stem = stem[:120 - len(ext) - 1] if ext else stem[:120]
    return f'{stem}.{ext}' if ext else stem


def new_identity():
    return secrets.token_hex(16), AESGCM.generate_key(bit_length=256)


def _header(file_id):
    if not isinstance(file_id, str) or not FILE_ID.match(file_id):
        raise ValueError(tr('Geçersiz ek kimliği.'))
    return MAGIC_ATT + bytes.fromhex(file_id)


def encrypt_attachment(file_id, key, data):
    header = _header(file_id)
    nonce = os.urandom(12)
    return header + nonce + AESGCM(key).encrypt(nonce, bytes(data), header)


def decrypt_attachment(file_id, key, raw):
    header = _header(file_id)
    if len(raw) < OVERHEAD or raw[:HEADER_LEN] != header:
        raise ValueError(tr(DAMAGED))
    try:
        return AESGCM(key).decrypt(raw[HEADER_LEN:HEADER_LEN+12], raw[HEADER_LEN+12:], header)
    except InvalidTag as exc:
        raise ValueError(tr(DAMAGED)) from exc


def check_content(data, size=None, sha256=None):
    if size is not None and len(data) != size:
        raise ValueError(tr(DAMAGED))
    if sha256 is not None and hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError(tr(DAMAGED))
    return data


def verify_record(ref, raw):
    """True when `raw` decrypts with the vault's key for `ref` and matches its size and SHA-256."""
    try:
        check_content(decrypt_attachment(ref['file_id'], ref['file_key'], raw), ref['size'], ref['sha256'])
        return True
    except ValueError:
        return False


def make_thumbnail(image):
    from PySide6.QtCore import QBuffer, QIODevice, Qt
    from PySide6.QtGui import QColor, QImage, QPainter
    small = image.scaled(*THUMBNAIL_SIZE, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    canvas = QImage(small.size(), QImage.Format.Format_RGB32)
    canvas.fill(QColor('white'))
    painter = QPainter(canvas)
    painter.drawImage(0, 0, small)
    painter.end()
    for quality in (80, 60, 40):
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if canvas.save(buffer, 'JPEG', quality) and len(buffer.data()) <= MAX_THUMBNAIL_BYTES:
            return bytes(buffer.data())
    return None


def svg_size(size, side):
    """`size` (a vector image's own size) scaled so its longest side is `side` pixels."""
    from PySide6.QtCore import QSize
    longest = max(size.width(), size.height(), 1)
    return QSize(max(1, round(size.width() * side / longest)), max(1, round(size.height() * side / longest)))


def inspect_image(data):
    """Validate an image by content; return format, oriented size and a JPEG thumbnail."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QImageReader
    buffer = QBuffer()
    buffer.setData(QByteArray(bytes(data)))
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer)
    fmt = bytes(reader.format()).decode('ascii', 'ignore').lower()
    fmt = {'jpg': 'jpeg', 'jfif': 'jpeg'}.get(fmt, fmt)
    if fmt not in IMAGE_FORMATS:
        raise ValueError(tr('Desteklenen resimler: PNG, JPEG, WebP, BMP, GIF ve SVG.'))
    size = reader.size()
    if not size.isValid() or (fmt != 'svg' and size.width()*size.height() > MAX_IMAGE_PIXELS):   # a vector image has no pixels of its own
        raise ValueError(tr('Resim boyutları geçersiz veya 40 megapiksel sınırını aşıyor.'))
    reader.setAutoTransform(True)
    if fmt == 'svg':
        reader.setScaledSize(svg_size(size, 1024))   # a sharp thumbnail even from a small drawing size
    image = reader.read()
    if image.isNull():
        raise ValueError(tr('Resim okunamadı; dosya bozuk olabilir.'))
    if fmt == 'svg':
        return dict(format=fmt, width=size.width(), height=size.height(), thumbnail=make_thumbnail(image))
    return dict(format=fmt, width=image.width(), height=image.height(), thumbnail=make_thumbnail(image))


def replace_file(source, target, attempts=6):
    """os.replace, retried for a moment: antivirus, the search indexer or a sync client can hold a file briefly."""
    for attempt in range(attempts):
        try:
            return os.replace(source, target)
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.05 * (attempt + 1))


def _check_signature(ext, data):
    head = data[:8192]
    if ext == 'pdf':
        ok = b'%PDF-' in data[:1024]
    elif ext in ('docx', 'xlsx', 'pptx'):
        ok = data.startswith((b'PK\x03\x04', OLE_SIGNATURE))   # password-protected Office files are OLE containers
    elif ext == 'ppt':
        ok = data.startswith(OLE_SIGNATURE)   # PowerPoint 97–2003 presentations are always OLE containers
    elif ext in ('step', 'stp'):
        ok = data.lstrip(b'\xef\xbb\xbf \t\r\n').startswith(b'ISO-10303-21')   # the STEP exchange-file header
    elif ext in KICAD_HEADS:
        ok = data.lstrip(b'\xef\xbb\xbf \t\r\n').startswith(KICAD_HEADS[ext])
    elif ext in ARCHIVE_HEADS:
        ok = data.startswith(ARCHIVE_HEADS[ext])
    elif ext in ('doc', 'xls'):
        # binary Office (OLE), RTF, or the HTML/MHTML files that web apps save with these extensions
        text = data.lstrip(b'\xef\xbb\xbf \t\r\n')
        ok = data.startswith(OLE_SIGNATURE) or text.startswith(b'<') or text[:13].lower() == b'mime-version:' or (ext == 'doc' and data.startswith(b'{\\rtf'))
    else:
        ok = data.startswith((b'\xff\xfe', b'\xfe\xff')) or b'\x00' not in head
    if not ok:
        raise ValueError(tr('Dosya içeriği .{ext} türüyle uyuşmuyor; dosya bozuk veya yanlış uzantılı olabilir.', ext=ext))


def inspect_file(name, data):
    """Validate a new attachment and describe it; no disk access."""
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ValueError(tr('Boş dosya eklenemez.'))
    data = bytes(data)
    if len(data) > MAX_ATTACHMENT_BYTES:
        raise ValueError(tr('Her dosya en fazla {limit} MB olabilir.', limit=MAX_ATTACHMENT_MB))
    name = clean_name(name)
    ext = extension(name)
    info = dict(name=name, size=len(data), sha256=hashlib.sha256(data).hexdigest(), width=None, height=None, thumbnail=None)
    if ext in IMAGE_EXTENSIONS:
        info.update(kind='Resim', **inspect_image(data))
    elif ext in FILE_TYPES:
        _check_signature(ext, data)
        info.update(kind='Dosya', format=ext)
    else:
        try:
            image = inspect_image(data)
        except ValueError:
            raise ValueError(tr('Desteklenmeyen dosya türü: {name}\nEklenebilen türler: {types}.', name=name, types=tr(ALLOWED_DESCRIPTION))) from None
        info.update(kind='Resim', name=f"{name}.{'jpg' if image['format']=='jpeg' else image['format']}", **image)
    return info


def decode_text(data):
    if data.startswith(b'\xef\xbb\xbf'):
        return data[3:].decode('utf-8', 'replace')
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        return data.decode('utf-16', 'replace')
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError as exc:
        if exc.start >= len(data) - 3 and exc.reason == 'unexpected end of data':
            return data[:exc.start].decode('utf-8')   # cut inside a character (the viewer shows only the first 5 MB)
        return data.decode('cp1254', 'replace')


def _remove_tree(path):
    def retry(func, target, exc):
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except OSError:
            pass   # still open (e.g. in Word): leave this one and carry on with the rest
    try:
        shutil.rmtree(path, onexc=retry)
    except OSError:
        pass


class RecordMissing(ValueError):
    """The record is not at the position the vault expects (moved by compaction, or gone)."""

    def __init__(self):
        super().__init__(tr(MISSING))


def scan_pack(stream, total):
    """Index the records of a pack: ({file_id: (offset, length)}, end of the last complete record)."""
    stream.seek(0)
    if total < len(PACK_HEADER) or stream.read(len(PACK_HEADER)) != PACK_HEADER:
        return {}, 0
    index, pos = {}, len(PACK_HEADER)
    while pos + LENGTH.size <= total:
        stream.seek(pos)
        (length,) = LENGTH.unpack(stream.read(LENGTH.size))
        start = pos + LENGTH.size
        if not OVERHEAD <= length <= MAX_ATTACHMENT_BYTES + OVERHEAD or start + length > total:
            break
        head = stream.read(HEADER_LEN)
        if not head.startswith(MAGIC_ATT):
            break
        index[head[len(MAGIC_ATT):].hex()] = (start, length)
        pos = start + length
    return index, pos


def iter_pack(stream):
    """Read a pack front to back, for streams that cannot seek cheaply (ZIP members): yields (file_id, raw)."""
    if stream.read(len(PACK_HEADER)) != PACK_HEADER:
        return
    while True:
        prefix = stream.read(LENGTH.size)
        if len(prefix) < LENGTH.size:
            return
        (length,) = LENGTH.unpack(prefix)
        if not OVERHEAD <= length <= MAX_ATTACHMENT_BYTES + OVERHEAD:
            return
        raw = stream.read(length)
        if len(raw) < length or not raw.startswith(MAGIC_ATT):
            return
        yield raw[len(MAGIC_ATT):HEADER_LEN].hex(), raw


class Staging:
    """Records appended to the pack during one vault transaction; cut off again if the transaction fails."""

    def __init__(self, store):
        self.store = store
        self.start = None
        self.placed = {}    # file_id -> (offset, length) of a record already in this pack
        self.sources = {}   # file_id -> callable returning a raw record to copy into the pack

    def append(self, raw):
        if self.start is None:
            self.start = self.store.size()
        return self.store.append(raw)

    def write(self, data):
        file_id, key = new_identity()
        offset, length = self.append(encrypt_attachment(file_id, key, data))
        return file_id, key, offset, length

    def remove(self, file_id):
        """Nothing to do now: without its key (deleted from the vault) the record is unreadable; compaction drops it."""

    def place(self, file_id):
        """Pack position for a record that has none yet (migration, restore); None when it cannot be found."""
        if file_id in self.placed:
            return self.placed[file_id]
        if file_id in self.sources:
            raw = self.sources[file_id]()
        else:
            raw = self.store.legacy.read(file_id)
        if not raw or not raw.startswith(_header(file_id)):
            return None
        self.placed[file_id] = self.append(raw)
        return self.placed[file_id]

    def rollback(self):
        if self.start is not None:
            self.store.truncate(self.start)


class LegacyFiles:
    """The schema-4 layout, one data/attachments/<file_id>.bin per attachment. Only read for migration and old backups."""

    def __init__(self, root):
        self.root = Path(root)

    def path(self, file_id):
        _header(file_id)
        return self.root / f'{file_id}.bin'

    def read(self, file_id):
        try:
            return self.path(file_id).read_bytes()
        except OSError:
            return None

    def ids(self):
        if not self.root.is_dir():
            return set()
        return {p.name[:32] for p in self.root.iterdir() if STORED_NAME.match(p.name) and p.is_file()}

    def remove(self, file_ids):
        for file_id in file_ids:
            try:
                self.path(file_id).unlink()
            except OSError:
                pass
        if self.root.is_dir():
            for leftover in self.root.glob('.encrypted-*'):
                try:
                    leftover.unlink()
                except OSError:
                    pass
            try:
                self.root.rmdir()   # only succeeds once the folder is empty
            except OSError:
                pass


class PackStore:
    """All attachments of one vault in a single file: PACK_HEADER, then records of
    8-byte little-endian length + encrypted attachment record (MAGIC_ATT + file_id + nonce + AES-GCM).
    Records are only appended; the vault keeps each record's offset and length. Space of removed
    records is reclaimed by compact()."""

    def __init__(self, path, legacy_root):
        self.path = Path(path)
        self.legacy = LegacyFiles(legacy_root)

    @property
    def tmp_path(self):
        return self.path.with_name(self.path.name + '.tmp')

    def size(self):
        try:
            return self.path.stat().st_size
        except OSError:
            return 0

    def append(self, raw):
        if self.size() < len(PACK_HEADER):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, 'wb') as stream:
                stream.write(PACK_HEADER)
                stream.flush()
                os.fsync(stream.fileno())
        with open(self.path, 'r+b') as stream:
            stream.seek(0, os.SEEK_END)
            start = stream.tell() + LENGTH.size
            stream.write(LENGTH.pack(len(raw)))
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        return start, len(raw)

    def truncate(self, size):
        """Cut the pack back to `size` bytes; a pack without records is removed."""
        if size <= len(PACK_HEADER):
            self.remove()
        elif self.size() > size:
            with open(self.path, 'r+b') as stream:
                stream.truncate(size)
                stream.flush()
                os.fsync(stream.fileno())

    def remove(self):
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass

    def has(self, file_id, offset, length):
        """Cheap check that the record header is where the vault says it is."""
        if offset is None or length is None or offset < len(PACK_HEADER) + LENGTH.size:
            return False
        try:
            with open(self.path, 'rb') as stream:
                total = os.fstat(stream.fileno()).st_size
                stream.seek(offset)
                head = stream.read(HEADER_LEN)
        except OSError:
            return False
        return offset + length <= total and head == _header(file_id)

    def read_raw(self, file_id, offset, length):
        if offset is None or length is None:
            raise RecordMissing()
        try:
            with open(self.path, 'rb') as stream:
                stream.seek(offset)
                raw = stream.read(length)
        except OSError:
            raise RecordMissing() from None
        if len(raw) != length or not raw.startswith(_header(file_id)):
            raise RecordMissing()
        return raw

    def read(self, file_id, key, offset, length, size=None, sha256=None):
        return check_content(decrypt_attachment(file_id, key, self.read_raw(file_id, offset, length)), size, sha256)

    def index(self):
        try:
            with open(self.path, 'rb') as stream:
                return scan_pack(stream, os.fstat(stream.fileno()).st_size)
        except OSError:
            return {}, 0

    def compact(self, live):
        """Rewrite the pack with only the `live` records [(file_id, offset, length)]; return their new positions.
        The new file replaces the old one atomically; if the vault is not updated afterwards (crash), the
        records are found again by scanning (Service.collect_garbage)."""
        if not live:
            self.remove()
            return {}
        mapping = {}
        try:
            self._write_compacted(live, mapping)
            replace_file(self.tmp_path, self.path)
        except BaseException:
            self.discard_tmp()
            raise
        return mapping

    def _write_compacted(self, live, mapping):
        with open(self.path, 'rb') as source, open(self.tmp_path, 'wb') as target:
            target.write(PACK_HEADER)
            position = len(PACK_HEADER)
            for file_id, offset, length in live:
                source.seek(offset)
                raw = source.read(length)
                if len(raw) != length or not raw.startswith(_header(file_id)):
                    continue
                target.write(LENGTH.pack(length))
                target.write(raw)
                mapping[file_id] = (position + LENGTH.size, length)
                position += LENGTH.size + length
            target.flush()
            os.fsync(target.fileno())

    def discard_tmp(self):
        try:
            self.tmp_path.unlink()
        except FileNotFoundError:
            pass

    @contextmanager
    def staging(self):
        stage = Staging(self)
        try:
            yield stage
        except BaseException:
            stage.rollback()
            raise


class OpenCopies:
    """Read-only plaintext copies handed to external programs; removed on lock/exit."""

    def __init__(self):
        self.root = None

    def open(self, name, data):
        if self.root is None or not self.root.is_dir():
            self.root = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
        folder = self.root / secrets.token_hex(4)
        folder.mkdir()
        path = folder / safe_filename(name)
        with open(path, 'xb') as stream:
            stream.write(data)
        os.chmod(path, stat.S_IREAD)
        return path

    def cleanup(self):
        if self.root is not None:
            _remove_tree(self.root)
            if not self.root.exists():
                self.root = None


def cleanup_stale_copies(base=None):
    """Remove copies left by earlier sessions. Call only while holding the single-instance lock."""
    for prefix in (TEMP_PREFIX, *OLD_TEMP_PREFIXES):
        for folder in Path(base or tempfile.gettempdir()).glob(prefix + '*'):
            if folder.is_dir():
                _remove_tree(folder)
