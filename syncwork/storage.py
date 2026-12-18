from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
import tempfile
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from .i18n import tr
from .attachments import MissingAttachmentsError, PackStore, clean_name, extension, inspect_file, replace_file, verify_record

MAGIC = b"WORKCAL\x01"
BUNDLE_VAULT = 'vault.wcal'
BUNDLE_PACK = 'attachments.bin'


def write_bundle(target, vault_bytes, add_members=None):
    """Atomically write a .wcalbak backup: a stored ZIP with vault.wcal; `add_members(zip)` adds attachment data."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.backup-', dir=target.parent)
    try:
        with os.fdopen(fd, 'w+b') as stream:
            with zipfile.ZipFile(stream, 'w', zipfile.ZIP_STORED, allowZip64=True) as bundle:
                bundle.writestr(BUNDLE_VAULT, vault_bytes)
                if add_members:
                    add_members(bundle)
            stream.flush()
            os.fsync(stream.fileno())
        replace_file(name, target)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def derive_key(password: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode("utf-8"))


def validate_password(password: str):
    if len(password) < 6:
        raise ValueError(tr("Parola en az 6 karakter olmalıdır."))


def atomic_write(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".encrypted-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        replace_file(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def remove_leftovers(folder):
    """Delete temporary files that a crash between writing and renaming left behind (.encrypted-*, .backup-*).
    Call only while holding the single-instance lock, so no other process is writing them."""
    removed = 0
    for pattern in ('.encrypted-*', '.backup-*'):
        for leftover in Path(folder).glob(pattern):
            try:
                if leftover.is_file():
                    leftover.unlink()
                    removed += 1
            except OSError:
                pass
    return removed


class Vault:
    """SQLite lives only in memory; persistent snapshots are authenticated ciphertext.

    The caller must hold an exclusive process lock for the lifetime of this object.
    No plaintext database, journal or temporary SQLite file is created.
    """

    def __init__(self, path: Path, password: str, create=False):
        self.path = Path(path)
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        try:
            if create:
                if self.path.exists():
                    raise ValueError(tr("Veritabanı zaten var; yeni parola ile üzerine yazılamaz."))
                validate_password(password)
                self.set_aside_old_attachments()
                self.salt = os.urandom(16)
                self.key = derive_key(password, self.salt)
                self.conn.execute("CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                self.conn.execute("INSERT INTO metadata VALUES ('format', '1')")
                self.conn.commit()
                self.persist()
            else:
                raw = self.path.read_bytes()
                data, self.key = self._open(raw, password)   # scrypt is slow on purpose: derive the key once
                self.conn.deserialize(data)
                self.salt = raw[len(MAGIC):len(MAGIC)+16]
                if self.conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError(tr("Veritabanı bütünlük denetimi başarısız."))
            self.configure()
        except Exception:
            self.conn.close()
            raise

    def configure(self):
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA temp_store=MEMORY")
        self.conn.execute("PRAGMA journal_mode=MEMORY")

    def set_aside_old_attachments(self):
        """A new vault must not treat the attachments of a vault that is no longer there (moved, renamed or lost)
        as its own garbage, which the startup clean-up would delete: move them aside, unchanged."""
        store = self.attachment_store
        moment = time.strftime('%Y%m%d-%H%M%S')
        for old in (store.path, store.legacy.root):
            if old.exists():
                old.rename(old.with_name(f'{old.name}.orphan-{moment}'))

    @staticmethod
    def _open(raw: bytes, password: str):
        """Decrypt a vault file; return (plaintext, key)."""
        if not raw.startswith(MAGIC) or len(raw) < len(MAGIC)+44:
            raise ValueError(tr("Geçerli bir şifreli SyncWork dosyası değil."))
        header = raw[:len(MAGIC)+16]
        nonce = raw[len(header):len(header)+12]
        key = derive_key(password, header[len(MAGIC):])
        try:
            return AESGCM(key).decrypt(nonce, raw[len(header)+12:], header), key
        except InvalidTag as exc:
            raise ValueError(tr("Parola yanlış veya dosya hasarlı.")) from exc

    @staticmethod
    def decrypt(raw: bytes, password: str) -> bytes:
        return Vault._open(raw, password)[0]

    def encrypted(self):
        header = MAGIC + self.salt
        nonce = os.urandom(12)
        return header + nonce + AESGCM(self.key).encrypt(nonce, self.conn.serialize(), header)

    def persist(self):
        atomic_write(self.path, self.encrypted())

    @contextmanager
    def transaction(self):
        if getattr(self, 'depth', 0):   # inside another one (several records changed together): that one saves or undoes it all
            self.depth += 1
            try:
                yield self.conn
            finally:
                self.depth -= 1
            return
        before = self.conn.serialize()
        self.depth = 1
        try:
            yield self.conn
            self.conn.commit()
            self.persist()
        except Exception:
            self.conn.rollback()
            self.conn.deserialize(before)
            self.configure()
            raise
        finally:
            self.depth = 0

    def change_password(self, old: str, new: str):
        validate_password(new)
        if not hmac.compare_digest(derive_key(old, self.salt), self.key):
            raise ValueError(tr("Mevcut parola yanlış."))
        old_salt, old_key = self.salt, self.key
        try:
            self.salt = os.urandom(16)
            self.key = derive_key(new, self.salt)
            self.persist()
        except Exception:
            self.salt, self.key = old_salt, old_key
            raise

    def backup(self, target):
        target = Path(target)
        if target.resolve() == self.path.resolve():
            raise ValueError(tr("Yedek dosyası etkin veritabanından farklı olmalı."))
        atomic_write(target, self.encrypted())

    @property
    def attachment_store(self):
        """All attachments of this vault live in one file next to it: <name>.attachments.bin."""
        return PackStore(self.path.with_name(self.path.stem + ".attachments.bin"), self.path.parent / "attachments")

    def restore(self, source, password):
        """Restore a single-file .wcal backup; its attachment data must already be on this computer."""
        data = self.decrypt(Path(source).read_bytes(), password)
        refs = inspect_snapshot(data)
        store = self.attachment_store
        index, _ = store.index()
        placed, sources, missing = {}, {}, 0
        for ref in refs:
            file_id = ref['file_id']
            if file_id in index and verify_record(ref, store.read_raw(file_id, *index[file_id])):
                placed[file_id] = index[file_id]
            elif verify_record(ref, store.legacy.read(file_id) or b''):
                sources[file_id] = lambda file_id=file_id: store.legacy.read(file_id)
            else:
                missing += 1
        if missing:
            raise MissingAttachmentsError(missing)
        self.restore_plain(data, prepare=lambda stage: (stage.placed.update(placed), stage.sources.update(sources)))

    def restore_plain(self, data, prepare=None):
        """Replace the open database with a validated plaintext snapshot and persist it.
        Attachment positions in the snapshot belong to another pack, so every record is placed anew:
        `prepare(stage)` fills stage.placed / stage.sources (or appends records) before migration."""
        before = self.conn.serialize()
        try:
            with self.attachment_store.staging() as stage:
                if prepare:
                    prepare(stage)
                self.conn.deserialize(data)
                self.configure()
                if has_column(self.conn, 'attachments', 'pack_offset'):
                    self.conn.execute("UPDATE attachments SET pack_offset=NULL, pack_length=NULL")
                migrate(self.conn, stage)
                # Restored credentials and old sync baselines must never start
                # uploading automatically. The user explicitly re-enables sync.
                self.conn.execute("INSERT OR REPLACE INTO settings VALUES ('google_sync_enabled','0')")
                self.conn.commit()
                self.conn.execute("VACUUM")
                self.persist()
        except Exception:
            self.conn.deserialize(before)
            self.configure()
            raise

    def close(self):
        self.conn.close()
        self.key = b""


SCHEMA = """
CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1, folder TEXT NOT NULL DEFAULT '', start_date TEXT NOT NULL DEFAULT '', end_date TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS people(id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL DEFAULT '', company TEXT NOT NULL DEFAULT '', role TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS meetings(id INTEGER PRIMARY KEY, title TEXT NOT NULL, project_id INTEGER REFERENCES projects(id), meeting_date TEXT NOT NULL, meeting_time TEXT NOT NULL DEFAULT '', location TEXT NOT NULL DEFAULT '', agenda TEXT NOT NULL DEFAULT '', meeting_notes TEXT NOT NULL DEFAULT '', todos TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS meeting_people(meeting_id INTEGER REFERENCES meetings(id) ON DELETE CASCADE, person_id INTEGER REFERENCES people(id), PRIMARY KEY(meeting_id,person_id));
CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY, meeting_id INTEGER REFERENCES meetings(id) ON DELETE CASCADE, project_id INTEGER REFERENCES projects(id), body TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'Bilgi notu');
CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY, title TEXT NOT NULL, project_id INTEGER REFERENCES projects(id), kind TEXT NOT NULL DEFAULT 'Benim işim', person_id INTEGER REFERENCES people(id), status TEXT NOT NULL DEFAULT 'Yapılacak', priority TEXT NOT NULL DEFAULT 'Normal', due_at TEXT, planned_at TEXT, followup_at TEXT, description TEXT NOT NULL DEFAULT '', meeting_id INTEGER REFERENCES meetings(id), note_id INTEGER UNIQUE REFERENCES notes(id), pinned INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, completed_at TEXT, resolution TEXT NOT NULL DEFAULT '', area TEXT NOT NULL DEFAULT '', progress INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS imports(source TEXT NOT NULL, entity TEXT NOT NULL, old_id INTEGER NOT NULL, new_id INTEGER NOT NULL, PRIMARY KEY(source,entity,old_id));
CREATE INDEX IF NOT EXISTS tasks_due ON tasks(due_at);
CREATE INDEX IF NOT EXISTS tasks_project ON tasks(project_id);
CREATE TABLE IF NOT EXISTS task_projects(task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE, project_id INTEGER NOT NULL REFERENCES projects(id), PRIMARY KEY(task_id,project_id));
CREATE INDEX IF NOT EXISTS task_projects_project ON task_projects(project_id);
CREATE TABLE IF NOT EXISTS meeting_projects(meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE, project_id INTEGER NOT NULL REFERENCES projects(id), PRIMARY KEY(meeting_id,project_id));
CREATE INDEX IF NOT EXISTS meeting_projects_project ON meeting_projects(project_id);
CREATE TABLE IF NOT EXISTS note_projects(note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE, project_id INTEGER NOT NULL REFERENCES projects(id), PRIMARY KEY(note_id,project_id));
CREATE INDEX IF NOT EXISTS note_projects_project ON note_projects(project_id);
CREATE TABLE IF NOT EXISTS attachments(id INTEGER PRIMARY KEY, file_id TEXT NOT NULL UNIQUE CHECK(length(file_id)=32 AND file_id NOT GLOB '*[^0-9a-f]*'), file_key BLOB NOT NULL CHECK(length(file_key)=32), task_id INTEGER REFERENCES tasks(id) ON DELETE CASCADE, meeting_id INTEGER REFERENCES meetings(id) ON DELETE CASCADE, project_id INTEGER REFERENCES projects(id), note_id INTEGER REFERENCES notes(id) ON DELETE CASCADE, kind TEXT NOT NULL CHECK(kind IN ('Resim','Dosya')), name TEXT NOT NULL, format TEXT NOT NULL DEFAULT '', size INTEGER NOT NULL CHECK(size>=0), sha256 TEXT NOT NULL CHECK(length(sha256)=64), width INTEGER, height INTEGER, thumbnail BLOB, created_at TEXT NOT NULL, pack_offset INTEGER, pack_length INTEGER, views_of INTEGER REFERENCES attachments(id) ON DELETE CASCADE, description TEXT NOT NULL DEFAULT '', CHECK((task_id IS NOT NULL)+(meeting_id IS NOT NULL)+(project_id IS NOT NULL)+(note_id IS NOT NULL)=1));
CREATE INDEX IF NOT EXISTS attachments_task ON attachments(task_id);
CREATE INDEX IF NOT EXISTS attachments_meeting ON attachments(meeting_id);
CREATE INDEX IF NOT EXISTS attachments_project ON attachments(project_id);
CREATE TABLE IF NOT EXISTS google_links(account TEXT NOT NULL, calendar_id TEXT NOT NULL, event_id TEXT NOT NULL, meeting_id INTEGER UNIQUE REFERENCES meetings(id) ON DELETE SET NULL, origin TEXT NOT NULL, baseline TEXT NOT NULL DEFAULT '', conflict TEXT NOT NULL DEFAULT '', PRIMARY KEY(account,calendar_id,event_id));
CREATE TABLE IF NOT EXISTS change_log(id INTEGER PRIMARY KEY, at TEXT NOT NULL, action TEXT NOT NULL, kind TEXT NOT NULL, record_id INTEGER, title TEXT NOT NULL DEFAULT '', changes TEXT NOT NULL DEFAULT '[]', projects TEXT NOT NULL DEFAULT '', people TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS change_log_at ON change_log(at);
"""
SCHEMA_VERSION = '17'
SUPPORTED_VERSIONS = tuple(str(n) for n in range(1, 18))
ATTACHMENT_OWNERS = ('task_id', 'meeting_id', 'project_id', 'note_id')
ATTACHMENTS_TABLE = next(s for s in SCHEMA.split(';') if 'TABLE IF NOT EXISTS attachments(' in s)
ATTACHMENT_INDEXES = ('attachments_task ON attachments(task_id)', 'attachments_meeting ON attachments(meeting_id)',
                      'attachments_project ON attachments(project_id)', 'attachments_note ON attachments(note_id)',
                      'attachments_views ON attachments(views_of)')


def has_table(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def has_column(conn, table, column):
    return has_table(conn, table) and any(row[1] == column for row in conn.execute(f"PRAGMA table_info({table})"))


def inspect_snapshot(data):
    """Validate a decrypted backup database; return the attachment files it references."""
    candidate = sqlite3.connect(":memory:")
    try:
        candidate.deserialize(data)
        if candidate.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError(tr("Yedek hasarlı."))
        row = candidate.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()
        version = row[0] if row else None
        if version not in SUPPORTED_VERSIONS:
            raise ValueError(tr("Yedek sürümü uyumlu değil."))
        required = {'projects', 'people', 'tasks', 'meetings', 'notes', 'meeting_people', 'settings', 'imports'}
        if version != '1':
            required.add('task_projects')
        if version == '3':
            required.add('task_images')
        if int(version) >= 4:
            required.add('attachments')
        if int(version) >= 6:
            required.add('meeting_projects')
        if int(version) >= 7:
            required.add('note_projects')
        if int(version) >= 12:
            required.add('google_links')
        if int(version) >= 14:
            required.add('change_log')
        tables = {r[0] for r in candidate.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not required <= tables or candidate.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError(tr("Yedek yapısı veya bağlantıları geçersiz."))
        if int(version) < 4:
            return []
        return [dict(file_id=r[0], file_key=r[1], size=r[2], sha256=r[3]) for r in candidate.execute("SELECT file_id,file_key,size,sha256 FROM attachments")]
    finally:
        candidate.close()


def insert_attachment(conn, owner, owner_id, info, file_id, key, created_at):
    if owner not in ATTACHMENT_OWNERS:
        raise ValueError(tr("Geçersiz ek sahibi."))
    values = [file_id, key, owner_id] + [info.get(k) for k in ('kind', 'name', 'format', 'size', 'sha256', 'width', 'height', 'thumbnail', 'pack_offset', 'pack_length')] + [created_at, info.get('description') or '']
    return conn.execute(f"INSERT INTO attachments(file_id,file_key,{owner},kind,name,format,size,sha256,width,height,thumbnail,pack_offset,pack_length,created_at,description) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", values).lastrowid


def move_task_images(conn, stage):
    """Schema 3 → 5: move image BLOBs out of the vault into the encrypted attachment pack."""
    for ident, task_id, name, data, created_at in conn.execute("SELECT id,task_id,name,data,created_at FROM task_images ORDER BY id").fetchall():
        data = bytes(data)
        try:
            info = inspect_file(name, data)
        except ValueError:
            info = dict(kind='Dosya', name=clean_name(name, f'resim-{ident}'), format=extension(name), size=len(data), sha256=hashlib.sha256(data).hexdigest())
        file_id, key, info['pack_offset'], info['pack_length'] = stage.write(data)
        insert_attachment(conn, 'task_id', task_id, info, file_id, key, created_at)
    conn.execute("DROP TABLE task_images")


def place_attachments(conn, stage):
    """Schema 4 → 5 and restores: give every attachment without a pack position one, copying its record
    into the pack (from the old per-file layout or a backup). Records that cannot be found stay unplaced
    and are shown as missing."""
    if stage is None:
        return
    for ident, file_id in conn.execute("SELECT id,file_id FROM attachments WHERE pack_offset IS NULL").fetchall():
        position = stage.place(file_id)
        if position:
            conn.execute("UPDATE attachments SET pack_offset=?, pack_length=? WHERE id=?", (*position, ident))


def seed_change_log(conn):
    """Start the change log (schema 14) from the dates the records carry: when tasks and meetings were added, tasks
    were completed and files were attached; marked with the source 'Önceki kayıtlar'. It only adds rows to the new
    table, so no backup is taken."""
    def at(value):
        return str(value or '').replace(' ', 'T')[:19]
    def ids(sql, ident):
        values = sorted({r[0] for r in conn.execute(sql, (ident,)) if r[0] is not None})
        return ','+','.join(map(str, values))+',' if values else ''
    task_projects = lambda ident: ids('SELECT project_id FROM task_projects WHERE task_id=?', ident)
    meeting_projects = lambda ident: ids('SELECT project_id FROM meeting_projects WHERE meeting_id=?', ident)
    participants = lambda ident: ids('SELECT person_id FROM meeting_people WHERE meeting_id=?', ident)
    entries = []
    for ident, title, person, created, completed in conn.execute('SELECT id,title,person_id,created_at,completed_at FROM tasks'):
        people = f',{person},' if person else ''
        entries.append((at(created), 'Eklendi', 'İş', ident, title, '[]', task_projects(ident), people))
        if completed:
            entries.append((at(completed), 'Güncellendi', 'İş', ident, title, json.dumps([{'f': 'status', 'n': 'Tamamlandı'}], ensure_ascii=False), task_projects(ident), people))
    for ident, title, created in conn.execute('SELECT id,title,created_at FROM meetings'):
        entries.append((at(created), 'Eklendi', 'Toplantı', ident, title, '[]', meeting_projects(ident), participants(ident)))
    for name, created, task, meeting, project in conn.execute('SELECT name,created_at,task_id,meeting_id,project_id FROM attachments WHERE views_of IS NULL'):
        changes = json.dumps([{'f': 'attachments', 'add': [name]}], ensure_ascii=False)
        if task is not None:
            row = conn.execute('SELECT title,person_id FROM tasks WHERE id=?', (task,)).fetchone()
            entries.append((at(created), 'Güncellendi', 'İş', task, row[0], changes, task_projects(task), f',{row[1]},' if row[1] else ''))
        elif meeting is not None:
            row = conn.execute('SELECT title FROM meetings WHERE id=?', (meeting,)).fetchone()
            entries.append((at(created), 'Güncellendi', 'Toplantı', meeting, row[0], changes, meeting_projects(meeting), participants(meeting)))
        else:
            row = conn.execute('SELECT name FROM projects WHERE id=?', (project,)).fetchone()
            entries.append((at(created), 'Güncellendi', 'Proje', project, row[0], changes, f',{project},', ''))
    conn.executemany("INSERT INTO change_log(at,action,kind,record_id,title,changes,projects,people,source) VALUES (?,?,?,?,?,?,?,?,'Önceki kayıtlar')",
                     sorted(e for e in entries if e[0]))


def rebuild_attachments(conn):
    """Schema 16: info notes can own attachments (note_id). SQLite cannot change the table's CHECK (exactly one owner),
    so the table is built again with the same rows: set aside, created anew, copied, dropped. A different row count or
    a broken link stops the migration, and then nothing is saved."""
    columns = ','.join(r[1] for r in conn.execute('PRAGMA table_info(attachments)'))
    conn.execute('ALTER TABLE attachments RENAME TO attachments_old')   # its indexes go with it and are dropped with it
    conn.execute(ATTACHMENTS_TABLE)
    conn.execute(f'INSERT INTO attachments({columns}) SELECT {columns} FROM attachments_old')
    copied, old = (conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] for table in ('attachments', 'attachments_old'))
    if copied != old or conn.execute('PRAGMA foreign_key_check(attachments)').fetchone():
        raise RuntimeError(tr('Ek kayıtları yeni yapıya aktarılamadı.'))
    conn.execute('DROP TABLE attachments_old')


def migrate(conn, stage=None):
    existing = conn.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()
    if existing and existing[0] not in SUPPORTED_VERSIONS:
        raise ValueError(tr("Bu veritabanı sürümü desteklenmiyor."))
    for statement in SCHEMA.split(';'):
        if statement.strip():
            conn.execute(statement)
    if not existing or existing[0]=='1':
        conn.execute('INSERT OR IGNORE INTO task_projects(task_id,project_id) SELECT id,project_id FROM tasks WHERE project_id IS NOT NULL')
    if not existing or int(existing[0]) < 6:
        # schema 6: a meeting can belong to several projects; meetings.project_id stays as the first one
        conn.execute('INSERT OR IGNORE INTO meeting_projects(meeting_id,project_id) SELECT id,project_id FROM meetings WHERE project_id IS NOT NULL')
    if not existing or int(existing[0]) < 7:
        # schema 7: an info note can belong to several projects; notes.project_id stays as the first one
        conn.execute('INSERT OR IGNORE INTO note_projects(note_id,project_id) SELECT id,project_id FROM notes WHERE project_id IS NOT NULL')
    for column in ('pack_offset', 'pack_length'):
        if not has_column(conn, 'attachments', column):
            conn.execute(f"ALTER TABLE attachments ADD COLUMN {column} INTEGER")
    if not has_column(conn, 'attachments', 'views_of'):
        # schema 9: hidden records with the 3D view pictures of a STEP attachment; only adds an empty column
        conn.execute("ALTER TABLE attachments ADD COLUMN views_of INTEGER REFERENCES attachments(id) ON DELETE CASCADE")
    if not has_column(conn, 'attachments', 'description'):
        # schema 11: a note the user writes about an attachment; only adds an empty column, so no backup is taken
        conn.execute("ALTER TABLE attachments ADD COLUMN description TEXT NOT NULL DEFAULT ''")
    if not has_column(conn, 'attachments', 'note_id'):
        rebuild_attachments(conn)   # schema 16: attachments of info notes; initialize() backs the vault up first
    for index in ATTACHMENT_INDEXES:   # here, not in SCHEMA: older tables lack some of the columns when SCHEMA runs
        conn.execute(f'CREATE INDEX IF NOT EXISTS {index}')
    if not has_column(conn, 'tasks', 'area'):
        # schema 10: the area a task belongs to (Elektronik, Mekanik, …); '' for tasks saved before
        conn.execute("ALTER TABLE tasks ADD COLUMN area TEXT NOT NULL DEFAULT ''")
    if not has_column(conn, 'tasks', 'resolution'):
        # schema 8: how a completed task was resolved; only adds an empty column, so no backup is taken
        conn.execute("ALTER TABLE tasks ADD COLUMN resolution TEXT NOT NULL DEFAULT ''")
    if not has_column(conn, 'tasks', 'progress'):
        # schema 15: how far an in-progress task is done (0–100 %); only adds a column of zeros, so no backup is taken
        conn.execute("ALTER TABLE tasks ADD COLUMN progress INTEGER NOT NULL DEFAULT 0")
    if not has_column(conn, 'projects', 'folder'):
        # schema 13: the folder where a project's files live; only adds an empty column, so no backup is taken
        conn.execute("ALTER TABLE projects ADD COLUMN folder TEXT NOT NULL DEFAULT ''")
    for name in ('start_date', 'end_date'):
        if not has_column(conn, 'projects', name):
            # schema 17: when a project starts and ends ('' when not set); only adds empty columns, so no backup is taken
            conn.execute(f"ALTER TABLE projects ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
    for name, definition in [('end_at', "TEXT NOT NULL DEFAULT ''"), ('all_day', 'INTEGER NOT NULL DEFAULT 0'), ('calendar_cancelled', 'INTEGER NOT NULL DEFAULT 0')]:
        if not has_column(conn, 'meetings', name):
            conn.execute(f'ALTER TABLE meetings ADD COLUMN {name} {definition}')
    if existing and int(existing[0]) < 14:
        seed_change_log(conn)   # schema 14: the change log starts with what the records themselves tell
    if has_table(conn, 'task_images'):
        if stage is None:
            raise RuntimeError(tr("Resimleri taşımak için ek deposu gerekli."))
        move_task_images(conn, stage)
    place_attachments(conn, stage)
    conn.execute("INSERT OR REPLACE INTO metadata VALUES ('schema',?)", (SCHEMA_VERSION,))


def initialize(vault: Vault):
    existing = vault.conn.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()
    if existing and existing[0]=='1':
        backup = vault.path.with_name(vault.path.stem+'.before-multiproject.wcal')
        if not backup.exists():
            vault.backup(backup)
    if existing and existing[0] in ('1','2'):
        backup = vault.path.with_name(vault.path.stem+'.before-images.wcal')
        if not backup.exists():
            vault.backup(backup)
    images = has_table(vault.conn, 'task_images')
    if images:
        backup = vault.path.with_name(vault.path.stem+'.before-attachments.wcal')
        if not backup.exists():
            vault.backup(backup)
    if has_table(vault.conn, 'attachments') and not has_column(vault.conn, 'attachments', 'note_id'):
        # schema 16 builds the attachments table again (same rows, a new owner column): keep the vault as it was
        backup = vault.path.with_name(vault.path.stem+'.before-note-attachments.wcal')
        if not backup.exists():
            vault.backup(backup)
    store = vault.attachment_store
    per_file = bool(existing) and existing[0] == '4'
    if per_file:
        # the old layout keeps one file per attachment; back up the vault together with those files
        backup = vault.path.with_name(vault.path.stem+'.before-pack.wcalbak')
        if not backup.exists():
            ids = [r[0] for r in vault.conn.execute("SELECT file_id FROM attachments")]
            def add_files(bundle):
                for file_id in ids:
                    if store.legacy.path(file_id).is_file():
                        bundle.write(store.legacy.path(file_id), f'attachments/{file_id}.bin')
            write_bundle(backup, vault.encrypted(), add_files)
    with store.staging() as stage:
        with vault.transaction() as conn:
            migrate(conn, stage)
    if images:
        try:
            vault.conn.execute("VACUUM")
            vault.persist()
        except Exception:
            pass  # the migrated data is already saved; only the file size reduction is lost
    if per_file:
        moved = [r[0] for r in vault.conn.execute("SELECT file_id FROM attachments WHERE pack_offset IS NOT NULL")]
        store.legacy.remove(moved)
