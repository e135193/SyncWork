from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
import unicodedata
import zipfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .attachments import (FILE_TYPES, LENGTH, MAX_ATTACHMENT_BYTES, MAX_STAGED_BYTES, OVERHEAD, PACK_HEADER,
                          MissingAttachmentsError, OpenCopies, RecordMissing, extension, inspect_file, iter_pack, renamed,
                          verify_record)
from .i18n import tr
from .storage import (ATTACHMENT_OWNERS, BUNDLE_PACK, BUNDLE_VAULT, MAGIC, Vault, atomic_write, initialize,
                      insert_attachment, inspect_snapshot, write_bundle)

BUNDLE_MEMBER = re.compile(r'^attachments/([0-9a-f]{32})\.bin$')

LOCAL_TZ = timezone(timedelta(hours=3), 'Europe/Istanbul')
STATUSES = ['Yapılacak', 'Devam ediyor', 'Beklemede', 'Tamamlandı']
KINDS = ['Benim işim', 'Takip ettiğim iş']
PRIORITIES = ['Düşük', 'Normal', 'Yüksek']
AREAS = ['Elektronik', 'Mekanik', 'Yazılım', 'Proje', 'Üretim', 'Satın Alma', 'Kalite']   # a task's area; '' when not chosen


def now():
    return datetime.now(LOCAL_TZ).replace(tzinfo=None, microsecond=0)


def stamp():
    return now().isoformat(timespec='minutes')


def normalize_date(value, day_end=False):
    if not value or not str(value).strip():
        return None
    value = str(value).strip()
    try:
        if len(value) == 10:
            value += 'T23:59' if day_end else 'T09:00'
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo:
            parsed = parsed.astimezone(LOCAL_TZ).replace(tzinfo=None)
        return parsed.isoformat(timespec='minutes')
    except ValueError as exc:
        raise ValueError(tr('Tarih YYYY-AA-GG veya YYYY-AA-GG SS:DD biçiminde olmalı.')) from exc


class _Fold(dict):
    """str.translate table built on demand: each character becomes one lower-case character without accents."""
    def __missing__(self, code):
        base = unicodedata.normalize('NFD', chr(code))[0]   # â→a, ş→s, ğ→g, İ→I
        lower = base.lower()
        self[code] = value = lower if len(lower) == 1 else base
        return value


_FOLD = _Fold({ord('ı'): 'i'})


def folded(text):
    """Text for Turkish-insensitive matching: lower case, accents dropped, same length as the input."""
    return str(text or '').translate(_FOLD)


def shown_date(value):
    """'2026-12-03T09:30' → '03.12.2026 09:30' and '2026-12-03' → '03.12.2026', the way the lists show dates."""
    value = str(value or '')
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}(T\d{2}:\d{2})?', value):
        return value
    return f'{value[8:10]}.{value[5:7]}.{value[:4]}' + (' ' + value[11:] if len(value) > 10 else '')


def clock(value):
    """Normalize a meeting time ('9:30', '9.30', '09:30') to 'HH:MM'; '' stays ''."""
    value = str(value or '').strip()
    if not value:
        return ''
    try:
        return datetime.strptime(value.replace('.', ':'), '%H:%M').strftime('%H:%M')
    except ValueError as exc:
        raise ValueError(tr('Saat SS:DD biçiminde olmalı (ör. 09:30).')) from exc


def held_on(meeting, day):
    """True when the meeting takes place on `day` ('YYYY-MM-DD'): from its date through the last day its end reaches
    (an all-day end date, like any end at midnight, is exclusive). Cancelled meetings never."""
    if meeting.get('calendar_cancelled'):
        return False
    first = last = meeting['meeting_date']
    try:
        end = datetime.fromisoformat(meeting.get('end_at') or first)
        if end.hour == end.minute == 0:   # all-day ends and midnight ends belong to the day before
            end -= timedelta(days=1)
        last = max(first, end.date().isoformat())
    except (ValueError, TypeError):
        pass   # an end that cannot be read: the meeting's own day
    return first <= day <= last


XML_INVALID = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]')


def project_folder(text):
    """A project folder as stored: '' or an absolute path (C:\\… or \\\\server\\share\\…), without the quotes that
    Explorer's “Copy as path” adds. The folder need not exist now: a network drive may be offline."""
    path = str(text or '').strip().strip('"').strip()
    if path and not os.path.isabs(path):
        raise ValueError(tr('Proje klasörü tam bir yol olmalıdır (ör. C:\\Projeler\\BRA-13000).'))
    return path


# --- Change log (LOG) ---------------------------------------------------------------------------------------------------
# Every change made through the Service is written to change_log in the same transaction, so a change and its entry are
# saved together or not at all. Record types, actions, sources and the values in `changes` are stored in Turkish (like
# statuses) and translated when shown; names of people, projects and meetings are stored as they were at the time.
LOG_KINDS = {'tasks': 'İş', 'meetings': 'Toplantı', 'notes': 'Bilgi notu', 'projects': 'Proje', 'people': 'Personel'}
LOG_KIND_ORDER = ['İş', 'Toplantı', 'Bilgi notu', 'Proje', 'Personel', 'Ayar', 'Yedek']
LOG_FIELDS = {   # (field, type) compared per record type, in the order they are listed
    'tasks': [('title', 'text'), ('status', 'choice'), ('progress', 'percent'), ('priority', 'choice'), ('kind', 'choice'), ('area', 'choice'),
              ('person_id', 'text'), ('due_at', 'date'), ('planned_at', 'date'), ('followup_at', 'date'), ('pinned', 'flag'),
              ('meeting_id', 'text'), ('project_ids', 'list'), ('description', 'long'), ('resolution', 'long'), ('attachments', 'files')],
    'meetings': [('title', 'text'), ('meeting_date', 'date'), ('meeting_time', 'text'), ('end_at', 'date'), ('all_day', 'flag'),
                 ('location', 'text'), ('calendar_cancelled', 'flag'), ('project_ids', 'list'), ('participants', 'list'),
                 ('agenda', 'long'), ('meeting_notes', 'long'), ('todos', 'long'), ('attachments', 'files')],
    'notes': [('meeting_id', 'text'), ('project_ids', 'list'), ('body', 'long'), ('attachments', 'files')],
    'projects': [('name', 'text'), ('active', 'flag'), ('folder', 'text'), ('description', 'long'), ('attachments', 'files')],
    'people': [('name', 'text'), ('email', 'text'), ('company', 'text'), ('role', 'text'), ('active', 'flag')],
}
LOGGED_SETTINGS = {   # settings whose changes are logged: (type, default, section shown as the entry's title)
    'startup_alert': ('flag', '1', 'Bildirimler'), 'deadline_alert': ('flag', '1', 'Bildirimler'),
    'user_person': ('text', '', 'Kullanıcı'), 'google_sync_enabled': ('flag', '0', 'Google Takvim'),
}
LOG_TYPES = {field: kind for fields in LOG_FIELDS.values() for field, kind in fields} | \
            {key: kind for key, (kind, _, _) in LOGGED_SETTINGS.items()} | {'google_calendar': 'text', 'password': 'choice'}
LOG_LIMIT = 1000        # entries the LOG window shows at most (newest first)
LOG_SNIPPET = 160       # characters kept of a long text (notes, descriptions) in an entry


def log_snippet(text):
    """A long text as an entry keeps it: one line of at most LOG_SNIPPET characters."""
    text = ' '.join(str(text or '').split())
    return text if len(text) <= LOG_SNIPPET else text[:LOG_SNIPPET - 1] + '…'


def log_ids(values):
    """Ids as stored in change_log.projects/people: ',1,4,' (so LIKE '%,4,%' finds one), '' for none."""
    values = sorted({int(v) for v in values if v is not None})
    return ',' + ','.join(map(str, values)) + ',' if values else ''


ATTACHMENT_NOTE_MAX = 500   # characters in an attachment's description


def attachment_note(text):
    """An attachment's description as stored: one line, white space collapsed, at most ATTACHMENT_NOTE_MAX characters."""
    text = ' '.join(str(text or '').split())
    if len(text) > ATTACHMENT_NOTE_MAX:
        raise ValueError(tr('Ek açıklaması en fazla {count} karakter olabilir.', count=ATTACHMENT_NOTE_MAX))
    return text


class Service:
    def __init__(self, vault):
        self.vault = vault
        self.open_copies = OpenCopies()
        self.missing_files = set()
        initialize(vault)

    @property
    def db(self):
        return self.vault.conn

    def rows(self, sql, args=()):
        return [dict(r) for r in self.db.execute(sql, args)]

    def get(self, table, ident):
        if table not in {'projects','people','tasks','meetings','notes'}:
            raise ValueError(tr('Geçersiz kayıt türü.'))
        row = self.db.execute(f'SELECT * FROM {table} WHERE id=?', (ident,)).fetchone()
        result = dict(row) if row else None
        if result is not None and table=='tasks':
            result['project_ids'] = [r[0] for r in self.db.execute('SELECT project_id FROM task_projects WHERE task_id=? ORDER BY project_id',(ident,))]
        if result is not None and table=='meetings':
            result['project_ids'] = [r[0] for r in self.db.execute('SELECT project_id FROM meeting_projects WHERE meeting_id=? ORDER BY project_id',(ident,))]
        if result is not None and table=='notes':
            result['project_ids'] = [r[0] for r in self.db.execute('SELECT project_id FROM note_projects WHERE note_id=? ORDER BY project_id',(ident,))]
        return result

    @staticmethod
    def _project_ids(data, old):
        """Projects of a task, meeting or note being saved: `project_ids`, or a single legacy `project_id`, else unchanged."""
        if 'project_ids' in data:
            project_ids = sorted(set(data['project_ids']))
        elif 'project_id' in data:
            project_ids = [data['project_id']] if data['project_id'] is not None else []
        else:
            project_ids = (old or {}).get('project_ids', [])
        if any(not isinstance(pid,int) or isinstance(pid,bool) for pid in project_ids):
            raise ValueError(tr('Geçersiz proje seçimi.'))
        return project_ids

    def meetings(self, search='', project=None):
        """Meetings, newest first, with all their projects (project_ids, project_name one per line)."""
        rows = self.rows('SELECT * FROM meetings ORDER BY meeting_date DESC,meeting_time DESC,id DESC')
        links = {}
        for link in self.rows('SELECT mp.meeting_id,mp.project_id,p.name FROM meeting_projects mp JOIN projects p ON p.id=mp.project_id ORDER BY p.name,p.id'):
            links.setdefault(link['meeting_id'],[]).append(link)
        for row in rows:
            linked = links.get(row['id'],[])
            row['project_ids'] = [p['project_id'] for p in linked]
            row['project_name'] = '\n'.join(p['name'] for p in linked) or None
        return [r for r in rows if (not project or project in r['project_ids']) and folded(search) in folded(' '.join(str(r.get(k) or '') for k in ['title','agenda','meeting_notes','todos']))]

    def recorded_meetings(self):
        """Ids of the meetings with something recorded in SyncWork: made here (not imported from Google Calendar),
        or given notes, an agenda, participants, attachments, info notes or linked tasks."""
        return {r[0] for r in self.db.execute('''SELECT m.id FROM meetings m WHERE
            NOT EXISTS (SELECT 1 FROM google_links g WHERE g.meeting_id=m.id AND g.origin='remote')
            OR trim(m.meeting_notes)<>'' OR trim(m.agenda)<>'' OR trim(m.todos)<>''
            OR EXISTS (SELECT 1 FROM meeting_people p WHERE p.meeting_id=m.id)
            OR EXISTS (SELECT 1 FROM attachments a WHERE a.meeting_id=m.id AND a.views_of IS NULL)
            OR EXISTS (SELECT 1 FROM notes n WHERE n.meeting_id=m.id)
            OR EXISTS (SELECT 1 FROM tasks t WHERE t.meeting_id=m.id)''')}

    def notes(self, project=None, meeting=None):
        """Info notes with all their projects (project_ids, project_name one per line) and their meeting's title."""
        rows = self.rows('SELECT n.*,m.title meeting_title FROM notes n LEFT JOIN meetings m ON m.id=n.meeting_id ORDER BY n.id')
        links = {}
        for link in self.rows('SELECT np.note_id,np.project_id,p.name FROM note_projects np JOIN projects p ON p.id=np.project_id ORDER BY p.name,p.id'):
            links.setdefault(link['note_id'],[]).append(link)
        for row in rows:
            linked = links.get(row['id'],[])
            row['project_ids'] = [p['project_id'] for p in linked]
            row['project_name'] = '\n'.join(p['name'] for p in linked) or None
        return [r for r in rows if (not project or project in r['project_ids']) and (not meeting or r['meeting_id']==meeting)]

    def _save(self, table, data, ident=None):
        keys = list(data)
        if ident is not None:
            cur = self.db.execute(f"UPDATE {table} SET {','.join(k+'=?' for k in keys)} WHERE id=?", (*data.values(), ident))
            if cur.rowcount != 1:
                raise ValueError(tr('Kayıt bulunamadı.'))
            return ident
        return self.db.execute(f"INSERT INTO {table} ({','.join(keys)}) VALUES ({','.join('?' for _ in keys)})", tuple(data.values())).lastrowid

    def save_project(self, data, ident=None, attachments=None):
        """`folder` is where the project's files live (an absolute path, kept when the key is left out)."""
        name = data.get('name','').strip()
        if not name:
            raise ValueError(tr('Proje adı gerekli.'))
        values = dict(name=name, description=data.get('description',''), active=int(data.get('active',1)))
        if 'folder' in data or not ident:
            values['folder'] = project_folder(data.get('folder'))
        plan = self._attachment_plan('project_id', ident, attachments)
        before = self._snapshot('projects', ident)
        with self._attachment_transaction(plan) as stage:
            ident = self._save('projects', values, ident)
            self._write_attachments('project_id', ident, plan, stage)
            self._log_change('projects', ident, before)
            return ident

    def save_person(self, data, ident=None):
        if not data.get('name','').strip():
            raise ValueError(tr('Ad soyad gerekli.'))
        before = self._snapshot('people', ident)
        with self.vault.transaction():
            ident = self._save('people', {k: data.get(k, 1 if k=='active' else '') for k in ['name','email','company','role','active']}, ident)
            self._log_change('people', ident, before)
            return ident

    # --- Ek dosyaları -------------------------------------------------------------
    def attachments(self, task=None, meeting=None, project=None, note=None):
        owners = [(col, value) for col, value in (('task_id',task),('meeting_id',meeting),('project_id',project),('note_id',note)) if value is not None]
        if len(owners) != 1:
            raise ValueError(tr('Ekin ait olduğu kayıt belirtilmeli.'))
        column, value = owners[0]
        rows = self.rows(f'SELECT id,file_id,pack_offset,pack_length,kind,name,description,format,size,width,height,thumbnail,created_at FROM attachments WHERE {column}=? AND views_of IS NULL ORDER BY id', (value,))
        return self._mark_missing(rows)

    def project_attachments(self, project):
        """Attachments of the project itself, of its tasks, of its meetings and of its info notes."""
        rows = self.rows('''SELECT a.id,a.file_id,a.pack_offset,a.pack_length,a.kind,a.name,a.description,a.format,a.size,a.created_at,a.task_id,a.meeting_id,a.project_id,a.note_id,t.title task_title,m.title meeting_title,n.body note_body
            FROM attachments a LEFT JOIN tasks t ON t.id=a.task_id LEFT JOIN meetings m ON m.id=a.meeting_id LEFT JOIN notes n ON n.id=a.note_id
            WHERE a.views_of IS NULL AND (a.project_id=? OR a.task_id IN (SELECT task_id FROM task_projects WHERE project_id=?) OR a.meeting_id IN (SELECT meeting_id FROM meeting_projects WHERE project_id=?)
                OR a.note_id IN (SELECT note_id FROM note_projects WHERE project_id=?))
            ORDER BY a.created_at DESC,a.id DESC''', (project, project, project, project))
        return self._mark_missing(rows)

    def _mark_missing(self, rows):
        """Flag rows whose record is not in the pack; drop the internal columns (file_id, positions)."""
        store = self.vault.attachment_store
        for row in rows:
            row['missing'] = not store.has(row.pop('file_id'), row.pop('pack_offset'), row.pop('pack_length'))
        return rows

    def prepare_attachment(self, name, data):
        info = inspect_file(name, data)
        info.update(data=bytes(data), prepared=True)
        return info

    def _attachment_plan(self, owner, ident, items):
        if owner not in ATTACHMENT_OWNERS:
            raise ValueError(tr('Geçersiz ek sahibi.'))
        if items is None:
            return None
        existing = {r[0]: (r[1], r[2]) for r in self.db.execute(f'SELECT id,name,description FROM attachments WHERE {owner}=? AND views_of IS NULL', (ident,))} if ident else {}
        keep, new, rename, describe, total = [], [], {}, {}, 0
        for item in items:
            if item.get('id') is not None:
                if item['id'] not in existing or item['id'] in keep:
                    raise ValueError(tr('Ek bu kayda ait değil veya tekrar seçildi.'))
                keep.append(item['id'])
                name, note = existing[item['id']]
                if item.get('name') is not None and item['name'] != name:
                    rename[item['id']] = renamed(name, item['name'])
                if item.get('description') is not None and attachment_note(item['description']) != note:
                    describe[item['id']] = attachment_note(item['description'])
            else:
                info = dict(item) if item.get('prepared') else self.prepare_attachment(item.get('name'), item.get('data'))
                info['name'] = renamed(info['name'], info['name'])
                info['description'] = attachment_note(item.get('description'))
                total += info['size']
                new.append(info)
        if total > MAX_STAGED_BYTES:
            raise ValueError(tr('Bir kayıtta tek seferde en fazla 200 MB yeni ek kaydedilebilir.'))
        return dict(keep=keep, new=new, rename=rename, describe=describe)

    @contextmanager
    def _attachment_transaction(self, plan):
        """New records are appended to the pack first, then the vault is saved; a failed transaction cuts them off again."""
        with self.vault.attachment_store.staging() as stage:
            for info in (plan['new'] if plan else []):
                info['file_id'], info['file_key'], info['pack_offset'], info['pack_length'] = stage.write(info['data'])
            with self.vault.transaction():
                yield stage

    def _write_attachments(self, owner, ident, plan, stage):
        if plan is None:
            return
        # view records go with their STEP attachment (ON DELETE CASCADE)
        for row in self.rows(f'SELECT id,file_id FROM attachments WHERE {owner}=? AND views_of IS NULL', (ident,)):
            if row['id'] not in plan['keep']:
                self.db.execute('DELETE FROM attachments WHERE id=?', (row['id'],))
                stage.remove(row['file_id'])
        for attachment, name in plan['rename'].items():
            self.db.execute('UPDATE attachments SET name=? WHERE id=?', (name, attachment))
        for attachment, note in plan['describe'].items():
            self.db.execute('UPDATE attachments SET description=? WHERE id=?', (note, attachment))
        for info in plan['new']:
            insert_attachment(self.db, owner, ident, info, info['file_id'], info['file_key'], stamp())

    def cad_views(self, ident):
        """The stored 3D view pictures (cad_views.build_bundle ZIP) of STEP attachment `ident`; None when they have not
        been made yet or cannot be read (then they are simply made again)."""
        row = self.db.execute('SELECT id FROM attachments WHERE views_of=? ORDER BY id DESC LIMIT 1', (ident,)).fetchone()
        if not row:
            return None
        try:
            return self.attachment_data(row[0])
        except ValueError:
            return None

    def save_cad_views(self, ident, bundle):
        """Keep the view pictures of STEP attachment `ident` as a hidden, encrypted record of the same owner (replacing
        older ones). Backups, restores and compaction treat it like any attachment; it goes when the STEP file goes."""
        parent = self.db.execute('SELECT * FROM attachments WHERE id=? AND views_of IS NULL', (ident,)).fetchone()
        if not parent or FILE_TYPES.get(extension(parent['name'])) != 'CAD':
            raise ValueError(tr('Ek bulunamadı.'))
        owner = next(column for column in ATTACHMENT_OWNERS if parent[column] is not None)
        info = dict(kind='Dosya', name=parent['name'] + '.views.zip', format='zip', size=len(bundle), sha256=hashlib.sha256(bundle).hexdigest())
        with self.vault.attachment_store.staging() as stage:
            file_id, key, info['pack_offset'], info['pack_length'] = stage.write(bundle)
            with self.vault.transaction():
                for old in self.rows('SELECT id,file_id FROM attachments WHERE views_of=?', (ident,)):
                    self.db.execute('DELETE FROM attachments WHERE id=?', (old['id'],))
                    stage.remove(old['file_id'])
                new = insert_attachment(self.db, owner, parent[owner], info, file_id, key, stamp())
                self.db.execute('UPDATE attachments SET views_of=? WHERE id=?', (ident, new))
        return new

    def cad_attachments(self):
        """Every STEP attachment, with or without view pictures: [{'id', 'name'}]."""
        rows = self.rows('SELECT id,name FROM attachments WHERE views_of IS NULL ORDER BY id')
        return [r for r in rows if FILE_TYPES.get(extension(r['name'])) == 'CAD']

    def missing_cad_views(self):
        """STEP attachments whose view pictures have not been made yet: [{'id', 'name'}]."""
        rows = self.rows('SELECT a.id,a.name FROM attachments a WHERE a.views_of IS NULL AND NOT EXISTS (SELECT 1 FROM attachments v WHERE v.views_of=a.id) ORDER BY a.id')
        return [r for r in rows if FILE_TYPES.get(extension(r['name'])) == 'CAD']

    def rename_attachment(self, ident, name):
        """Rename a saved attachment right away (lists outside an edit dialog). Only the display name changes."""
        row = self.db.execute('SELECT name FROM attachments WHERE id=?', (ident,)).fetchone()
        if not row:
            raise ValueError(tr('Ek bulunamadı.'))
        new = renamed(row[0], name)
        owner, before = self._attachment_owner(ident)
        with self.vault.transaction():
            self.db.execute('UPDATE attachments SET name=? WHERE id=?', (new, ident))
            if owner: self._log_change(*owner, before)
        return new

    def _attachment_owner(self, ident):
        """((table, id), snapshot) of the record an attachment belongs to, for logging a change to it."""
        row = self.db.execute('SELECT task_id,meeting_id,project_id,note_id FROM attachments WHERE id=?', (ident,)).fetchone()
        owner = next(((table, value) for table, value in zip(('tasks', 'meetings', 'projects', 'notes'), row or ()) if value is not None), None)
        return owner, (self._snapshot(*owner) if owner else None)

    def describe_attachment(self, ident, text):
        """Change a saved attachment's description right away (lists outside an edit dialog)."""
        note = attachment_note(text)
        if not self.db.execute('SELECT 1 FROM attachments WHERE id=? AND views_of IS NULL', (ident,)).fetchone():
            raise ValueError(tr('Ek bulunamadı.'))
        owner, before = self._attachment_owner(ident)
        with self.vault.transaction():
            self.db.execute('UPDATE attachments SET description=? WHERE id=?', (note, ident))
            if owner: self._log_change(*owner, before)
        return note

    def _positions(self):
        return self.rows('SELECT id,file_id,pack_offset,pack_length FROM attachments ORDER BY id')

    def _heal(self):
        """Re-find records by scanning the pack (after an interrupted compaction) and fix their positions."""
        index, _ = self.vault.attachment_store.index()
        fixes = [(*index[r['file_id']], r['id']) for r in self._positions()
                 if r['file_id'] in index and (r['pack_offset'], r['pack_length']) != index[r['file_id']]]
        if fixes:
            with self.vault.transaction():
                self.db.executemany('UPDATE attachments SET pack_offset=?, pack_length=? WHERE id=?', fixes)
        return len(fixes)

    def attachment_data(self, ident):
        query = 'SELECT file_id,file_key,pack_offset,pack_length,size,sha256 FROM attachments WHERE id=?'
        row = self.db.execute(query, (ident,)).fetchone()
        if not row:
            raise ValueError(tr('Ek bulunamadı.'))
        try:
            return self.vault.attachment_store.read(*row)
        except RecordMissing:
            if not self._heal():
                raise
            return self.vault.attachment_store.read(*self.db.execute(query, (ident,)).fetchone())

    def save_copy(self, data, target):
        """Write a plaintext copy the user explicitly asked for (Farklı Kaydet)."""
        target = Path(target).resolve()
        if target.parent == self.vault.path.parent.resolve():
            raise ValueError(tr('Dosya veri klasörüne kaydedilemez; başka bir konum seçin.'))
        atomic_write(target, data)

    def open_copy(self, name, data):
        if extension(name) not in FILE_TYPES:
            raise ValueError(tr('Bu dosya türü uygulamadan açılamaz.'))
        return self.open_copies.open(name, data)

    def close_open_copies(self):
        self.open_copies.cleanup()

    def attachment_stats(self):
        """Counts for Settings; `reclaimable` is space in the pack held by removed attachments."""
        store = self.vault.attachment_store
        rows = self.rows('SELECT file_id,size,pack_offset,pack_length,views_of FROM attachments')
        present = [r for r in rows if store.has(r['file_id'], r['pack_offset'], r['pack_length'])]
        pack = store.size()
        shown = [r for r in rows if r['views_of'] is None]   # view pictures count as space, not as attachments
        missing = {r['file_id'] for r in rows} - {r['file_id'] for r in present}
        used = len(PACK_HEADER) + sum(LENGTH.size + r['pack_length'] for r in present) if pack else 0
        return dict(count=len(shown), size=sum(r['size'] for r in shown), missing=sum(r['file_id'] in missing for r in shown),
                    pack=pack, reclaimable=max(0, pack-used))

    def verify_attachments(self):
        store = self.vault.attachment_store
        self._heal()
        result = dict(ok=0, missing=[], damaged=[])
        # view pictures are not checked: unreadable ones are simply made again when the STEP file is opened
        for row in self.rows('SELECT name,file_id,file_key,pack_offset,pack_length,size,sha256 FROM attachments WHERE views_of IS NULL ORDER BY id'):
            try:
                store.read(row['file_id'], row['file_key'], row['pack_offset'], row['pack_length'], row['size'], row['sha256'])
                result['ok'] += 1
            except RecordMissing:
                result['missing'].append(row['name'])
            except ValueError:
                result['damaged'].append(row['name'])
        return result

    def compact_attachments(self):
        """Rewrite the pack without the space of removed attachments; return the bytes reclaimed."""
        store = self.vault.attachment_store
        before = store.size()
        if not before:
            return 0
        self._heal()   # stale positions (an earlier compaction whose vault write failed) would drop live records
        live = [(r['file_id'], r['pack_offset'], r['pack_length']) for r in sorted(self._positions(), key=lambda r: r['pack_offset'] or 0)
                if store.has(r['file_id'], r['pack_offset'], r['pack_length'])]
        mapping = store.compact(live)
        try:
            with self.vault.transaction():
                self.db.executemany('UPDATE attachments SET pack_offset=?, pack_length=? WHERE file_id=?',
                                    [(*position, file_id) for file_id, position in mapping.items()])
        except Exception:
            try:
                self._heal()   # the new pack is in place; find the records in it again
            except Exception:
                pass           # collect_garbage() heals at the next start
            raise
        return before - store.size()

    def collect_garbage(self, compact_ratio=0.25, compact_min=1024*1024):
        """Housekeeping for the app's own vault, run at startup and after a restore: drop an unfinished
        compaction, re-find moved records, adopt leftovers of the old per-file layout, cut garbage off the
        end of the pack and compact it when removed attachments hold a large share of it."""
        store = self.vault.attachment_store
        store.discard_tmp()
        if any(not store.has(r['file_id'], r['pack_offset'], r['pack_length']) for r in self._positions()):
            self._heal()
        legacy = store.legacy.ids()
        lost = [r for r in self._positions() if r['file_id'] in legacy and not store.has(r['file_id'], r['pack_offset'], r['pack_length'])]
        if lost:
            with store.staging() as stage, self.vault.transaction():
                for row in lost:
                    position = stage.place(row['file_id'])
                    if position:
                        self.db.execute('UPDATE attachments SET pack_offset=?, pack_length=? WHERE id=?', (*position, row['id']))
        rows = self._positions()
        present = [r for r in rows if store.has(r['file_id'], r['pack_offset'], r['pack_length'])]
        self.missing_files = {r['file_id'] for r in rows} - {r['file_id'] for r in present}
        store.truncate(max((r['pack_offset'] + r['pack_length'] for r in present), default=0))
        store.legacy.remove(store.legacy.ids())
        stats = self.attachment_stats()
        if stats['reclaimable'] >= compact_min and stats['reclaimable'] >= compact_ratio*stats['pack']:
            self.compact_attachments()
        return len(self.missing_files)

    def backup(self, target):
        """Self-contained encrypted backup (.wcalbak): vault.wcal plus a pack with every referenced attachment."""
        target = Path(target)
        store = self.vault.attachment_store
        own = {self.vault.path, store.path, store.tmp_path, self.vault.path.with_name('preferences.json'), self.vault.path.with_suffix('.lock')}
        if target.resolve() in {p.resolve() for p in own}:
            raise ValueError(tr('Yedek dosyası etkin veritabanından farklı olmalı.'))
        rows = self._positions()
        if any(not store.has(r['file_id'], r['pack_offset'], r['pack_length']) for r in rows):
            self._heal()
            rows = self._positions()
        keys = {r['file_id']: r for r in self.rows('SELECT file_id,file_key,size,sha256 FROM attachments')}
        # only records that decrypt and match their checksum: a damaged one would make the whole backup unrestorable
        present = [r for r in rows if store.has(r['file_id'], r['pack_offset'], r['pack_length'])
                   and verify_record(keys[r['file_id']], store.read_raw(r['file_id'], r['pack_offset'], r['pack_length']))]
        def add_pack(bundle):
            if not present:
                return
            with bundle.open(BUNDLE_PACK, 'w', force_zip64=True) as member:
                member.write(PACK_HEADER)
                for row in present:
                    raw = store.read_raw(row['file_id'], row['pack_offset'], row['pack_length'])
                    member.write(LENGTH.pack(len(raw)))
                    member.write(raw)
        write_bundle(target, self.vault.encrypted(), add_pack)
        return dict(attachments=len(present), missing=len(rows)-len(present), size=target.stat().st_size)

    @staticmethod
    def _bundle_members(bundle):
        """Validate member names; return (old per-file members by file id, whether the bundle has a pack)."""
        names = [info.filename for info in bundle.infolist()]
        if len(names) != len(set(names)) or BUNDLE_VAULT not in names:
            raise ValueError(tr('Yedek dosyasının yapısı geçersiz.'))
        members = {}
        for info in bundle.infolist():
            if info.filename in (BUNDLE_VAULT, BUNDLE_PACK):
                continue
            match = BUNDLE_MEMBER.match(info.filename)
            if not match:
                raise ValueError(tr('Yedek dosyasında beklenmeyen içerik var; geri yükleme durduruldu.'))
            members[match.group(1)] = info
        return members, BUNDLE_PACK in names

    def restore_backup(self, source, password, allow_missing=False):
        """Restore a .wcalbak bundle (with a pack, or one file per attachment from older versions) or a
        single-file .wcal backup. Everything is validated before anything changes; the current state is
        saved to data/backups first. Raises MissingAttachmentsError unless allow_missing."""
        source = Path(source)
        with source.open('rb') as stream:
            head = stream.read(8)
        store = self.vault.attachment_store
        bundle, members, has_pack = None, {}, False
        try:
            if head.startswith(MAGIC):
                data = Vault.decrypt(source.read_bytes(), password)
            elif head.startswith(b'PK\x03\x04'):
                bundle = zipfile.ZipFile(source)
                members, has_pack = self._bundle_members(bundle)
                data = Vault.decrypt(bundle.read(BUNDLE_VAULT), password)
            else:
                raise ValueError(tr('Seçilen dosya bir SyncWork yedeği değil.'))
            refs = {ref['file_id']: ref for ref in inspect_snapshot(data)}
            in_bundle = set()
            if has_pack:
                with bundle.open(BUNDLE_PACK) as stream:
                    for file_id, raw in iter_pack(stream):
                        # a damaged copy is skipped: the record counts as missing unless a good copy turns up
                        if file_id in refs and file_id not in in_bundle and verify_record(refs[file_id], raw):
                            in_bundle.add(file_id)
            for file_id, info in members.items():
                if file_id in refs and file_id not in in_bundle:
                    if info.file_size <= MAX_ATTACHMENT_BYTES + OVERHEAD and verify_record(refs[file_id], bundle.read(info)):
                        in_bundle.add(file_id)
            index, _ = store.index()
            local, leftover = {}, {}
            for file_id, ref in refs.items():
                # an intact copy already in the local pack is reused, so a restore does not double the pack
                if file_id in index and verify_record(ref, store.read_raw(file_id, *index[file_id])):
                    local[file_id] = index[file_id]
                    in_bundle.discard(file_id)
                elif file_id not in in_bundle and verify_record(ref, store.legacy.read(file_id) or b''):
                    leftover[file_id] = lambda file_id=file_id: store.legacy.read(file_id)
            missing = len(refs) - len(in_bundle) - len(local) - len(leftover)
            if missing and not allow_missing:
                raise MissingAttachmentsError(missing)
            self.backup(self.vault.path.parent/'backups'/f'geri-yukleme-oncesi-{now():%Y%m%d-%H%M%S}.wcalbak')
            def prepare(stage):
                stage.placed.update(local)
                stage.sources.update(leftover)
                if has_pack:
                    with bundle.open(BUNDLE_PACK) as stream:
                        for file_id, raw in iter_pack(stream):
                            if file_id in in_bundle and file_id not in stage.placed and verify_record(refs[file_id], raw):
                                stage.placed[file_id] = stage.append(raw)
                for file_id, info in members.items():
                    if file_id in in_bundle and file_id not in stage.placed:
                        stage.placed[file_id] = stage.append(bundle.read(info))
            self.vault.restore_plain(data, prepare=prepare)
        except (zipfile.BadZipFile, EOFError) as exc:
            raise ValueError(tr('Yedek dosyası okunamadı; dosya eksik veya hasarlı olabilir.')) from exc
        finally:
            if bundle is not None:
                bundle.close()
        self.collect_garbage()
        with self.vault.transaction():   # the log now is the backup's; this entry says where it came from
            self._log('Geri yüklendi', 'Yedek', None, source.name)
        return dict(attachments=len(refs), missing=missing)

    def save_task(self, data, ident=None, attachments=None):
        old = self.get('tasks', ident) if ident else {}
        task = dict(old or {})
        task.update(data)
        if 'project_ids' in data:
            project_ids = sorted(set(data['project_ids']))
        elif 'project_id' in data:
            project_ids = [data['project_id']] if data['project_id'] is not None else []
        else:
            project_ids = task.get('project_ids',[])
        if any(not isinstance(pid,int) or isinstance(pid,bool) for pid in project_ids):
            raise ValueError(tr('Geçersiz proje seçimi.'))
        task['project_id'] = project_ids[0] if project_ids else None
        plan = self._attachment_plan('task_id', ident, attachments)
        if not task.get('title','').strip():
            raise ValueError(tr('İş başlığı gerekli.'))
        if task.get('kind', KINDS[0]) not in KINDS or task.get('status', STATUSES[0]) not in STATUSES or task.get('priority','Normal') not in PRIORITIES or (task.get('area') or '') not in ('',*AREAS):
            raise ValueError(tr('İş türü, durum veya öncelik geçersiz.'))
        progress = task.get('progress') or 0
        if isinstance(progress, bool) or not isinstance(progress, int) or not 0 <= progress <= 100:
            raise ValueError(tr('İlerleme 0 ile 100 arasında bir tam sayı olmalı.'))
        if task.get('kind') == KINDS[1]:
            person = self.get('people', task.get('person_id'))
            if not person:
                raise ValueError(tr('Takip işi için personel seçin.'))
            if not person['active'] and (not old or old.get('person_id') != person['id']):
                raise ValueError(tr('Yeni sorumlu aktif bir personel olmalı.'))
        else:
            task['person_id'] = None
        values = dict(title=task['title'].strip(), project_id=task.get('project_id'), kind=task.get('kind',KINDS[0]), person_id=task.get('person_id'), status=task.get('status',STATUSES[0]), priority=task.get('priority','Normal'), due_at=normalize_date(task.get('due_at'),True), planned_at=normalize_date(task.get('planned_at')), followup_at=normalize_date(task.get('followup_at')), description=task.get('description',''), resolution=(task.get('resolution') or '').strip(), progress=progress, area=task.get('area') or '', meeting_id=task.get('meeting_id'), note_id=task.get('note_id'), pinned=int(bool(task.get('pinned'))), created_at=task.get('created_at',stamp()), updated_at=stamp(), completed_at=(task.get('completed_at') or stamp()) if task.get('status')=='Tamamlandı' else None)
        before = self._snapshot('tasks', ident)
        with self._attachment_transaction(plan) as stage:
            ident = self._save('tasks',values,ident)
            self.db.execute('DELETE FROM task_projects WHERE task_id=?',(ident,))
            self.db.executemany('INSERT INTO task_projects(task_id,project_id) VALUES (?,?)',[(ident,pid) for pid in project_ids])
            self._write_attachments('task_id', ident, plan, stage)
            self._log_change('tasks', ident, before)
            return ident

    def copy_task(self, ident):
        """Paste a copy of a task as a new one: title marked as a copy, the same projects, type, person, priority,
        dates, description, meeting and attachments; it starts again as To do, unpinned, at 0 % and without a resolution.
        Attachments whose data is missing or damaged are left out. Returns the new task's id."""
        task = self.get('tasks', ident)
        if not task:
            raise ValueError(tr('Kayıt bulunamadı.'))
        files = []
        for item in self.attachments(task=ident):
            try:
                files.append({'name': item['name'], 'description': item['description'], 'data': self.attachment_data(item['id'])})
            except ValueError:
                pass
        data = {key: task[key] for key in ('project_ids', 'kind', 'person_id', 'priority', 'area', 'due_at', 'planned_at', 'followup_at', 'description', 'meeting_id')}
        data.update(title=tr('{title} (kopya)', title=task['title']), status=STATUSES[0], pinned=False, resolution='')
        return self.save_task(data, attachments=files)

    def tasks(self, search='', project=None, person=None, mode='Tümü', area=None, mine=False, others=False):
        """mode: 'Tümü', 'Açık', 'Bugün Son Gün', 'Geciken', 'Tamamlanan' or a task kind; area: one of AREAS, or None for all;
        mine: only the user's tasks (no responsible person, or the person picked as the user in Settings);
        others: only the tasks the user follows up on, i.e. someone else is responsible (exactly the ones `mine` leaves out)."""
        moment = stamp()
        rows = self.rows('''SELECT t.*, p.name project_name, pe.name person_name, m.title meeting_title FROM tasks t LEFT JOIN projects p ON p.id=t.project_id LEFT JOIN people pe ON pe.id=t.person_id LEFT JOIN meetings m ON m.id=t.meeting_id ORDER BY t.id DESC''')
        links={}
        for link in self.rows('SELECT tp.task_id,tp.project_id,p.name FROM task_projects tp JOIN projects p ON p.id=tp.project_id ORDER BY p.name,p.id'):
            links.setdefault(link['task_id'],[]).append(link)
        for row in rows:
            linked=links.get(row['id'],[])
            row['project_ids']=[p['project_id'] for p in linked]
            row['project_name']='\n'.join(p['name'] for p in linked) or None
        me = self.user_person() if mine or others or person else None
        # the user's own tasks have no responsible person; they belong to the person picked as the user in Settings
        people = {person, None} if person and person == me else {person}
        def in_mode(r):
            done=r['status']=='Tamamlandı'
            return {'Tümü':True,'Açık':not done,'Tamamlanan':done,
                    'Bugün Son Gün':not done and (r['due_at'] or '')[:10]==moment[:10],
                    'Geciken':not done and bool(r['due_at']) and r['due_at']<=moment}.get(mode,r['kind']==mode)
        return [r for r in rows if (not project or project in r['project_ids']) and (not person or r['person_id'] in people) and in_mode(r) and (not area or r['area']==area) and (not mine or r['person_id'] in (None,me)) and (not others or r['person_id'] not in (None,me)) and folded(search) in folded(' '.join(str(r.get(k) or '') for k in ['title','description','project_name','person_name']))]

    def overdue(self, at=None):
        moment = (at or now()).isoformat(timespec='minutes')
        return [r for r in self.tasks(mode='Açık') if r['due_at'] and r['due_at'] <= moment]

    def search_all(self,query):
        needle=' '.join(folded(query).split())
        if not needle:
            return []
        results=[]
        def collect(kind,rows,title_key,fields):
            for row in rows:
                for caption,key in fields:
                    original=' '.join(str(row.get(key) or '').split())
                    position=folded(original).find(needle)
                    if position<0:
                        continue
                    start=max(0,position-45)
                    end=min(len(original),position+len(needle)+100)
                    snippet=('…' if start else '')+original[start:end]+('…' if end<len(original) else '')
                    results.append(dict(kind=kind,id=row['id'],title=row[title_key],project=row.get('project_name') or '',field=caption,snippet=snippet,task_id=row.get('task_id'),meeting_id=row.get('meeting_id'),project_id=row.get('project_id'),note_id=row.get('note_id')))
                    break
        tasks=self.tasks()
        for task in tasks:
            # stored values are Turkish; search them as the interface shows them
            task.update({key+'_shown':tr(task[key]) if task[key] else '' for key in ('status','priority','kind','area')})
            task.update({key+'_shown':shown_date(task[key]) for key in ('due_at','planned_at','followup_at','created_at','updated_at','completed_at')})
        collect('İş',tasks,'title',[('Başlık','title'),('Açıklama','description'),('Çözüm','resolution'),('Proje','project_name'),('Sorumlu','person_name'),('Durum','status_shown'),('Öncelik','priority_shown'),('İş türü','kind_shown'),('Disiplin','area_shown'),
                                   ('Son tarih','due_at_shown'),('Son tarih','due_at'),('Çalışma planı','planned_at_shown'),('Çalışma planı','planned_at'),('Takip zamanı','followup_at_shown'),('Takip zamanı','followup_at'),
                                   ('Toplantı','meeting_title'),('Oluşturma','created_at_shown'),('Güncelleme','updated_at_shown'),('Tamamlanma','completed_at_shown')])
        collect('Proje',self.rows('SELECT * FROM projects'),'name',[('Proje adı','name'),('Açıklama','description')])
        collect('Personel',self.rows('SELECT * FROM people'),'name',[('Ad soyad','name'),('E-posta','email'),('Firma / Bölüm','company'),('Görev','role')])
        meetings=self.meetings()
        members={}
        for row in self.rows('SELECT mp.meeting_id,p.name FROM meeting_people mp JOIN people p ON p.id=mp.person_id'):
            members.setdefault(row['meeting_id'],[]).append(row['name'])
        for meeting in meetings:
            meeting['participants']='; '.join(members.get(meeting['id'],[]))
            meeting['date_shown']=shown_date(meeting['meeting_date'])
        collect('Toplantı',meetings,'title',[('Başlık','title'),('Gündem','agenda'),('Notlar','meeting_notes'),('Yapılacaklar','todos'),('Konum','location'),('Proje','project_name'),('Katılımcılar','participants'),('Tarih','date_shown'),('Tarih','meeting_date'),('Saat','meeting_time')])
        collect('Bilgi notu',self.notes(),'body',[('Not','body'),('Proje','project_name'),('Toplantı','meeting_title')])
        collect('Ek dosya',self.rows('SELECT id,task_id,meeting_id,project_id,note_id,name,description FROM attachments WHERE views_of IS NULL'),'name',[('Dosya adı','name'),('Açıklama','description')])
        return results

    def recommendations(self, at=None):
        moment = (at or now()).isoformat(timespec='minutes')
        items = self.tasks(mode='Açık')
        def rank(t):
            return (not t['pinned'], not (t['due_at'] and t['due_at']<=moment), not (t['followup_at'] and t['followup_at']<=moment), t['priority']!='Yüksek', t['due_at'] or '9999', t['created_at'])
        return sorted(items,key=rank)[:5]

    def save_meeting(self, data, participants=(), ident=None, attachments=None):
        if not data.get('title','').strip():
            raise ValueError(tr('Toplantı başlığı gerekli.'))
        try:
            day = datetime.strptime(data.get('meeting_date') or '','%Y-%m-%d').date().isoformat()
        except ValueError as exc:
            raise ValueError(tr('Toplantı tarihi geçersiz.')) from exc
        time_text = clock(data.get('meeting_time'))
        old = self.get('meetings',ident) if ident else None
        all_day = int(bool(data.get('all_day', (old or {}).get('all_day', False))))
        start = datetime.fromisoformat(day + 'T' + (time_text or '09:00'))
        end_at = data.get('end_at', (old or {}).get('end_at', '')) or ''
        if not end_at:
            end_at = (start + timedelta(days=1)).date().isoformat() if all_day else (start + timedelta(hours=1)).isoformat(timespec='minutes')
        try:
            end_at = datetime.fromisoformat(end_at).date().isoformat() if all_day else normalize_date(end_at)
            if end_at <= (day if all_day else start.isoformat(timespec='minutes')):
                raise ValueError()
        except (ValueError, TypeError):
            raise ValueError(tr('Toplantının bitişi başlangıcından sonra olmalıdır.')) from None
        project_ids = self._project_ids(data, old)
        values = {k:data.get(k,'') for k in ['title','location','agenda','meeting_notes','todos']}
        values.update(title=values['title'].strip(),meeting_date=day,meeting_time=time_text,project_id=project_ids[0] if project_ids else None,created_at=old['created_at'] if old else stamp(),updated_at=stamp())
        values.update(end_at=end_at, all_day=all_day)
        plan = self._attachment_plan('meeting_id', ident, attachments)
        before = self._snapshot('meetings', ident)
        with self._attachment_transaction(plan) as stage:
            ident = self._save('meetings',values,ident)
            self.db.execute('DELETE FROM meeting_projects WHERE meeting_id=?',(ident,))
            self.db.executemany('INSERT INTO meeting_projects(meeting_id,project_id) VALUES (?,?)',[(ident,pid) for pid in project_ids])
            self.db.execute('DELETE FROM meeting_people WHERE meeting_id=?',(ident,))
            for person in set(participants):
                self.db.execute('INSERT INTO meeting_people VALUES (?,?)',(ident,person))
            if not self.get('meetings',ident):
                raise RuntimeError(tr('Toplantı kaydı doğrulanamadı.'))
            self._write_attachments('meeting_id', ident, plan, stage)
            self._log_change('meetings', ident, before)
            return ident

    def _delete(self, table, ident):
        before = self._snapshot(table, ident)
        if self.db.execute(f'DELETE FROM {table} WHERE id=?', (ident,)).rowcount != 1:
            raise ValueError(tr('Kayıt bulunamadı.'))
        self._log_change(table, ident, before, deleted=True)

    def each(self, action, idents):
        """action(ident) for each of several records chosen together in a list, in one transaction: all of them
        change, or none (the first error undoes the others). Returns the results."""
        with self.vault.transaction():
            return [action(ident) for ident in idents]

    def delete_task(self, ident):
        """Delete a task with its project links and attachments (their keys go with the rows)."""
        with self.vault.transaction():
            self._delete('tasks', ident)

    def delete_meeting(self, ident):
        """Delete a meeting with its participants, project links and attachments. Its info notes and linked
        tasks are kept; only their link to the meeting is removed."""
        with self.vault.transaction():
            self.db.execute('UPDATE tasks SET meeting_id=NULL WHERE meeting_id=?', (ident,))
            self.db.execute('UPDATE notes SET meeting_id=NULL WHERE meeting_id=?', (ident,))
            self._delete('meetings', ident)

    def delete_note(self, ident):
        """Delete an info note with its attachments; a task made from it is kept."""
        with self.vault.transaction():
            self.db.execute('UPDATE tasks SET note_id=NULL WHERE note_id=?', (ident,))
            self._delete('notes', ident)

    def save_note(self, body, project=None, meeting=None, ident=None, project_ids=None, attachments=None):
        """`project_ids` lists the note's projects; without it the single `project` (or none) is used.
        `attachments` works as in save_task (None leaves them alone)."""
        if not body.strip():
            raise ValueError(tr('Not boş olamaz.'))
        project_ids = self._project_ids({'project_ids':project_ids} if project_ids is not None else {'project_id':project}, None)
        plan = self._attachment_plan('note_id', ident, attachments)
        before = self._snapshot('notes', ident)
        with self._attachment_transaction(plan) as stage:
            ident = self._save('notes',dict(body=body.strip(), project_id=project_ids[0] if project_ids else None, meeting_id=meeting),ident)
            self.db.execute('DELETE FROM note_projects WHERE note_id=?',(ident,))
            self.db.executemany('INSERT INTO note_projects(note_id,project_id) VALUES (?,?)',[(ident,pid) for pid in project_ids])
            self._write_attachments('note_id', ident, plan, stage)
            self._log_change('notes', ident, before)
            return ident

    def convert_note(self, note_id, kind, person=None, due=None):
        note = self.get('notes',note_id)
        if not note:
            raise ValueError(tr('Not bulunamadı.'))
        existing = self.db.execute('SELECT id FROM tasks WHERE note_id=?',(note_id,)).fetchone()
        if existing:
            return existing[0]
        title = next((line.strip() for line in note['body'].splitlines() if line.strip()), '')[:150]   # the note's first line
        return self.save_task(dict(title=title,description=note['body'],project_ids=note['project_ids'],meeting_id=note['meeting_id'],note_id=note_id,kind=kind,person_id=person,due_at=due))

    # --- Change log (LOG) -----------------------------------------------------------------------------------------------
    def _label(self, table, ident):
        """A person's or project's name, or a meeting's title, as an entry stores it ('' for none)."""
        if not ident:
            return ''
        row = self.db.execute(f"SELECT {'title' if table == 'meetings' else 'name'} FROM {table} WHERE id=?", (ident,)).fetchone()
        return row[0] if row else ''

    def _snapshot(self, table, ident):
        """What the change log compares of a record (LOG_FIELDS) plus its title and the ids of its projects and people
        (`_title`, `_projects`, `_people`, used by the filters); None when there is no such record."""
        row = self.get(table, ident) if ident else None
        if row is None:
            return None
        owner = {'tasks': 'task_id', 'meetings': 'meeting_id', 'projects': 'project_id', 'notes': 'note_id'}.get(table)
        people = set()
        snap = {}
        for field, kind in LOG_FIELDS[table]:
            if field == 'project_ids':
                snap[field] = sorted(self._label('projects', pid) for pid in row['project_ids'])
            elif field == 'participants':
                linked = [r[0] for r in self.db.execute('SELECT person_id FROM meeting_people WHERE meeting_id=?', (ident,))]
                people.update(linked)
                snap[field] = sorted(self._label('people', pid) for pid in linked)
            elif field == 'attachments':
                snap[field] = {str(r[0]): r[1] + (' — ' + r[2] if r[2] else '') for r in self.db.execute(
                    f'SELECT id,name,description FROM attachments WHERE {owner}=? AND views_of IS NULL ORDER BY id', (ident,))}
            elif field == 'person_id':
                snap[field] = self._label('people', row['person_id'])
                if row['person_id']:
                    people.add(row['person_id'])
            elif field == 'meeting_id':
                snap[field] = self._label('meetings', row['meeting_id'])
            else:
                snap[field] = row.get(field) if row.get(field) is not None else ''
        title = {'tasks': 'title', 'meetings': 'title', 'notes': 'body', 'projects': 'name', 'people': 'name'}[table]
        snap['_title'] = log_snippet(next((line for line in str(row[title]).splitlines() if line.strip()), ''))[:120]
        snap['_projects'] = set(row.get('project_ids', [])) | ({ident} if table == 'projects' else set())
        snap['_people'] = people | ({ident} if table == 'people' else set())
        return snap

    @staticmethod
    def _changes(table, before, after):
        """The differences between two snapshots: [{'f': field, 'o': old, 'n': new}] for values (only 'n' for a new
        record), {'f', 'add', 'del'} for projects and participants, and {'f', 'add', 'del', 'chg': [[old, new]]} for
        attachments. Long texts keep a short snippet."""
        changes = []
        for field, kind in LOG_FIELDS[table]:
            old, new = (before or {}).get(field), after.get(field)
            if kind == 'list':
                old = old or []
                entry = {key: items for key, items in (('add', [x for x in new if x not in old]), ('del', [x for x in old if x not in new])) if items}
            elif kind == 'files':
                old = old or {}
                entry = {key: items for key, items in (('add', [new[i] for i in new if i not in old]), ('del', [old[i] for i in old if i not in new]),
                                                       ('chg', [[old[i], new[i]] for i in new if i in old and old[i] != new[i]])) if items}
            elif before is None:   # a new record: the values it starts with, defaults left out
                default = 1 if field == 'active' else 0 if kind in ('flag', 'percent') else ''
                entry = {'n': log_snippet(new) if kind == 'long' else new} if new not in (default, None, '') else {}
            elif old != new:
                entry = {'o': log_snippet(old), 'n': log_snippet(new)} if kind == 'long' else {'o': old, 'n': new}
            else:
                entry = {}
            if entry:
                changes.append({'f': field, **entry})
        return changes

    def _log(self, action, kind, ident, title, changes=(), projects=(), people=(), source=''):
        """Add one change log entry (inside the caller's transaction)."""
        self.db.execute('INSERT INTO change_log(at,action,kind,record_id,title,changes,projects,people,source) VALUES (?,?,?,?,?,?,?,?,?)',
                        (now().isoformat(timespec='seconds'), action, kind, ident, title, json.dumps(list(changes), ensure_ascii=False),
                         log_ids(projects), log_ids(people), source))

    def _log_change(self, table, ident, before, source='', deleted=False):
        """Log what happened to a record since `before` (its _snapshot; None for a new record). An update that changed
        nothing the log compares writes no entry."""
        if deleted:
            action, current, changes = 'Silindi', before, []
        else:
            current = self._snapshot(table, ident)
            changes = self._changes(table, before, current)
            if before is not None and not changes:
                return
            action = 'Güncellendi' if before is not None else 'Eklendi'
        projects = current['_projects'] | (before or {}).get('_projects', set())
        people = current['_people'] | (before or {}).get('_people', set())
        self._log(action, LOG_KINDS[table], ident, current['_title'], changes, projects, people, source)

    def change_log(self, start=None, end=None, person=None, project=None, kind=None, search='', limit=LOG_LIMIT):
        """Change log entries, newest first: (rows, more). `start`/`end` are days ('YYYY-MM-DD', both included); `person`
        and `project` are ids. Each row has `changes` decoded and the current names of its projects and people
        (`project_names`, `person_names`). `more` tells that older matching entries were left out after `limit`."""
        where, args = [], []
        if start:
            where.append('at>=?'); args.append(start)
        if end:
            where.append('at<?'); args.append((datetime.fromisoformat(end) + timedelta(days=1)).date().isoformat())
        if person:
            where.append('people LIKE ?'); args.append(f'%,{int(person)},%')
        if project:
            where.append('projects LIKE ?'); args.append(f'%,{int(project)},%')
        if kind:
            where.append('kind=?'); args.append(kind)
        projects = dict(self.db.execute('SELECT id,name FROM projects').fetchall())
        people = dict(self.db.execute('SELECT id,name FROM people').fetchall())
        ids = lambda text: [int(v) for v in text.strip(',').split(',') if v]
        found = []
        for row in self.db.execute('SELECT * FROM change_log' + (' WHERE ' + ' AND '.join(where) if where else '') + ' ORDER BY at DESC,id DESC', args):
            row = dict(row)
            row['changes'] = json.loads(row['changes'] or '[]')
            if search and folded(search) not in folded(row['title'] + ' ' + json.dumps(row['changes'], ensure_ascii=False)):
                continue
            row['project_names'] = [projects[i] for i in ids(row['projects']) if i in projects]
            row['person_names'] = [people[i] for i in ids(row['people']) if i in people]
            found.append(row)
            if len(found) > limit:
                break
        return found[:limit], len(found) > limit

    def change_log_start(self):
        """The day of the oldest change log entry ('YYYY-MM-DD'), or None while the log is empty."""
        row = self.db.execute('SELECT MIN(at) FROM change_log').fetchone()
        return row[0][:10] if row and row[0] else None

    def change_password(self, old, new):
        """Change the vault password and note it in the change log."""
        self.vault.change_password(old, new)
        with self.vault.transaction():
            self._log('Güncellendi', 'Ayar', None, 'Güvenlik', [{'f': 'password', 'n': 'Değiştirildi'}])

    def user_person(self):
        """The person the user picked as themselves in Settings (from the People list), or None."""
        value=self.setting('user_person','')
        return int(value) if value.isdigit() and self.get('people',int(value)) else None

    def user_name(self):
        """The user's own name and surname: that person's name ('' until one is picked)."""
        person=self.user_person()
        return self.get('people',person)['name'] if person else ''

    def me(self):
        """How the user is shown as the responsible person of their own tasks: their name, else "Ben"."""
        return self.user_name() or tr('Ben')

    def set_user_person(self,person):
        """Pick (or with None clear) the person who is the user."""
        if person is not None and not self.get('people',person):
            raise ValueError(tr('Personel bulunamadı.'))
        self.set_setting('user_person','' if person is None else str(person))

    def setting(self,key,default='1'):
        row=self.db.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
        return row[0] if row else default

    def set_setting(self,key,value):
        with self.vault.transaction():
            if key in LOGGED_SETTINGS:
                self._log_setting(key,self.setting(key,LOGGED_SETTINGS[key][1]),str(value))
            self.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',(key,str(value)))

    def _log_setting(self,key,old,new):
        """Log a change of one of LOGGED_SETTINGS (old and new as stored); nothing when it did not change."""
        if old==new: return
        kind,_,section=LOGGED_SETTINGS[key]
        shown=lambda value:int(value=='1') if kind=='flag' else self._label('people',int(value)) if key=='user_person' and value.isdigit() else value
        people=[int(v) for v in (old,new) if key=='user_person' and v.isdigit()]
        self._log('Güncellendi','Ayar',None,section,[{'f':key,'o':shown(old),'n':shown(new)}],people=people)

    def import_legacy(self,path):
        path=Path(path).resolve()
        source=str(path).casefold()
        try:
            db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)
        except sqlite3.Error as exc:
            raise ValueError(tr('Seçilen dosya açılamadı.')) from exc
        db.row_factory=sqlite3.Row
        counts={'people':0,'meetings':0}
        try:
            try:
                names={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            except sqlite3.DatabaseError as exc:
                raise ValueError(tr('Seçilen dosya bir SQLite veritabanı değil.')) from exc
            if not {'participants','meetings','meeting_participants'} <= names:
                raise ValueError(tr('Eski toplantı veritabanı şeması bulunamadı.'))
            with self.vault.transaction():
                mappings={}
                for entity,oldtable in [('people','participants'),('meetings','meetings')]:
                    mappings[entity]={}
                    for row in db.execute(f'SELECT * FROM {oldtable}'):
                        r=dict(row)
                        previous=self.db.execute('SELECT new_id FROM imports WHERE source=? AND entity=? AND old_id=?',(source,entity,r['id'])).fetchone()
                        if previous:
                            mappings[entity][r['id']]=previous[0]
                            continue
                        if entity=='people':
                            values=dict(name=r['full_name'],email=r.get('email') or '',company=r.get('company') or '',role=r.get('role') or '',active=1)
                        else:
                            values={k:r.get(k) or '' for k in ['title','meeting_date','meeting_time','location','agenda','meeting_notes','todos']}
                            try: values['meeting_time']=clock(values['meeting_time'])
                            except ValueError: pass   # kept as it was; the meeting window asks for a valid time on save
                            values.update(created_at=r.get('created_at') or stamp(),updated_at=r.get('updated_at') or stamp())
                        new_id=self._save(entity,values)
                        self._log_change(entity,new_id,None,source='İçe aktarma')
                        mappings[entity][r['id']]=new_id
                        self.db.execute('INSERT INTO imports VALUES (?,?,?,?)',(source,entity,r['id'],new_id))
                        counts[entity]+=1
                for row in db.execute('SELECT * FROM meeting_participants'):
                    mid=mappings['meetings'].get(row['meeting_id'])
                    pid=mappings['people'].get(row['participant_id'])
                    if mid and pid:
                        self.db.execute('INSERT OR IGNORE INTO meeting_people VALUES (?,?)',(mid,pid))
            return counts
        finally:
            db.close()

    def import_excel(self,path):
        from openpyxl import load_workbook
        book=load_workbook(path,read_only=True,data_only=True)
        aliases={'ad soyad':'name','adsoyad':'name','adi soyadi':'name','ad soyadi':'name','full name':'name','name':'name','isim':'name','email':'email','e mail':'email','e posta':'email','eposta':'email','mail':'email',
                 'sirket':'company','company':'company','firma':'company','firma / bolum':'company','bolum':'company','departman':'company','department':'company',
                 'rol':'role','role':'role','gorev':'role','unvan':'role','title':'role'}
        counts={'inserted':0,'updated':0,'skipped':0}
        try:
            rows=iter(book.active.iter_rows(values_only=True))
            headers=next(rows,())
            mapping={aliases[h]:i for i,v in enumerate(headers) if (h:=' '.join(folded(v).replace('_',' ').replace('-',' ').split())) in aliases}
            if 'name' not in mapping:
                raise ValueError(tr('Excel dosyasında Ad Soyad sütunu bulunamadı.'))
            with self.vault.transaction():
                for row in rows:
                    values={k:str(row[i] or '').strip() if i<len(row) else '' for k,i in mapping.items()}
                    if not values.get('name'):
                        counts['skipped']+=1
                        continue
                    people=self.rows('SELECT * FROM people')
                    match=next((p for p in people if values.get('email') and folded(p['email'])==folded(values['email'])),None) \
                        or next((p for p in people if folded(p['name'])==folded(values['name'])),None)
                    if match:
                        values={k:v for k,v in values.items() if v}   # an empty cell does not erase a known value
                    before=self._snapshot('people',match['id']) if match else None
                    self._log_change('people',self._save('people',values,match['id'] if match else None),before,source='İçe aktarma')
                    counts['updated' if match else 'inserted']+=1
            return counts
        finally:
            book.close()

    def export_word(self,meeting_id,path):
        from docx import Document
        from docx.shared import Pt
        meeting=self.get('meetings',meeting_id)
        if not meeting:
            raise ValueError(tr('Kayıt bulunamadı.'))
        doc=Document()
        doc.styles['Normal'].font.name='Calibri'
        doc.styles['Normal'].font.size=Pt(11)
        # Word files cannot hold control characters (they can arrive with pasted text or old imports)
        add_heading=lambda text,level: doc.add_heading(XML_INVALID.sub('',str(text or '')),level)
        add_paragraph=lambda text: doc.add_paragraph(XML_INVALID.sub('',str(text or '')))
        add_heading(tr('Toplantı Notları')+' — '+meeting['title'],0)
        projects=', '.join(r['name'] for r in self.rows('SELECT p.name FROM meeting_projects mp JOIN projects p ON p.id=mp.project_id WHERE mp.meeting_id=? ORDER BY p.name',(meeting_id,)))
        for label,value in [('Tarih',shown_date(meeting['meeting_date'])),('Saat',meeting['meeting_time']),('Konum',meeting['location']),('Projeler',projects or tr('Genel / Projesiz'))]:
            add_paragraph(f'{tr(label)}: {value}')
        add_heading(tr('Katılımcılar'),1)
        for p in self.rows('SELECT p.* FROM people p JOIN meeting_people mp ON mp.person_id=p.id WHERE mp.meeting_id=? ORDER BY p.name',(meeting_id,)):
            add_paragraph(' | '.join(v for v in (p['name'],p['company'],p['email']) if v))
        sections=[('Gündem','agenda'),('Toplantı Notları','meeting_notes')]
        if meeting['todos'].strip(): sections.append(('Yapılacaklar','todos'))  # only older meetings not saved since
        for label,key in sections:
            add_heading(tr(label),1)
            add_paragraph(meeting[key])
        add_heading(tr('Bilgi Notları'),1)
        for n in self.rows('SELECT * FROM notes WHERE meeting_id=? ORDER BY id',(meeting_id,)):
            add_paragraph(n['body'])
        add_heading(tr('Bağlantılı İşler'),1)
        for task in self.tasks():
            if task['meeting_id']==meeting_id:
                add_paragraph(f"{task['title']} — {task['person_name'] or self.me()} — {shown_date(task['due_at']) or tr('Tarihsiz')} — {tr(task['status'])}")
        attached = self.attachments(meeting=meeting_id)
        if attached:
            add_heading(tr('Ekler'),1)
            for item in attached:
                size = f"{item['size']/1024:.0f} KB" if item['size']>=1024 else f"{item['size']} B"
                add_paragraph(f"{item['name']} ({size})" + (f" — {item['description']}" if item['description'] else ''))
        doc.save(path)

    def agenda(self, start, days=1):
        """Calendar items of `days` days from the date `start`: [(day, time, label, title, kind, id)], in order."""
        items = []
        for offset in range(days):
            day = (start + timedelta(days=offset)).isoformat()
            items += [(day, *item) for item in self.calendar_items(day)]
        return items

    def waiting_on_others(self, at=None):
        """Open follow-up tasks per responsible person, most urgent first:
        [dict(person_id, name, count, overdue, next, titles)], `next` being the nearest due or follow-up time."""
        moment = (at or now()).isoformat(timespec='minutes')
        people = {}
        for task in self.tasks(mode=KINDS[1]):
            if task['status'] == 'Tamamlandı':
                continue
            entry = people.setdefault(task['person_id'], dict(person_id=task['person_id'], name=task['person_name'] or '', count=0, overdue=0, next=None, titles=[]))
            entry['count'] += 1
            entry['titles'].append(task['title'])
            if task['due_at'] and task['due_at'] <= moment:
                entry['overdue'] += 1
            for key in ('due_at', 'followup_at'):
                if task[key] and (entry['next'] is None or task[key] < entry['next']):
                    entry['next'] = task[key]
        return sorted(people.values(), key=lambda e: (-e['overdue'], e['next'] or '9999', folded(e['name'])))

    def calendar_items(self,day):
        items=[]
        for task in self.tasks():
            if task['status']=='Tamamlandı':
                continue
            for field,label in [('due_at','Son tarih'),('planned_at','Çalışma'),('followup_at','Takip')]:
                if (task[field] or '').startswith(day):
                    items.append((task[field][11:],label,task['title'],'task',task['id']))
        for meeting in self.rows('SELECT * FROM meetings WHERE meeting_date=? AND calendar_cancelled=0',(day,)):
            items.append((meeting['meeting_time'],'Toplantı',meeting['title'],'meeting',meeting['id']))
        return sorted(items)
