import hashlib
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QTableWidget

from syncwork.attachments import MissingAttachmentsError, cleanup_stale_copies, safe_filename
from syncwork.service import KINDS, Service, normalize_date
from syncwork.storage import SCHEMA_VERSION, Vault
from syncwork.ui import Form, Login, MainWindow, configure_app

PASSWORD='Test-password-123!'
OLD_IMAGE_TABLE='CREATE TABLE task_images(id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE, name TEXT NOT NULL, format TEXT NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL, data BLOB NOT NULL, created_at TEXT NOT NULL)'
PDF=b'%PDF-1.4\n% test\n'
DOCX=b'PK\x03\x04 docx-test'
OLE=b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1 ole-test'


def sample_image(fmt='PNG',noise=False):
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QImage, QColor
    if noise:
        image=QImage(os.urandom(512*512*4),512,512,QImage.Format.Format_RGB32).copy()
    else:
        image=QImage(160,100,QImage.Format.Format_RGB32)
        image.fill(QColor('#008b80'))
    buffer=QBuffer(); buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer,fmt)
    return bytes(buffer.data())


def sample_pdf():
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QPainter, QPdfWriter
    buffer=QBuffer(); buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    writer=QPdfWriter(buffer); painter=QPainter(writer); painter.drawText(200,200,'Ek PDF sayfası'); painter.end()
    return bytes(buffer.data())


def click_header(app,grid,column):
    """Click a table header like a user and return the column's texts in display order."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    header=grid.horizontalHeader()
    QTest.mouseClick(header.viewport(),Qt.MouseButton.LeftButton,pos=QPoint(header.sectionViewportPosition(column)+10,5))
    app.processEvents()
    return [grid.item(row,column).text() for row in range(grid.rowCount())]


def stored_files(root):
    """File ids of the records in the attachment pack(s) of the vaults in `root`."""
    from syncwork.attachments import scan_pack
    ids=[]
    for pack in sorted(Path(root).glob('*.attachments.bin')):
        with pack.open('rb') as stream:
            ids+=list(scan_pack(stream,pack.stat().st_size)[0])
    return sorted(ids)


def make_per_file_layout(vault):
    """Turn a schema-5 vault into the schema-4 layout: one data/attachments/<id>.bin per attachment, no pack."""
    store=vault.attachment_store
    store.legacy.root.mkdir(exist_ok=True)
    for file_id,offset,length in vault.conn.execute('SELECT file_id,pack_offset,pack_length FROM attachments').fetchall():
        store.legacy.path(file_id).write_bytes(store.read_raw(file_id,offset,length))
    with vault.transaction():
        vault.conn.execute('ALTER TABLE attachments DROP COLUMN pack_offset')
        vault.conn.execute('ALTER TABLE attachments DROP COLUMN pack_length')
        vault.conn.execute("UPDATE metadata SET value='4' WHERE key='schema'")
    store.remove()


class StorageAndServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.path=self.root/'test.wcal'
        self.vault=Vault(self.path,PASSWORD,create=True)
        self.s=Service(self.vault)

    def tearDown(self):
        self.vault.close()
        self.temp.cleanup()

    def task(self,**kwargs):
        return self.s.save_task({'title':'Gizli iş başlığı — çığ şema',**kwargs})

    def test_encrypted_round_trip_and_no_plaintext_files(self):
        ident=self.task(description='TOP-SECRET-123456')
        raw=self.path.read_bytes()
        self.assertNotIn(b'TOP-SECRET-123456',raw)
        self.assertNotIn(b'SQLite format 3',raw)
        self.assertEqual([p.name for p in self.root.iterdir()],['test.wcal'])
        reopened=Vault(self.path,PASSWORD)
        try: self.assertEqual(Service(reopened).get('tasks',ident)['description'],'TOP-SECRET-123456')
        finally: reopened.close()

    def test_wrong_password_rejected(self):
        with self.assertRaisesRegex(ValueError,'Parola'): Vault(self.path,'wrong-password')

    def test_tampering_rejected(self):
        raw=bytearray(self.path.read_bytes()); raw[-2]^=1
        self.path.write_bytes(raw)
        with self.assertRaises(ValueError): Vault(self.path,PASSWORD)

    def test_create_cannot_overwrite_existing(self):
        before=self.path.read_bytes()
        with self.assertRaises(ValueError): Vault(self.path,PASSWORD,create=True)
        self.assertEqual(before,self.path.read_bytes())

    def test_short_password_rejected(self):
        with self.assertRaises(ValueError): Vault(self.root/'new.wcal','short',create=True)

    def test_six_character_password_create_and_change(self):
        path = self.root / 'six.wcal'
        vault = Vault(path, 'abc123', create=True)
        vault.change_password('abc123', 'xyz789')
        vault.close()
        reopened = Vault(path, 'xyz789')
        reopened.close()

    def test_rekey_and_backup_password_independence(self):
        self.task()
        backup=self.root/'backup.wcal'; self.vault.backup(backup)
        self.vault.change_password(PASSWORD,'New-password-456!')
        with self.assertRaises(ValueError): Vault(self.path,PASSWORD)
        reopened=Vault(self.path,'New-password-456!'); reopened.close()
        oldbackup=Vault(backup,PASSWORD); oldbackup.close()

    def test_wrong_current_password_does_not_rekey(self):
        before=self.path.read_bytes()
        with self.assertRaises(ValueError): self.vault.change_password('incorrect','New-password-123')
        self.assertEqual(before,self.path.read_bytes())

    def test_write_failure_rolls_back_memory_and_disk(self):
        before=self.path.read_bytes()
        with patch('syncwork.storage.atomic_write',side_effect=OSError('disk full')):
            with self.assertRaises(OSError): self.task()
        self.assertEqual(self.s.tasks(),[])
        self.assertEqual(before,self.path.read_bytes())

    def test_restore_uses_current_password(self):
        self.task(title='First')
        backup=self.root/'backup.wcal'; self.vault.backup(backup)
        self.task(title='Second')
        self.vault.change_password(PASSWORD,'Current-password-9')
        self.vault.restore(backup,PASSWORD)
        self.assertEqual(len(self.s.tasks()),1)
        reopened=Vault(self.path,'Current-password-9'); reopened.close()

    def test_restore_wrong_password_preserves_data(self):
        self.task()
        backup=self.root/'backup.wcal'; self.vault.backup(backup)
        before=self.path.read_bytes()
        with self.assertRaises(ValueError): self.vault.restore(backup,'bad')
        self.assertEqual(before,self.path.read_bytes())
        self.assertEqual(len(self.s.tasks()),1)

    def test_date_validation_and_day_end(self):
        self.assertEqual(normalize_date('2026-12-02',True),'2026-12-02T23:59')
        with self.assertRaises(ValueError): self.task(due_at='2026-02-30')
        self.assertEqual(self.s.tasks(),[])

    def test_deadline_boundary_completed_exclusion_and_reopen(self):
        ident=self.task(due_at='2026-12-02T10:00')
        self.assertEqual(len(self.s.overdue(datetime(2026,12,2,9,59))),0)
        self.assertEqual(len(self.s.overdue(datetime(2026,12,2,10,0))),1)
        self.s.save_task({'status':'Tamamlandı'},ident)
        self.assertEqual(self.s.overdue(datetime(2026,12,3)),[])
        self.assertIsNotNone(self.s.get('tasks',ident)['completed_at'])
        self.s.save_task({'status':'Yapılacak'},ident)
        self.assertIsNone(self.s.get('tasks',ident)['completed_at'])

    def test_responsible_required_and_inactive_person_preserved(self):
        with self.assertRaises(ValueError): self.task(kind=KINDS[1])
        person=self.s.save_person({'name':'Ali Yılmaz'})
        ident=self.task(kind=KINDS[1],person_id=person)
        self.s.save_person({'name':'Ali Yılmaz','active':0},person)
        self.s.save_task({'description':'Geçmiş bağlantı korunur'},ident)
        with self.assertRaises(ValueError): self.task(kind=KINDS[1],person_id=person)
        self.assertEqual(self.s.tasks()[0]['person_name'],'Ali Yılmaz')

    def test_project_search_turkish_and_filters(self):
        project=self.s.save_project({'name':'Güç Kartı'})
        self.task(title='ŞEMA İNCELEME',project_id=project)
        self.task(title='Başka')
        self.assertEqual(len(self.s.tasks(search='sema inceleme')),1)
        self.assertEqual(len(self.s.tasks(search='guc karti')),1)
        self.assertEqual(len(self.s.tasks(project=project)),1)

    def test_global_search_all_record_types_and_turkish_phrase(self):
        project=self.s.save_project({'name':'Ortak ŞEMA İNCELEME','active':0})
        person=self.s.save_person({'name':'Ali','company':'Ortak şema inceleme','active':0})
        meeting=self.s.save_meeting({'title':'Görüşme','meeting_date':'2026-12-03','agenda':'Ortak şema inceleme','project_id':project},[person])
        self.s.save_note('Ortak şema inceleme bilgi notu',project,meeting)
        ident=self.s.save_task({'title':'Ortak şema inceleme','status':'Tamamlandı','project_ids':[project]},attachments=[{'name':'Ortak şema inceleme.png','data':sample_image()}])
        results=self.s.search_all('  ORTAK   SEMA inceleme  ')
        self.assertEqual({r['kind'] for r in results},{'İş','Proje','Personel','Toplantı','Bilgi notu','Ek dosya'})
        self.assertEqual(len(results),6)
        self.assertEqual(next(r for r in results if r['kind']=='Ek dosya')['task_id'],ident)

    def test_global_search_empty_literal_and_long_description(self):
        self.task(description='başlangıç '*40+'hedef cümle '+'son '*40)
        self.assertEqual(self.s.search_all('  '),[])
        self.assertEqual(self.s.search_all("%' OR 1=1 --"),[])
        matches=self.s.search_all('hedef cümle')
        self.assertEqual(len(matches),1)
        self.assertIn('hedef cümle',matches[0]['snippet'])
        self.assertEqual(matches[0]['field'],'Açıklama')

    def test_global_search_secondary_project_and_meeting_participant(self):
        a=self.s.save_project({'name':'Birinci'})
        b=self.s.save_project({'name':'İkinci'})
        self.task(project_ids=[a,b])
        self.assertTrue(any(r['kind']=='İş' for r in self.s.search_all('ikinci')))
        person=self.s.save_person({'name':'Ayşe Demir'})
        self.s.save_meeting({'title':'Görüşme','meeting_date':'2026-12-03'},[person])
        self.assertTrue(any(r['kind']=='Toplantı' and r['field']=='Katılımcılar' for r in self.s.search_all('ayse demir')))

    def test_invalid_foreign_key_rolls_back(self):
        with self.assertRaises(sqlite3.IntegrityError): self.task(project_id=999)
        self.assertEqual(self.s.tasks(),[])

    def test_note_conversion_keeps_origin_and_is_idempotent(self):
        project=self.s.save_project({'name':'Proje'})
        meeting=self.s.save_meeting({'title':'Toplantı','meeting_date':'2026-12-02','project_id':project})
        note=self.s.save_note('Test planını hazırla',project,meeting)
        ident=self.s.convert_note(note,KINDS[0])
        self.assertEqual(ident,self.s.convert_note(note,KINDS[0]))
        self.assertEqual(self.s.get('tasks',ident)['meeting_id'],meeting)
        self.assertEqual(self.s.get('tasks',ident)['project_id'],project)

    def test_calendar_separates_planning_deadline_followup(self):
        self.task(due_at='2026-12-04',planned_at='2026-12-02T09:00',followup_at='2026-12-03T11:00')
        self.s.save_meeting({'title':'Görüşme','meeting_date':'2026-12-02','meeting_time':'14:00'})
        self.assertEqual({r[1] for r in self.s.calendar_items('2026-12-02')},{'Çalışma','Toplantı'})
        self.assertEqual(self.s.calendar_items('2026-12-04')[0][1],'Son tarih')

    def test_multiple_projects_single_task_filter_search_and_completion(self):
        first=self.s.save_project({'name':'Güç Kartı'})
        second=self.s.save_project({'name':'Kontrol Ünitesi'})
        ident=self.task(project_ids=[first,second,first])
        self.assertEqual(len(self.s.tasks()),1)
        for project in [first,second]:
            self.assertEqual(self.s.tasks(project=project)[0]['id'],ident)
        self.assertEqual(len(self.s.tasks(search='Kontrol Unitesi')),1)
        self.s.save_task({'status':'Tamamlandı'},ident)
        for project in [first,second]:
            self.assertEqual(self.s.tasks(project=project,mode='Tamamlanan')[0]['id'],ident)
        self.assertEqual(self.s.get('tasks',ident)['project_ids'],[first,second])

    def test_multiple_projects_edit_clear_and_invalid_rollback(self):
        first=self.s.save_project({'name':'A'})
        second=self.s.save_project({'name':'B'})
        ident=self.task(project_ids=[first,second])
        with self.assertRaises(sqlite3.IntegrityError):
            self.s.save_task({'project_ids':[first,999999]},ident)
        self.assertEqual(self.s.get('tasks',ident)['project_ids'],[first,second])
        self.s.save_task({'project_ids':[second]},ident)
        self.assertEqual(self.s.tasks(project=first),[])
        self.s.save_task({'project_ids':[]},ident)
        self.assertEqual(self.s.get('tasks',ident)['project_ids'],[])
        self.assertIsNone(self.s.get('tasks',ident)['project_id'])

    def test_legacy_schema_upgrade_and_old_backup_restore(self):
        project=self.s.save_project({'name':'Eski Proje'})
        ident=self.task(project_id=project)
        with self.vault.transaction():
            self.s.db.execute('DROP TABLE task_projects')
            self.s.db.execute("UPDATE metadata SET value='1' WHERE key='schema'")
        backup=self.root/'old-backup.wcal'; self.vault.backup(backup)
        self.s=Service(self.vault)
        self.assertEqual(self.s.get('tasks',ident)['project_ids'],[project])
        self.assertTrue(self.path.with_name('test.before-multiproject.wcal').exists())
        self.s.save_task({'project_ids':[]},ident)
        self.vault.restore(backup,PASSWORD)
        self.assertEqual(self.s.get('tasks',ident)['project_ids'],[project])
        self.assertEqual(self.s.db.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()[0],SCHEMA_VERSION)

    def test_attachment_encrypted_file_reopen_and_bundle_backup(self):
        data=sample_image()
        original=self.root/'source.png'; original.write_bytes(data)
        ident=self.s.save_task({'title':'Resimli iş'},attachments=[{'name':original.name,'data':original.read_bytes()}])
        original.unlink()
        self.assertNotIn(data,self.path.read_bytes())
        [row]=self.s.attachments(task=ident)
        self.assertEqual(self.s.attachment_data(row['id']),data)
        self.assertEqual((row['kind'],row['format'],row['width'],row['height']),('Resim','png',160,100))
        self.assertTrue(row['thumbnail'].startswith(b'\xff\xd8'))
        self.s.save_task({'status':'Tamamlandı'},ident)
        self.assertEqual(len(self.s.attachments(task=ident)),1)
        backup=self.root/'images.wcalbak'
        self.assertEqual(self.s.backup(backup)['attachments'],1)
        self.s.save_task({'title':'Silinen'},ident,attachments=[])
        self.assertEqual(len(stored_files(self.root)),1)   # unreadable without its key; removed by the next cleanup
        self.s.collect_garbage()
        self.assertEqual(stored_files(self.root),[])
        self.s.restore_backup(backup,PASSWORD)
        self.assertEqual(self.s.attachment_data(self.s.attachments(task=ident)[0]['id']),data)
        self.assertEqual(self.s.get('tasks',ident)['title'],'Resimli iş')

    def test_image_invalid_or_foreign_id_preserves_task(self):
        data=sample_image()
        ident=self.s.save_task({'title':'Resimli'},attachments=[{'name':'test.png','data':data}])
        with self.assertRaises(ValueError):
            self.s.save_task({'title':'Değişmemeli'},ident,attachments=[{'name':'bad.png','data':b'not an image'}])
        self.assertEqual(self.s.get('tasks',ident)['title'],'Resimli')
        other=self.task()
        with self.assertRaises(ValueError):
            self.s.save_task({},other,attachments=self.s.attachments(task=ident))
        self.assertEqual(self.s.attachments(task=other),[])
        self.assertEqual(len(self.s.attachments(task=ident)),1)
        self.assertEqual(len(stored_files(self.root)),1)

    def test_image_remove_replace_and_failed_write_rollback(self):
        data=sample_image()
        ident=self.s.save_task({'title':'Resimli'},attachments=[{'name':'a.png','data':data},{'name':'b.png','data':data}])
        keep=self.s.attachments(task=ident)[1:]
        self.s.save_task({},ident,attachments=keep)
        self.assertEqual([r['name'] for r in self.s.attachments(task=ident)],['b.png'])
        pack=self.vault.attachment_store
        size=pack.size()
        with patch('syncwork.storage.atomic_write',side_effect=OSError('disk full')):
            with self.assertRaises(OSError): self.s.save_task({},ident,attachments=[])
            with self.assertRaises(OSError): self.s.save_task({},ident,attachments=[{'name':'c.png','data':data}])
        self.assertEqual([r['name'] for r in self.s.attachments(task=ident)],['b.png'])
        self.assertEqual(pack.size(),size)   # the failed append was cut off again
        self.assertGreater(self.s.compact_attachments(),0)
        self.assertEqual(len(stored_files(self.root)),1)
        self.assertEqual(self.s.attachment_data(keep[0]['id']),data)

    def test_schema_two_upgrade_preserves_projects_and_old_backup(self):
        project=self.s.save_project({'name':'Proje'})
        ident=self.task(project_ids=[project])
        with self.vault.transaction():
            self.s.db.execute('DROP TABLE attachments')
            self.s.db.execute("UPDATE metadata SET value='2' WHERE key='schema'")
        backup=self.root/'v2.wcal'; self.vault.backup(backup)
        self.s=Service(self.vault)
        self.assertTrue(self.path.with_name('test.before-images.wcal').exists())
        self.assertFalse(self.path.with_name('test.before-attachments.wcal').exists())
        self.assertEqual(self.s.get('tasks',ident)['project_ids'],[project])
        self.assertEqual(self.s.attachments(task=ident),[])
        self.s.restore_backup(backup,PASSWORD)
        self.assertEqual(self.s.get('tasks',ident)['project_ids'],[project])
        self.assertEqual(self.s.attachments(task=ident),[])

    def test_multiple_project_encrypted_reopen_and_backup(self):
        projects=[self.s.save_project({'name':name}) for name in ['A','B']]
        ident=self.task(project_ids=projects)
        backup=self.root/'multi.wcal'; self.vault.backup(backup)
        reopened=Vault(backup,PASSWORD)
        try: self.assertEqual(Service(reopened).get('tasks',ident)['project_ids'],projects)
        finally: reopened.close()

    def test_recommendations_pinned_and_overdue(self):
        self.task(title='Normal',due_at='2027-01-01')
        late=self.task(title='Late',due_at='2026-12-01')
        pinned=self.task(title='Pinned',pinned=True)
        self.assertEqual([t['id'] for t in self.s.recommendations(datetime(2026,12,2))][:2],[pinned,late])

    def test_meeting_transaction_and_participant_validation(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.s.save_meeting({'title':'Meeting','meeting_date':'2026-12-02'},[999])
        self.assertEqual(self.s.rows('SELECT * FROM meetings'),[])

    def test_meeting_belongs_to_several_projects(self):
        a=self.s.save_project({'name':'Alfa'}); b=self.s.save_project({'name':'Beta'})
        meeting=self.s.save_meeting({'title':'Ortak toplantı','meeting_date':'2026-12-03','project_ids':[b,a,b]},attachments=[{'name':'tutanak.txt','data':b'x'}])
        self.assertEqual(self.s.get('meetings',meeting)['project_ids'],[a,b])
        self.assertEqual([m['id'] for m in self.s.meetings(project=a)],[meeting])
        self.assertEqual([m['id'] for m in self.s.meetings(project=b)],[meeting])
        self.assertEqual(self.s.meetings()[0]['project_name'],'Alfa\nBeta')
        self.assertEqual([r['name'] for r in self.s.project_attachments(b)],['tutanak.txt'])
        self.assertTrue(any(r['kind']=='Toplantı' and r['field']=='Proje' for r in self.s.search_all('beta')))
        self.s.save_meeting({'title':'Ortak toplantı','meeting_date':'2026-12-03'},ident=meeting)   # no project keys: unchanged
        self.assertEqual(self.s.get('meetings',meeting)['project_ids'],[a,b])
        with self.assertRaises(sqlite3.IntegrityError):
            self.s.save_meeting({'title':'Bozuk','meeting_date':'2026-12-03','project_ids':[a,999]},ident=meeting)
        self.assertEqual(self.s.get('meetings',meeting)['project_ids'],[a,b])
        self.s.save_meeting({'title':'Projesiz','meeting_date':'2026-12-03','project_ids':[]},ident=meeting)
        self.assertEqual((self.s.get('meetings',meeting)['project_ids'],self.s.get('meetings',meeting)['project_id']),([],None))

    def test_schema_five_meeting_project_becomes_a_link(self):
        project=self.s.save_project({'name':'Eski proje'})
        meeting=self.s.save_meeting({'title':'Eski toplantı','meeting_date':'2026-12-01','project_id':project})
        with self.vault.transaction():
            self.s.db.execute('DROP TABLE meeting_projects')
            self.s.db.execute("UPDATE metadata SET value='5' WHERE key='schema'")
        backup=self.root/'v5.wcal'; self.vault.backup(backup)
        self.s=Service(self.vault)
        self.assertEqual(self.s.get('meetings',meeting)['project_ids'],[project])
        self.assertEqual(self.s.db.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()[0],SCHEMA_VERSION)
        self.s.save_meeting({'title':'Eski toplantı','meeting_date':'2026-12-01','project_ids':[]},ident=meeting)
        self.s.restore_backup(backup,PASSWORD)     # an older backup is upgraded the same way
        self.assertEqual(self.s.get('meetings',meeting)['project_ids'],[project])

    def test_note_belongs_to_several_projects_and_so_does_its_task(self):
        alfa,beta,gama=[self.s.save_project({'name':name}) for name in ['Alfa','Beta','Gama']]
        note=self.s.save_note('Ortak not',project_ids=[gama,alfa])
        self.assertEqual(self.s.get('notes',note)['project_ids'],[alfa,gama])
        self.assertEqual(self.s.get('notes',note)['project_id'],alfa)
        self.assertEqual([n['body'] for n in self.s.notes(project=gama)],['Ortak not'])
        self.assertEqual(self.s.notes(project=beta),[])
        self.assertEqual(self.s.notes()[0]['project_name'],'Alfa\nGama')
        self.assertEqual([r['project'] for r in self.s.search_all('ortak not')],['Alfa\nGama'])
        task=self.s.convert_note(note,KINDS[0])
        self.assertEqual(self.s.get('tasks',task)['project_ids'],[alfa,gama])
        self.s.save_note('Ortak not',ident=note,project_ids=[])
        self.assertEqual((self.s.get('notes',note)['project_ids'],self.s.get('notes',note)['project_id']),([],None))
        self.assertEqual(self.s.get('notes',self.s.save_note('Tek projeli',beta))['project_ids'],[beta])
        with self.assertRaises(ValueError): self.s.save_note('Hatalı',project_ids=['1'])

    def test_schema_six_note_project_becomes_a_link(self):
        project=self.s.save_project({'name':'Eski proje'})
        note=self.s.save_note('Eski not',project)
        with self.vault.transaction():
            self.s.db.execute('DROP TABLE note_projects')
            self.s.db.execute("UPDATE metadata SET value='6' WHERE key='schema'")
        backup=self.root/'v6.wcal'; self.vault.backup(backup)
        self.s=Service(self.vault)
        self.assertEqual(self.s.get('notes',note)['project_ids'],[project])
        self.assertEqual(self.s.db.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()[0],SCHEMA_VERSION)
        self.s.save_note('Eski not',ident=note,project_ids=[])
        self.s.restore_backup(backup,PASSWORD)     # an older backup is upgraded the same way
        self.assertEqual(self.s.get('notes',note)['project_ids'],[project])

    def legacy(self):
        path=self.root/'legacy.db'
        db=sqlite3.connect(path)
        db.executescript("CREATE TABLE participants(id INTEGER PRIMARY KEY, full_name TEXT, email TEXT, company TEXT, role TEXT); CREATE TABLE meetings(id INTEGER PRIMARY KEY,title TEXT,meeting_date TEXT,meeting_notes TEXT,todos TEXT); CREATE TABLE meeting_participants(meeting_id INTEGER,participant_id INTEGER); INSERT INTO participants VALUES(1,'Ali','ali@example.test','Firma','Mekanik'); INSERT INTO meetings VALUES(4,'Eski toplantı','2026-11-30','Önemli karar','Çizim bekleniyor'); INSERT INTO meeting_participants VALUES(4,1);")
        db.close()
        return path

    def test_legacy_import_read_only_and_idempotent(self):
        path=self.legacy(); before=hashlib.sha256(path.read_bytes()).digest()
        self.assertEqual(self.s.import_legacy(path),{'people':1,'meetings':1})
        self.assertEqual(self.s.import_legacy(path),{'people':0,'meetings':0})
        self.assertEqual(before,hashlib.sha256(path.read_bytes()).digest())
        self.assertEqual(self.s.rows('SELECT * FROM meetings')[0]['todos'],'Çizim bekleniyor')
        self.assertEqual(len(self.s.rows('SELECT * FROM meeting_people')),1)

    def test_excel_aliases_upsert_and_missing_name(self):
        from openpyxl import Workbook
        book=Workbook(); sheet=book.active
        sheet.append(['Ad Soyad','E-posta','Şirket','Görev'])
        sheet.append(['Ali','ali@example.test','Firma','Mekanik'])
        sheet.append([None,'skip@example.test',None,None])
        path=self.root/'people.xlsx'; book.save(path); book.close()
        self.assertEqual(self.s.import_excel(path),{'inserted':1,'updated':0,'skipped':1})
        self.assertEqual(self.s.import_excel(path),{'inserted':0,'updated':1,'skipped':1})

    def test_word_export_includes_notes_and_tasks(self):
        from docx import Document
        meeting=self.s.save_meeting({'title':'Toplantı','meeting_date':'2026-12-02','meeting_notes':'Karar metni'})
        note=self.s.save_note('Bağlantılı görev',meeting=meeting)
        self.s.convert_note(note,KINDS[0])
        target=self.root/'notes.docx'; self.s.export_word(meeting,target)
        text='\n'.join(p.text for p in Document(target).paragraphs)
        self.assertIn('Karar metni',text)
        self.assertIn('Bağlantılı görev',text)

    def test_word_export_lists_meeting_attachments(self):
        from docx import Document
        meeting=self.s.save_meeting({'title':'Toplantı','meeting_date':'2026-12-02'},attachments=[{'name':'tutanak.pdf','data':PDF}])
        target=self.root/'ekli.docx'; self.s.export_word(meeting,target)
        text='\n'.join(p.text for p in Document(target).paragraphs)
        self.assertIn('Ekler',text)
        self.assertIn('tutanak.pdf',text)


class TranslationTests(unittest.TestCase):
    """English catalogue completeness and the language preference file."""

    DISPLAYED_VALUES=['Tümü','Açık','Tamamlanan','Dosya','İş','Proje','Personel','Toplantı','Bilgi notu','Ek dosya',
                      'Başlık','Açıklama','Sorumlu','Durum','Öncelik','İş türü','Son tarih','Çalışma planı','Takip zamanı',
                      'Oluşturma','Güncelleme','Tamamlanma','Proje adı','Ad soyad','E-posta','Firma / Bölüm','Görev',
                      'Gündem','Notlar','Yapılacaklar','Konum','Katılımcılar','Tarih','Saat','Not','Dosya adı','Çalışma','Takip']

    def tearDown(self):
        from syncwork.ui import apply_language
        apply_language('tr')

    def test_every_translated_string_has_english_text_with_same_placeholders(self):
        import ast
        import re
        from syncwork import attachments, service, ui
        from syncwork.lang_en import EN
        root=Path(__file__).resolve().parents[1]
        keys=set(self.DISPLAYED_VALUES)|set(service.STATUSES)|set(service.KINDS)|set(service.PRIORITIES)|set(service.AREAS)|set(ui.PAGES)
        keys|=set(attachments.FILE_TYPES.values())|{attachments.ALLOWED_DESCRIPTION,attachments.DAMAGED,attachments.MISSING}
        for path in [root/'SyncWork.py',*sorted((root/'syncwork').glob('*.py'))]:
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                if isinstance(node,ast.Call) and getattr(node.func,'id',None)=='tr' and node.args and isinstance(node.args[0],ast.Constant):
                    keys.add(node.args[0].value)
        self.assertEqual(sorted(k for k in keys if k not in EN),[])
        placeholders=lambda text:sorted(re.findall(r'\{\w+\}',text))
        self.assertEqual([k for k,v in EN.items() if placeholders(k)!=placeholders(v)],[])

    def test_tr_switches_language_and_fills_placeholders(self):
        from syncwork.i18n import tr
        from syncwork.ui import apply_language
        self.assertEqual(tr('{count} sayfa',count=3),'3 sayfa')
        apply_language('en')
        self.assertEqual(tr('{count} sayfa',count=3),'3 page(s)')
        self.assertEqual(tr('Tamamlandı'),'Done')
        self.assertEqual(tr('Kaydı olmayan metin'),'Kaydı olmayan metin')
        apply_language('xx')
        self.assertEqual(tr('Kaydet'),'Kaydet')

    def test_language_preference_round_trip_and_bad_files(self):
        from syncwork.i18n import load_language, save_language
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(load_language(folder),'tr')
            save_language(folder,'en')
            self.assertEqual(load_language(folder),'en')
            (Path(folder)/'preferences.json').write_text('{bozuk',encoding='utf-8')
            self.assertEqual(load_language(folder),'tr')
            (Path(folder)/'preferences.json').write_text('{"language":"de"}',encoding='utf-8')
            self.assertEqual(load_language(folder),'tr')
            with self.assertRaises(ValueError): save_language(folder,'de')

    def test_english_error_messages_from_storage_and_service(self):
        from syncwork.ui import apply_language
        apply_language('en')
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError,'at least 6 characters'): Vault(Path(folder)/'x.wcal','short',create=True)
            vault=Vault(Path(folder)/'x.wcal',PASSWORD,create=True)
            try:
                with self.assertRaisesRegex(ValueError,'task title is required'): Service(vault).save_task({'title':' '})
                with self.assertRaisesRegex(ValueError,'Unsupported file type'): Service(vault).prepare_attachment('a.exe',b'MZ')
            finally: vault.close()


class AttachmentTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.path=self.root/'test.wcal'
        self.vault=Vault(self.path,PASSWORD,create=True)
        self.s=Service(self.vault)

    def tearDown(self):
        self.s.close_open_copies()
        self.vault.close()
        self.temp.cleanup()

    def add(self,*files,**task):
        ident=self.s.save_task({'title':'Ekli iş',**task},attachments=[{'name':name,'data':data} for name,data in files])
        return ident,self.s.attachments(task=ident)

    def make_schema_three(self,images):
        """Turn the fresh vault into the pre-attachment layout (schema 3, image BLOBs inside)."""
        ident=self.s.save_task({'title':'Eski resimli iş'})
        with self.vault.transaction():
            self.s.db.execute('DROP TABLE attachments')
            self.s.db.execute(OLD_IMAGE_TABLE)
            for name,data in images:
                self.s.db.execute('INSERT INTO task_images(task_id,name,format,width,height,data,created_at) VALUES (?,?,?,?,?,?,?)',(ident,name,'png',1,1,data,'2026-12-01T10:00'))
            self.s.db.execute("UPDATE metadata SET value='3' WHERE key='schema'")
        return ident

    def test_all_requested_types_are_stored_encrypted_without_plaintext(self):
        marker=b'GIZLI-ICERIK-987654'
        ident,rows=self.add(('foto.jpg',sample_image('JPEG')),('rapor.pdf',PDF+marker),('teklif.docx',DOCX+marker),('eski.doc',OLE),('liste.xlsx',DOCX),('eski.xls',OLE),('veri.csv',b'a;b\n1;2'),('notlar.txt',marker))
        self.assertEqual([r['kind'] for r in rows],['Resim']+['Dosya']*7)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()),['test.attachments.bin','test.wcal'])
        self.assertEqual(len(stored_files(self.root)),8)
        for path in self.root.rglob('*'):
            if path.is_file():
                self.assertNotIn(marker,path.read_bytes(),path.name)
                self.assertNotIn(b'teklif',path.read_bytes(),path.name)
        self.assertEqual(self.s.attachment_data(rows[-1]['id']),marker)
        self.assertNotIn('file_key',rows[0])
        self.assertNotIn('file_id',rows[0])

    def test_unsupported_or_mismatched_files_are_rejected_before_writing(self):
        for name,data in [('program.exe',b'MZ'),('makro.ps1',b'Write-Host'),('sahte.pdf',b'MZ not a pdf'),('sahte.docx',b'%PDF-'),('ikili.txt',b'a\x00b'),('bos.txt',b''),('bozuk.png',b'not an image')]:
            with self.assertRaises(ValueError,msg=name): self.add((name,data))
        with patch('syncwork.attachments.MAX_ATTACHMENT_BYTES',10):
            with self.assertRaises(ValueError): self.add(('buyuk.txt',b'x'*11))
        self.assertEqual(self.s.tasks(),[])
        self.assertEqual(stored_files(self.root),[])

    def test_image_with_unknown_extension_is_detected_by_content(self):
        _,[row]=self.add(('indirilen.jfif',sample_image('JPEG')))
        self.assertEqual((row['kind'],row['name'],row['format']),('Resim','indirilen.jfif.jpg','jpeg'))

    def test_tampered_or_swapped_files_are_rejected(self):
        _,rows=self.add(('a.txt',b'birinci-dosya'),('b.txt',b'ikinci--dosya'))
        pack=self.root/'test.attachments.bin'
        positions=sorted(self.vault.attachment_store.index()[0].values())
        data=bytearray(pack.read_bytes())
        (a,n),(b,m)=positions
        first,second=bytes(data[a:a+n]),bytes(data[b:b+m])
        data[a:a+n],data[b:b+m]=second,first   # records swap places: found again by their id, not by position
        pack.write_bytes(bytes(data))
        self.assertEqual([self.s.attachment_data(r['id']) for r in rows],[b'birinci-dosya',b'ikinci--dosya'])
        data=bytearray(pack.read_bytes()); data[b+m-3]^=1
        pack.write_bytes(bytes(data))
        result=self.s.verify_attachments()
        self.assertEqual((result['ok'],len(result['damaged']),result['missing']),(1,1,[]))
        with self.assertRaisesRegex(ValueError,'hasarlı'):
            for row in rows: self.s.attachment_data(row['id'])

    def test_failed_vault_write_removes_new_files_and_keeps_old_ones(self):
        ident,rows=self.add(('ilk.txt',b'ilk'))
        before=stored_files(self.root)
        with patch.object(Vault,'persist',side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.s.save_task({'title':'Değişmemeli'},ident,attachments=[{'name':'yeni.txt','data':b'yeni'}])
            with self.assertRaises(OSError):
                self.s.save_task({},ident,attachments=[])
        self.assertEqual(stored_files(self.root),before)
        self.assertEqual([r['name'] for r in self.s.attachments(task=ident)],['ilk.txt'])
        self.assertEqual(self.s.get('tasks',ident)['title'],'Ekli iş')

    def test_meeting_and_project_owners_and_owner_constraint(self):
        meeting=self.s.save_meeting({'title':'Toplantı','meeting_date':'2026-12-03'},attachments=[{'name':'tutanak.pdf','data':PDF}])
        project=self.s.save_project({'name':'Proje'},attachments=[{'name':'plan.txt','data':b'plan'}])
        self.assertEqual([r['name'] for r in self.s.attachments(meeting=meeting)],['tutanak.pdf'])
        self.assertEqual([r['name'] for r in self.s.attachments(project=project)],['plan.txt'])
        with self.assertRaises(sqlite3.IntegrityError):
            with self.vault.transaction():
                self.s.db.execute("UPDATE attachments SET task_id=1 WHERE meeting_id=?",(meeting,))
        self.assertEqual({r['kind'] for r in self.s.search_all('tutanak')},{'Ek dosya'})

    def test_password_change_keeps_attachments_and_old_bundle_restores(self):
        ident,[row]=self.add(('rapor.pdf',PDF))
        bundle=self.root/'eski.wcalbak'; self.s.backup(bundle)
        files_before=stored_files(self.root)
        self.vault.change_password(PASSWORD,'Yeni-parola-456')
        self.assertEqual(stored_files(self.root),files_before)
        self.assertEqual(self.s.attachment_data(row['id']),PDF)
        self.s.save_task({},ident,attachments=[])
        self.s.restore_backup(bundle,PASSWORD)
        self.assertEqual(self.s.attachment_data(self.s.attachments(task=ident)[0]['id']),PDF)
        reopened=Vault(self.path,'Yeni-parola-456'); reopened.close()

    def test_bundle_restores_into_empty_folder_and_lists_only_referenced_files(self):
        import zipfile
        from syncwork.attachments import iter_pack
        ident,rows=self.add(('a.txt',b'kalan'),('b.txt',b'silinen'))
        self.s.save_task({},ident,attachments=rows[:1])
        self.assertEqual(len(stored_files(self.root)),2)   # the removed record waits for compaction
        bundle=self.root/'tam.wcalbak'
        result=self.s.backup(bundle)
        self.assertEqual((result['attachments'],result['missing']),(1,0))
        with zipfile.ZipFile(bundle) as archive:
            self.assertEqual(sorted(archive.namelist()),['attachments.bin','vault.wcal'])
            with archive.open('attachments.bin') as stream:
                self.assertEqual(len(list(iter_pack(stream))),1)
        other=self.root/'baska'; other.mkdir()
        vault=Vault(other/'test.wcal','Baska-parola-1',create=True)
        try:
            service=Service(vault)
            service.restore_backup(bundle,PASSWORD)
            [row]=service.attachments(task=ident)
            self.assertEqual(service.attachment_data(row['id']),b'kalan')
            self.assertEqual(len(stored_files(other)),1)
            self.assertTrue(any(p.suffix=='.wcalbak' for p in (other/'backups').iterdir()))
        finally:
            vault.close()

    def test_bundle_with_unsafe_unknown_conflicting_or_missing_members_is_refused(self):
        import zipfile
        ident,[row]=self.add(('a.txt',b'icerik'))
        bundle=self.root/'tam.wcalbak'; self.s.backup(bundle)
        with zipfile.ZipFile(bundle) as archive:
            members={name:archive.read(name) for name in archive.namelist()}
        [ek]=[name for name in members if name!='vault.wcal']
        def write(name,entries):
            path=self.root/name
            with zipfile.ZipFile(path,'w') as archive:
                for member,data in entries.items(): archive.writestr(member,data)
            return path
        self.s.save_task({'title':'Şimdiki'},ident)
        before=self.path.read_bytes()
        for path in [write('kacis.wcalbak',{**members,'../kacis.bin':b'x'}),write('fazla.wcalbak',{**members,'notlar.txt':b'x'})]:
            with self.assertRaises(ValueError): self.s.restore_backup(path,PASSWORD)
        self.assertEqual(before,self.path.read_bytes())
        self.s.save_task({},ident,attachments=[])
        self.s.collect_garbage()   # the removed record was last in the pack: it is cut off
        self.assertEqual(stored_files(self.root),[])
        # a damaged copy in the bundle, and no intact copy on this computer: nothing changes
        conflict=bytearray(members[ek]); conflict[-1]^=1
        before=self.path.read_bytes()
        with self.assertRaisesRegex(MissingAttachmentsError,'sağlam'): self.s.restore_backup(write('bozuk.wcalbak',{**members,ek:bytes(conflict)}),PASSWORD)
        self.assertEqual(before,self.path.read_bytes())
        self.assertFalse((self.root/'backups').exists())
        self.assertEqual(stored_files(self.root),[])
        only_vault=write('eksik.wcalbak',{'vault.wcal':members['vault.wcal']})
        with self.assertRaises(MissingAttachmentsError): self.s.restore_backup(only_vault,PASSWORD)
        self.assertEqual(self.s.attachments(task=ident),[])
        self.s.restore_backup(only_vault,PASSWORD,allow_missing=True)
        self.assertTrue(self.s.attachments(task=ident)[0]['missing'])
        self.assertEqual(self.s.attachment_stats()['missing'],1)

    def test_single_file_backup_requires_local_attachment_data(self):
        ident,[row]=self.add(('a.txt',b'icerik'))
        backup=self.root/'tek.wcal'; self.vault.backup(backup)
        self.s.save_task({'title':'Sonra'},ident)
        self.vault.restore(backup,PASSWORD)
        self.assertEqual(self.s.get('tasks',ident)['title'],'Ekli iş')
        self.assertEqual(self.s.attachment_data(self.s.attachments(task=ident)[0]['id']),b'icerik')
        self.s.save_task({},ident,attachments=[])
        self.s.collect_garbage()
        with self.assertRaises(MissingAttachmentsError): self.vault.restore(backup,PASSWORD)

    def test_cleanup_trims_pack_drops_leftovers_and_reports_missing(self):
        ident,rows=self.add(('ilk.txt',b'ilk'),('orta.txt',b'orta'),('son.txt',b'son'))
        store=self.vault.attachment_store
        full=store.size()
        self.s.save_task({},ident,attachments=rows[:2])
        store.tmp_path.write_bytes(b'yarim kalan sikistirma')
        legacy=store.legacy.root; legacy.mkdir()
        (legacy/('a'*32+'.bin')).write_bytes(b'x'); (legacy/'.encrypted-yarim').write_bytes(b'x')
        self.assertEqual(self.s.collect_garbage(),0)
        self.assertLess(store.size(),full)              # the removed last record was cut off
        self.assertFalse(store.tmp_path.exists())
        self.assertFalse(legacy.exists())
        self.assertEqual(len(stored_files(self.root)),2)
        self.s.save_task({},ident,attachments=self.s.attachments(task=ident)[1:])
        self.assertGreater(self.s.attachment_stats()['reclaimable'],0)
        self.s.collect_garbage(compact_min=0)            # the removed first record is compacted away
        self.assertEqual(self.s.attachment_stats()['reclaimable'],0)
        self.assertEqual(self.s.attachment_data(rows[1]['id']),b'orta')
        store.remove()
        self.assertEqual(self.s.collect_garbage(),1)
        self.assertTrue(self.s.attachments(task=ident)[0]['missing'])
        self.assertEqual(self.s.verify_attachments()['missing'],['orta.txt'])

    def test_interrupted_compaction_is_healed_from_the_pack(self):
        ident,rows=self.add(('a.txt',b'birinci'),('b.txt',b'ikinci'),('c.txt',b'ucuncu'))
        self.s.save_task({},ident,attachments=[rows[0],rows[2]])
        with patch.object(Vault,'persist',side_effect=OSError('disk full')):
            with self.assertRaises(OSError): self.s.compact_attachments()
        self.assertEqual(len(stored_files(self.root)),2)  # the compacted pack is in place, the vault was not saved
        self.assertEqual(self.s.attachment_data(rows[2]['id']),b'ucuncu')
        reopened=Vault(self.path,PASSWORD)
        try:
            service=Service(reopened)
            service.collect_garbage()
            self.assertEqual(service.attachment_data(rows[0]['id']),b'birinci')
            self.assertEqual(service.attachment_stats()['missing'],0)
        finally: reopened.close()

    def test_schema_four_per_file_layout_moves_into_one_pack(self):
        import zipfile
        data=sample_image()
        ident,rows=self.add(('foto.png',data),('rapor.pdf',PDF))
        make_per_file_layout(self.vault)
        legacy=self.vault.attachment_store.legacy.root
        self.assertEqual(len(list(legacy.glob('*.bin'))),2)
        self.s=Service(self.vault)
        backup=self.path.with_name('test.before-pack.wcalbak')
        with zipfile.ZipFile(backup) as archive:
            self.assertEqual(len([n for n in archive.namelist() if n.startswith('attachments/')]),2)
        self.assertFalse(legacy.exists())
        self.assertEqual(sorted(p.name for p in self.root.iterdir()),['test.attachments.bin','test.before-pack.wcalbak','test.wcal'])
        self.assertEqual(self.s.db.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()[0],SCHEMA_VERSION)
        self.assertEqual([self.s.attachment_data(r['id']) for r in rows],[data,PDF])
        self.s.save_task({},ident,attachments=[])
        self.s.restore_backup(backup,PASSWORD)            # the old per-file backup still restores
        self.assertEqual([self.s.attachment_data(r['id']) for r in self.s.attachments(task=ident)],[data,PDF])

    def test_schema_four_migration_failure_keeps_old_files(self):
        _,rows=self.add(('a.txt',b'eski duzen'))
        make_per_file_layout(self.vault)
        legacy=self.vault.attachment_store.legacy.root
        before=self.path.read_bytes()
        with patch('syncwork.storage.place_attachments',side_effect=RuntimeError('kesinti')):
            with self.assertRaises(RuntimeError): Service(self.vault)
        self.assertEqual(before,self.path.read_bytes())
        self.assertEqual(len(list(legacy.glob('*.bin'))),1)
        self.assertEqual(stored_files(self.root),[])
        self.s=Service(self.vault)
        self.assertEqual(self.s.attachment_data(rows[0]['id']),b'eski duzen')
        self.assertFalse(legacy.exists())

    def test_open_copy_is_read_only_temporary_and_cleaned(self):
        path=self.s.open_copy('Teklif <son>.docx',DOCX)
        self.assertTrue(path.exists())
        self.assertEqual(path.name,'Teklif _son_.docx')
        self.assertTrue(path.parent.parent.name.startswith('SyncWork-'))
        self.assertFalse(os.access(path,os.W_OK))
        self.s.close_open_copies()
        self.assertFalse(path.exists())
        with self.assertRaises(ValueError): self.s.open_copy('program.exe',b'MZ')
        stale=self.root/'SyncWork-eski'; (stale/'x').mkdir(parents=True)
        older=self.root/'IsTakibim-eski'; older.mkdir()   # left by the app under its old name
        locked=stale/'x'/'kopya.txt'; locked.write_bytes(b'x'); os.chmod(locked,0o444)
        keep=self.root/'baska-klasor'; keep.mkdir()
        cleanup_stale_copies(self.root)
        self.assertFalse(stale.exists()); self.assertFalse(older.exists()); self.assertTrue(keep.exists())

    def test_rename_rules_keep_the_extension(self):
        from syncwork.attachments import renamed
        for old,new,expected in [('foto.png','tatil','tatil.png'),('foto.png','tatil.PNG','tatil.PNG'),('rapor.pdf','rapor.v2','rapor.v2.pdf'),
                                 ('rapor.pdf','yeni.docx','yeni.docx.pdf'),('a.pdf','x/y\\z','x_y_z.pdf'),('a.pdf','son. ','son.pdf'),('notlar','yeni','yeni')]:
            self.assertEqual(renamed(old,new),expected)
        for bad in ['','   ','x'*250]:
            with self.assertRaises(ValueError): renamed('a.pdf',bad)

    def test_rename_is_saved_with_the_record_or_immediately(self):
        data=sample_image()
        ident,rows=self.add(('foto.png',data),('rapor.pdf',PDF))
        files=stored_files(self.root)
        items=self.s.attachments(task=ident); items[0]['name']='tatil'
        self.s.save_task({},ident,attachments=items)
        self.assertEqual([r['name'] for r in self.s.attachments(task=ident)],['tatil.png','rapor.pdf'])
        self.assertEqual(stored_files(self.root),files)
        self.assertEqual(self.s.attachment_data(rows[0]['id']),data)
        self.assertTrue(any(r['kind']=='Ek dosya' for r in self.s.search_all('tatil')))
        self.assertEqual(self.s.rename_attachment(rows[1]['id'],'yeni rapor'),'yeni rapor.pdf')
        items=self.s.attachments(task=ident); items[0]['name']='  '
        with self.assertRaises(ValueError): self.s.save_task({'title':'Değişmemeli'},ident,attachments=items)
        with self.assertRaises(ValueError): self.s.rename_attachment(rows[1]['id'],'')
        self.assertEqual([r['name'] for r in self.s.attachments(task=ident)],['tatil.png','yeni rapor.pdf'])
        self.assertEqual(self.s.get('tasks',ident)['title'],'Ekli iş')

    def test_safe_filename_for_windows(self):
        self.assertEqual(safe_filename('CON.txt'),'_CON.txt')
        self.assertEqual(safe_filename('a<b>|c?.pdf'),'a_b__c_.pdf')
        self.assertEqual(safe_filename('rapor.pdf. . '),'rapor.pdf')
        self.assertEqual(safe_filename(''),'ek')
        self.assertTrue(safe_filename('x'*300+'.xlsx').endswith('.xlsx'))
        self.assertLessEqual(len(safe_filename('x'*300+'.xlsx')),120)

    def test_schema_three_images_move_to_encrypted_files(self):
        big=sample_image(noise=True)
        ident=self.make_schema_three([('buyuk.png',big),('kucuk.png',sample_image())])
        size_before=self.path.stat().st_size
        self.assertGreater(size_before,len(big))
        backup_v3=self.root/'v3.wcal'; self.vault.backup(backup_v3)
        self.s=Service(self.vault)
        self.assertTrue(self.path.with_name('test.before-attachments.wcal').exists())
        rows=self.s.attachments(task=ident)
        self.assertEqual([(r['name'],r['kind'],r['created_at']) for r in rows],[('buyuk.png','Resim','2026-12-01T10:00'),('kucuk.png','Resim','2026-12-01T10:00')])
        self.assertEqual(self.s.attachment_data(rows[0]['id']),big)
        self.assertTrue(all(r['thumbnail'] for r in rows))
        self.assertEqual(len(stored_files(self.root)),2)
        self.assertLess(self.path.stat().st_size,len(big))
        self.assertEqual(self.s.db.execute("SELECT count(*) FROM sqlite_master WHERE name='task_images'").fetchone()[0],0)
        self.assertEqual(self.s.db.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()[0],SCHEMA_VERSION)
        reopened_backup=Vault(self.path.with_name('test.before-attachments.wcal'),PASSWORD)
        try: self.assertEqual(reopened_backup.conn.execute('SELECT count(*) FROM task_images').fetchone()[0],2)
        finally: reopened_backup.close()
        self.s.save_task({},ident,attachments=[])
        self.s.restore_backup(backup_v3,PASSWORD)
        self.assertEqual(self.s.attachment_data(self.s.attachments(task=ident)[0]['id']),big)

    def test_schema_three_migration_failure_keeps_old_data_and_no_files(self):
        ident=self.make_schema_three([('a.png',sample_image())])
        before=self.path.read_bytes()
        with patch('syncwork.storage.insert_attachment',side_effect=RuntimeError('kesinti')):
            with self.assertRaises(RuntimeError): Service(self.vault)
        self.assertEqual(before,self.path.read_bytes())
        self.assertEqual(stored_files(self.root),[])
        self.s=Service(self.vault)
        self.assertEqual(len(self.s.attachments(task=ident)),1)


class UITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        configure_app(cls.app)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/'test.wcal'
        self.vault=Vault(self.path,PASSWORD,create=True)
        self.s=Service(self.vault)
        self.window=MainWindow(self.s,notifications=False)

    def tearDown(self):
        from syncwork.ui import apply_language
        apply_language('tr')
        self.window.timer.stop()
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()
        self.s.close_open_copies()
        self.vault.close()
        self.temp.cleanup()

    def modal(self,action,opener):
        """Run `opener`, then call `action(dialog)` on the modal dialog it shows."""
        QTimer.singleShot(50,lambda:action(self.app.activeModalWidget()))
        opener()

    def test_all_seven_pages_render_empty_and_populated(self):
        for i in range(7): self.window.show_page(i); self.app.processEvents()
        p=self.s.save_project({'name':'Güç Kartı'})
        self.s.save_person({'name':'Ali Yılmaz'})
        self.s.save_task({'title':'Test işi','project_id':p})
        self.s.save_meeting({'title':'Tasarım','meeting_date':'2026-12-02'})
        for i in range(7): self.window.show_page(i); self.app.processEvents()
        self.assertEqual(self.window.page_index,6)

    def test_login_accepts_correct_password(self):
        login=Login(self.path)
        login.password.setText(PASSWORD)
        login.unlock()
        self.assertEqual(login.result(),QDialog.DialogCode.Accepted)
        login.vault.close()

    def test_meeting_notes_shows_this_week_and_recorded_past_meetings(self):
        ids={}
        for title,day,notes in [('Yerel geçmiş','2026-06-02',''),('Google boş','2026-12-21',''),('Google notlu','2026-12-22','Kararlar'),
                                ('Google bu hafta','2026-12-29',''),('Bugünkü','2026-12-31',''),('Yerel bu hafta','2027-01-03',''),('Yerel gelecek','2027-01-04','')]:
            ids[title]=self.s.save_meeting({'title':title,'meeting_date':day,'meeting_notes':notes})
        for n,title in enumerate(['Google boş','Google notlu','Google bu hafta']):   # imported from Google Calendar
            self.s.db.execute("INSERT INTO google_links(account,calendar_id,event_id,meeting_id,origin) VALUES ('a','c',?,?,'remote')",(f'e{n}',ids[title]))
        self.assertEqual(self.s.recorded_meetings(),{ids['Yerel geçmiş'],ids['Google notlu'],ids['Bugünkü'],ids['Yerel bu hafta'],ids['Yerel gelecek']})
        with patch('syncwork.ui.now',return_value=datetime(2026,12,31,9,0)):   # a Thursday; the week runs from 28 December to 3 January
            self.window.show_page(4)
            grid=self.window.findChild(QTableWidget)
            self.assertEqual({grid.item(r,0).text() for r in range(grid.rowCount())},{'Yerel geçmiş','Google notlu','Google bu hafta','Bugünkü','Yerel bu hafta'})
            bold={grid.item(r,0).text() for r in range(grid.rowCount()) if all(grid.item(r,c).font().bold() for c in range(grid.columnCount()))}
            self.assertEqual(bold,{'Yerel bu hafta'})   # only meetings whose day has not come yet; today's is not
            grid.horizontalHeader().setSortIndicator(0,Qt.SortOrder.AscendingOrder)   # bold survives sorting
            self.assertEqual({grid.item(r,0).text() for r in range(grid.rowCount()) if grid.item(r,0).font().bold()},{'Yerel bu hafta'})
            search=next(w for w in self.window.findChildren(QLineEdit) if w.placeholderText()=='Toplantı başlığı, gündem veya not ara')
            search.setText('yerel')
            self.assertEqual({grid.item(r,0).text() for r in range(grid.rowCount())},{'Yerel geçmiş','Yerel bu hafta'})
        self.s.save_task({'title':'Takip','meeting_id':ids['Google boş']})   # a linked task is a record too
        self.assertIn(ids['Google boş'],self.s.recorded_meetings())

    def test_first_run_password_mismatch_does_not_create_file(self):
        path=Path(self.temp.name)/'new.wcal'
        login=Login(path)
        login.password.setText(PASSWORD); login.repeat.setText('different')
        login.unlock()
        self.assertFalse(path.exists())

    def test_task_dialog_save_and_complete(self):
        def submit():
            dialog=self.app.activeModalWidget()
            self.assertIsInstance(dialog,Form)
            edit=dialog.findChild(QLineEdit)
            edit.setText('UI üzerinden kaydedildi')
            dialog.submit()
        QTimer.singleShot(50,submit)
        self.window.edit_task()
        self.assertEqual(self.s.tasks()[0]['title'],'UI üzerinden kaydedildi')
        self.window.show_page(1)
        grid=self.window.body.findChild(QTableWidget)
        grid.selectRow(0)
        self.window.complete_task(grid)
        self.assertEqual(self.s.tasks()[0]['status'],'Tamamlandı')

    def test_global_search_popup_click_opens_record(self):
        ident=self.s.save_task({'title':'Benzersiz arama sonucu'})
        self.window.global_search.setText('benzersiz')
        observed=[]
        def click():
            popup=self.app.activeModalWidget()
            grid=popup.findChild(QTableWidget,'global_search_results')
            observed.append(grid.rowCount())
            grid.selectRow(0)
            grid.cellClicked.emit(0,0)
            popup.reject()
        with patch.object(self.window,'edit_task') as edit:
            QTimer.singleShot(50,click)
            self.window.global_search_popup()
            edit.assert_called_once_with(ident)
        self.assertEqual(observed,[1])

    def test_windows_find_and_save_shortcuts(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        self.window.show(); self.window.activateWindow(); self.app.processEvents()
        QTest.keyClick(self.window,Qt.Key.Key_F,Qt.KeyboardModifier.ControlModifier)
        self.app.processEvents()
        self.assertTrue(self.window.global_search.hasFocus())
        def save():
            dialog=self.app.activeModalWidget()
            dialog.findChild(QLineEdit,'task_title').setText('Kısayolla kaydedildi')
            dialog.activateWindow(); self.app.processEvents()
            QTest.keyClick(dialog,Qt.Key.Key_S,Qt.KeyboardModifier.ControlModifier)
            if dialog.isVisible(): dialog.reject()
        QTimer.singleShot(50,save)
        self.window.edit_task()
        self.assertEqual(self.s.tasks()[0]['title'],'Kısayolla kaydedildi')

    def test_deadline_alert_deduplication(self):
        self.s.save_task({'title':'Geciken UI işi','due_at':'2000-01-01'})
        self.window.notifications=True
        self.window.check_deadlines()
        self.assertEqual(len(self.window.notified),1)
        box=self.window.alert_box
        self.window.check_deadlines()
        self.assertIs(self.window.alert_box,box)
        box.close()

    def test_meeting_dialog_saves_and_reopens(self):
        def submit():
            dialog=self.app.activeModalWidget()
            self.assertIsInstance(dialog,Form)
            dialog.findChild(QLineEdit,'meeting_title').setText('UI toplantısı')
            dialog.submit(); dialog.reject()   # Save keeps the meeting window open
        QTimer.singleShot(50,submit)
        self.window.edit_meeting()
        meeting=self.s.rows('SELECT * FROM meetings')[0]
        self.assertEqual(meeting['title'],'UI toplantısı')
        QTimer.singleShot(50,lambda:self.app.activeModalWidget().reject())
        self.window.edit_meeting(meeting['id'])

    def test_meeting_projects_dropdown_allows_several(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from syncwork.ui import CheckCombo
        ids=[self.s.save_project({'name':name}) for name in ['Alfa','Beta','Gama']]
        observed={}
        def pick(dialog):
            dialog.findChild(QLineEdit,'meeting_title').setText('Çok projeli toplantı')
            combo=dialog.findChild(CheckCombo,'meeting_projects')
            observed['empty']=combo.lineEdit().text()
            combo.showPopup(); self.app.processEvents()
            view=combo.view()
            for row in (0,2):
                QTest.mouseClick(view.viewport(),Qt.MouseButton.LeftButton,pos=view.visualRect(combo.model().index(row,0)).center())
            observed['still_open']=view.isVisible()
            combo.hidePopup()
            observed['text']=combo.lineEdit().text()
            dialog.submit(); dialog.reject()   # Save keeps the meeting window open
        self.modal(pick,self.window.edit_meeting)
        meeting=self.s.meetings()[0]
        self.assertEqual(observed,{'empty':'Genel / Projesiz','still_open':True,'text':'Alfa, Gama'})
        self.assertEqual(meeting['project_ids'],[ids[0],ids[2]])
        def reopen(dialog):
            observed['reopened']=dialog.findChild(CheckCombo,'meeting_projects').value()
            dialog.reject()
        self.modal(reopen,lambda:self.window.edit_meeting(meeting['id']))
        self.assertEqual(observed['reopened'],[ids[0],ids[2]])
        self.window.show_page(4); self.app.processEvents()
        grid=self.window.body.findChild(QTableWidget)
        self.assertEqual(grid.item(0,1).text(),'Alfa\nGama')

    def test_info_note_projects_dropdown_allows_several(self):
        from PySide6.QtWidgets import QTextEdit
        from syncwork.ui import CheckCombo
        ids=[self.s.save_project({'name':name}) for name in ['Alfa','Beta','Gama']]
        meeting=self.s.save_meeting({'title':'Toplantı','meeting_date':'2026-12-03','project_ids':[ids[0],ids[1]]})
        observed={}
        def write(dialog):
            combo=dialog.findChild(CheckCombo,'note_projects')
            observed['default']=combo.value()      # a note added from a meeting starts with all its projects
            combo.set_value([ids[1],ids[2]])
            dialog.findChild(QTextEdit).setPlainText('Ortak bilgi')
            dialog.submit()
        self.modal(write,lambda:self.window.edit_note(projects=self.s.get('meetings',meeting)['project_ids'],meeting=meeting))
        note=self.s.notes()[0]
        self.assertEqual(observed['default'],[ids[0],ids[1]])
        self.assertEqual((note['project_ids'],note['meeting_id']),([ids[1],ids[2]],meeting))
        def reopen(dialog):
            combo=dialog.findChild(CheckCombo,'note_projects')
            observed['reopened']=(combo.value(),combo.lineEdit().text())
            dialog.reject()
        self.modal(reopen,lambda:self.window.edit_note(note['id']))
        self.assertEqual(observed['reopened'],([ids[1],ids[2]],'Beta, Gama'))
        self.window.show_page(3); self.app.processEvents()
        grids={t.horizontalHeaderItem(0).text():t for t in self.window.body.findChildren(QTableWidget) if t.columnCount()}
        projects,notes=grids['Proje'],grids['Bilgi notu']
        notes_of={}
        for row in range(projects.rowCount()):
            projects.setCurrentCell(row,0); self.app.processEvents()
            notes_of[projects.item(row,0).text()]=notes.rowCount()
        self.assertEqual(notes_of,{'Alfa':0,'Beta':1,'Gama':1})

    def test_old_action_items_move_to_the_end_of_the_meeting_notes(self):
        from docx import Document
        from PySide6.QtWidgets import QTextEdit
        meeting=self.s.save_meeting({'title':'Eski toplantı','meeting_date':'2026-12-02','meeting_notes':'Karar alındı.\n','todos':'Çizim gönderilecek.'})
        target=Path(self.temp.name)/'eski.docx'; self.s.export_word(meeting,target)
        self.assertIn('Çizim gönderilecek.',[p.text for p in Document(target).paragraphs])
        observed={}
        def save(dialog):
            observed['editors']=[w.objectName() for w in dialog.findChildren(QTextEdit)]
            observed['notes']=dialog.findChild(QTextEdit,'meeting_notes').toPlainText()
            dialog.submit(); dialog.reject()   # Save keeps the meeting window open
        self.modal(save,lambda:self.window.edit_meeting(meeting))
        self.assertEqual(observed['editors'],['meeting_notes'])
        self.assertEqual(observed['notes'],'Karar alındı.\n\nYapılacaklar:\nÇizim gönderilecek.')
        saved=self.s.get('meetings',meeting)
        self.assertEqual((saved['meeting_notes'],saved['todos']),(observed['notes'],''))
        self.s.export_word(meeting,target)
        self.assertNotIn('Yapılacaklar',[p.text for p in Document(target).paragraphs])
        self.assertEqual([r['title'] for r in self.s.meetings('çizim')],['Eski toplantı'])

    def test_edit_windows_can_be_maximized(self):
        from PySide6.QtCore import Qt
        meeting=self.s.save_meeting({'title':'Büyütülecek','meeting_date':'2026-12-03'})
        observed={}
        has_button=lambda dialog:bool(dialog.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint)
        def maximize(dialog):
            observed['meeting']=has_button(dialog)
            dialog.showMaximized(); self.app.processEvents()
            observed['maximized']=dialog.isMaximized()
            dialog.reject()
        self.modal(maximize,lambda:self.window.edit_meeting(meeting))
        self.modal(lambda dialog:(observed.__setitem__('task',has_button(dialog)),dialog.reject()),self.window.edit_task)
        self.assertEqual((observed['meeting'],observed['maximized'],observed['task']),(True,True,True))

    def test_meeting_dialog_has_separate_tabs_with_counts(self):
        from PySide6.QtWidgets import QTabWidget
        from syncwork.ui import AttachmentPanel
        meeting=self.s.save_meeting({'title':'Sekmeli toplantı','meeting_date':'2026-12-03'},attachments=[{'name':'tutanak.pdf','data':PDF}])
        self.s.save_note('Birinci not',meeting=meeting)
        self.s.convert_note(self.s.save_note('İşe dönüşen not',meeting=meeting),KINDS[0])
        (Path(self.temp.name)/'sunum.txt').write_bytes(b'sunum')
        observed={}
        def inspect(dialog):
            from PySide6.QtWidgets import QPushButton, QTextEdit
            tabs=dialog.findChild(QTabWidget,'meeting_tabs')
            observed['titles']=[tabs.tabText(i) for i in range(tabs.count())]
            observed['editors_in_first_tab']=len(tabs.widget(0).findChildren(QTextEdit))
            observed['tabs_below_agenda']=tabs.mapTo(dialog,tabs.rect().topLeft()).y()>dialog.findChild(QLineEdit,'meeting_agenda').mapTo(dialog,dialog.rect().topLeft()).y()
            observed['rows']=[dialog.findChild(QTableWidget,name).rowCount() for name in ('meeting_info_notes','meeting_linked_tasks')]
            with patch('syncwork.ui.QFileDialog.getOpenFileNames',return_value=([str(Path(self.temp.name)/'sunum.txt')],'')):
                dialog.findChild(AttachmentPanel).add_files()
            observed['after_add']=tabs.tabText(3)
            tabs.setCurrentIndex(3)
            notes=dialog.findChild(QTableWidget,'meeting_info_notes'); notes.setCurrentCell(-1,-1)
            with patch('syncwork.ui.QMessageBox.information'):
                next(b for b in tabs.widget(1).findChildren(QPushButton) if b.text()=='Bana İş Oluştur').click()
            observed['no_selection_tab']=tabs.currentIndex()
            dialog.confirm_close=None   # close without the unsaved-changes question (a file was added, not saved)
            dialog.reject()
        self.modal(inspect,lambda:self.window.edit_meeting(meeting))
        self.assertEqual(observed['titles'],['Toplantı Notları','Bilgi Notları (2)','Bağlantılı İşler (1)','Ekler (1)'])
        self.assertEqual(observed['editors_in_first_tab'],1)
        self.assertTrue(observed['tabs_below_agenda'])
        self.assertEqual(observed['rows'],[2,1])
        self.assertEqual(observed['after_add'],'Ekler (2)')
        self.assertEqual(observed['no_selection_tab'],1)

    def test_task_dialog_multiple_project_selection_and_reopen(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QListWidget
        from syncwork.ui import ProjectPicker
        projects=[self.s.save_project({'name':name}) for name in ['Proje A','Proje B']]
        def submit():
            dialog=self.app.activeModalWidget()
            dialog.findChild(QLineEdit).setText('Ortak sipariş')
            picker=dialog.findChild(ProjectPicker)
            def select():
                popup=self.app.activeModalWidget()
                choices=popup.findChild(QListWidget,'project_choices')
                for i in range(choices.count()): choices.item(i).setCheckState(Qt.CheckState.Checked)
                popup.accept()
            QTimer.singleShot(50,select)
            picker.choose()
            dialog.submit()
        QTimer.singleShot(50,submit)
        self.window.edit_task()
        task=self.s.tasks()[0]
        self.assertEqual(sorted(task['project_ids']),projects)
        observed=[]
        def inspect():
            dialog=self.app.activeModalWidget()
            observed.extend(dialog.findChild(ProjectPicker).value())
            dialog.reject()
        QTimer.singleShot(50,inspect)
        self.window.edit_task(task['id'])
        self.assertEqual(observed,projects)

    def test_attachment_panel_add_open_each_type_and_cancel(self):
        from PySide6.QtPdfWidgets import QPdfView
        from PySide6.QtWidgets import QPlainTextEdit
        from syncwork.ui import AttachmentPanel
        folder=Path(self.temp.name)
        files={'resim.png':sample_image(),'rapor.pdf':sample_pdf(),'notlar.txt':'Türkçe not içeriği'.encode(),'teklif.docx':DOCX}
        paths=[]
        for name,data in files.items():
            (folder/name).write_bytes(data); paths.append(str(folder/name))
        def add():
            dialog=self.app.activeModalWidget()
            dialog.findChild(QLineEdit,'task_title').setText('Ekli UI işi')
            panel=dialog.findChild(AttachmentPanel)
            with patch('syncwork.ui.QFileDialog.getOpenFileNames',return_value=(paths,'')):
                panel.add_files()
            dialog.submit()
        QTimer.singleShot(50,add); self.window.edit_task()
        ident=self.s.tasks()[0]['id']
        self.assertEqual([r['name'] for r in self.s.attachments(task=ident)],list(files))
        for path in paths: Path(path).unlink()
        observed={}
        def inspect():
            dialog=self.app.activeModalWidget()
            panel=dialog.findChild(AttachmentPanel)
            observed['icons']=[not panel.gallery.item(i,0).icon().isNull() for i in range(panel.gallery.rowCount())]
            def viewer(key,check):
                def run():
                    popup=self.app.activeModalWidget()
                    observed[key]=check(popup)
                    popup.accept()
                QTimer.singleShot(50,run)
            panel.select(0); viewer('resim',lambda p:p.windowTitle()); panel.open_selected()
            panel.select(1); viewer('pdf',lambda p:p.findChild(QPdfView,'pdf_view').document().pageCount()); panel.open_selected()
            panel.select(2); viewer('txt',lambda p:p.findChild(QPlainTextEdit,'text_view').toPlainText()); panel.open_selected()
            with patch('syncwork.ui.QDesktopServices.openUrl',return_value=True) as opener, patch('syncwork.ui.QMessageBox.information') as notice:
                panel.select(3); panel.open_selected(); panel.open_selected()
                opened=Path(opener.call_args[0][0].toLocalFile())
                observed['docx']=(opened.name,opened.read_bytes()==DOCX,os.access(opened,os.W_OK),opener.call_count,notice.call_count)
            panel.select(0); panel.remove_selected()
            dialog.reject()
        QTimer.singleShot(50,inspect); self.window.edit_task(ident)
        self.assertEqual(observed['icons'],[True]*4)
        self.assertEqual((observed['resim'],observed['pdf'],observed['txt']),('resim.png',1,'Türkçe not içeriği'))
        self.assertEqual(observed['docx'],('teklif.docx',True,False,2,1))
        self.assertEqual(self.s.setting('attachment_open_warned','0'),'1')
        self.assertEqual(len(self.s.attachments(task=ident)),4)
        self.s.close_open_copies()

    def test_attachment_right_click_rename_applies_on_save_and_not_on_cancel(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from syncwork.ui import AttachmentPanel
        ident=self.s.save_task({'title':'Resimli iş'},attachments=[{'name':'foto.png','data':sample_image()},{'name':'ikinci.png','data':sample_image()}])
        observed={}
        def answer(text):
            def run():
                box=self.app.activeModalWidget()
                observed.setdefault('selected',box.findChild(QLineEdit).selectedText())
                box.setTextValue(text); box.accept()
            return run
        def rename_by_menu(dialog):
            panel=dialog.findChild(AttachmentPanel)
            panel.select(0)
            point=panel.gallery.visualItemRect(panel.gallery.item(1,1)).center()
            def pick():
                menu=self.app.activePopupWidget()
                observed['menu']=[a.text() for a in menu.actions() if a.text()]
                menu.setActiveAction(next(a for a in menu.actions() if a.text()=='Yeniden Adlandır… (F2)'))
                QTimer.singleShot(50,answer('tatil fotoğrafı'))
                QTest.keyClick(menu,Qt.Key.Key_Return)
            QTimer.singleShot(50,pick)
            panel._menu(point)
            observed['names']=[item['name'] for item in panel.items]
            observed['italic']=panel.gallery.item(1,1).font().italic()
            dialog.submit()
        self.modal(rename_by_menu,lambda:self.window.edit_task(ident))
        self.assertIn('Yeniden Adlandır… (F2)',observed['menu'])
        self.assertEqual(observed['selected'],'ikinci')
        self.assertEqual(observed['names'],['foto.png','tatil fotoğrafı.png'])
        self.assertTrue(observed['italic'])
        self.assertEqual([a['name'] for a in self.s.attachments(task=ident)],['foto.png','tatil fotoğrafı.png'])
        def rename_and_cancel(dialog):
            panel=dialog.findChild(AttachmentPanel)
            panel.select(0)
            QTimer.singleShot(50,answer('vazgeçilecek'))
            panel.rename_selected()
            observed['staged']=panel.items[0]['name']
            dialog.reject()
        self.modal(rename_and_cancel,lambda:self.window.edit_task(ident))
        self.assertEqual(observed['staged'],'vazgeçilecek.png')
        self.assertEqual([a['name'] for a in self.s.attachments(task=ident)],['foto.png','tatil fotoğrafı.png'])

    def test_global_search_attachment_opens_owner(self):
        ident=self.s.save_task({'title':'Sahip iş'},attachments=[{'name':'özel çizim.pdf','data':PDF}])
        self.window.global_search.setText('ozel cizim')
        def click():
            popup=self.app.activeModalWidget()
            grid=popup.findChild(QTableWidget,'global_search_results')
            row=next(i for i in range(grid.rowCount()) if grid.item(i,0).text()=='Ek dosya')
            grid.selectRow(row); grid.cellClicked.emit(row,0)
            popup.reject()
        with patch.object(self.window,'edit_task') as edit:
            QTimer.singleShot(50,click)
            self.window.global_search_popup()
            edit.assert_called_once_with(ident)

    def test_header_click_sorts_by_meaning_and_keeps_row_identity(self):
        from syncwork.ui import TABLE_SORT, Cell, fill_table, selected, table
        grid=table(['Ad','Tarih','Adet','Durum','Boyut']); grid.show()
        fill_table(grid,[(1,['Çelik','10.12.2026 09:00',10,'Tamamlandı',Cell('2 MB',2_000_000)]),
                         (2,['Can','—',2,'Gecikti',Cell('900 kB',900_000)]),
                         (3,['deniz','02.01.2027 08:00',3,'Yapılacak',Cell('10 kB',10_000)]),
                         (4,['BRC-10','01.12.2026 17:00',1,'Devam ediyor',Cell('1 MB',1_000_000)]),
                         (5,['BRC-2','',0,'Beklemede',Cell('5 B',5)])])
        self.assertEqual([grid.item(r,0).text() for r in range(5)],['Çelik','Can','deniz','BRC-10','BRC-2'])
        self.assertEqual(click_header(self.app,grid,0),['BRC-2','BRC-10','Can','Çelik','deniz'])
        dates=click_header(self.app,grid,1)
        self.assertEqual(dates[:3],['01.12.2026 17:00','10.12.2026 09:00','02.01.2027 08:00'])
        self.assertEqual(sorted(dates[3:]),['','—'])
        self.assertEqual(click_header(self.app,grid,2),['0','1','2','3','10'])
        self.assertEqual(click_header(self.app,grid,3),['Gecikti','Yapılacak','Devam ediyor','Beklemede','Tamamlandı'])
        self.assertEqual(click_header(self.app,grid,4),['5 B','10 kB','900 kB','1 MB','2 MB'])
        self.assertEqual(click_header(self.app,grid,4),['2 MB','1 MB','900 kB','10 kB','5 B'])
        grid.selectRow(0)
        self.assertEqual((selected(grid),grid.item(0,0).text()),(1,'Çelik'))
        self.assertEqual(TABLE_SORT[('Ad','Tarih','Adet','Durum','Boyut')][0],4)
        click_header(self.app,grid,4)
        self.assertEqual(grid.horizontalHeader().sortIndicatorSection(),-1)
        self.assertNotIn(('Ad','Tarih','Adet','Durum','Boyut'),TABLE_SORT)

    def test_global_search_sits_in_each_page_button_row(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtWidgets import QPushButton
        self.window.resize(1440,900); self.window.show()
        for index in range(7):
            self.window.show_page(index); self.app.processEvents()
            bar=self.window.search_bar
            self.assertEqual(self.window.content.count(),2,index)   # header and page only: no separate search row
            self.assertTrue(bar.isVisible(),index)
            if index==6:
                self.assertIs(self.window.settings_tabs.cornerWidget(Qt.Corner.TopRightCorner),bar)
                continue
            plus=next(b for b in self.window.body.findChildren(QPushButton) if b.text().startswith('+'))
            gap=abs(plus.mapTo(self.window,QPoint(0,0)).y()-bar.mapTo(self.window,QPoint(0,0)).y())
            self.assertLess(gap,15,index)

    def test_columns_fill_width_and_can_be_widened_with_scrolling(self):
        from syncwork.ui import fill_table, table
        def settle():
            for _ in range(6): self.app.processEvents()
        widths=lambda:[grid.columnWidth(c) for c in range(grid.columnCount())]
        grid=table(['Kısa','Uzun','X']); grid.resize(900,300); grid.show()
        fill_table(grid,[(1,['kısa','oldukça uzun bir proje adı ve açıklaması','x'])]); settle()
        self.assertEqual(sum(widths()),grid.viewport().width())
        self.assertGreater(widths()[1],widths()[0])
        self.assertEqual(grid.horizontalScrollBar().maximum(),0)
        grid.resize(1400,300); settle()
        self.assertEqual(sum(widths()),grid.viewport().width())
        grid.horizontalHeader().resizeSection(0,1600); settle()
        self.assertEqual(grid.columnWidth(0),1600)
        self.assertGreater(sum(widths()),grid.viewport().width())
        self.assertGreater(grid.horizontalScrollBar().maximum(),0)
        grid.horizontalHeader().resizeSection(0,100); settle()
        self.assertEqual(grid.columnWidth(0),100)
        self.assertEqual(sum(widths()),grid.viewport().width())

    def test_tasks_page_sort_survives_refresh_and_clearing_restores_default(self):
        for title,due in [('B işi','2026-12-10'),('A işi','2026-12-01'),('C işi',None)]:
            self.s.save_task({'title':title,'due_at':due})
        self.window.show(); self.window.show_page(1); self.app.processEvents()
        grid=self.window.body.findChild(QTableWidget)
        titles=lambda grid:[grid.item(r,3).text() for r in range(3)]   # status, priority, project, then the task
        default=titles(grid)
        self.assertEqual(default,['C işi','A işi','B işi'])
        click_header(self.app,grid,6)   # due date
        self.assertEqual(titles(grid),['A işi','B işi','C işi'])
        self.window.show_page(1); self.app.processEvents()
        grid=self.window.body.findChild(QTableWidget)
        self.assertEqual(grid.horizontalHeader().sortIndicatorSection(),6)
        self.assertEqual(titles(grid),['A işi','B işi','C işi'])
        grid.horizontalHeader().setSortIndicator(-1,grid.horizontalHeader().sortIndicatorOrder())
        for _ in range(3): self.app.processEvents()
        grid=self.window.body.findChild(QTableWidget)
        self.assertEqual(titles(grid),default)
        self.assertEqual(grid.horizontalHeader().sortIndicatorSection(),-1)

    def test_meeting_attachments_save_once_even_after_intermediate_save(self):
        from PySide6.QtWidgets import QPushButton
        from syncwork.ui import AttachmentPanel
        folder=Path(self.temp.name)
        (folder/'tutanak.txt').write_bytes(b'tutanak'); (folder/'sunum.pdf').write_bytes(PDF)
        def create(dialog):
            dialog.findChild(QLineEdit,'meeting_title').setText('Ekli toplantı')
            with patch('syncwork.ui.QFileDialog.getOpenFileNames',return_value=([str(folder/'tutanak.txt')],'')):
                dialog.findChild(AttachmentPanel).add_files()
            dialog.submit(); dialog.reject()   # Save keeps the meeting window open
        self.modal(create,self.window.edit_meeting)
        meeting=self.s.rows('SELECT id FROM meetings')[0]['id']
        self.assertEqual([a['name'] for a in self.s.attachments(meeting=meeting)],['tutanak.txt'])
        def add_and_export(dialog):
            panel=dialog.findChild(AttachmentPanel)
            self.assertEqual(panel.gallery.rowCount(),1)
            with patch('syncwork.ui.QFileDialog.getOpenFileNames',return_value=([str(folder/'sunum.pdf')],'')):
                panel.add_files()
            export=next(b for b in dialog.findChildren(QPushButton) if b.text()=='Word Çıktısı')
            with patch.object(self.window,'export_meeting'):
                export.click()
            dialog.submit(); dialog.reject()   # Save keeps the meeting window open
        self.modal(add_and_export,lambda:self.window.edit_meeting(meeting))
        self.assertEqual([a['name'] for a in self.s.attachments(meeting=meeting)],['tutanak.txt','sunum.pdf'])
        self.assertEqual(len(stored_files(folder)),2)

    def test_project_attachments_dialog_and_project_tab(self):
        from syncwork.ui import AttachmentPanel
        folder=Path(self.temp.name); (folder/'gereksinim.pdf').write_bytes(PDF)
        def create(dialog):
            dialog.findChild(QLineEdit,'project_name').setText('Ekli proje')
            with patch('syncwork.ui.QFileDialog.getOpenFileNames',return_value=([str(folder/'gereksinim.pdf')],'')):
                dialog.findChild(AttachmentPanel).add_files()
            dialog.submit()
        self.modal(create,self.window.edit_project)
        project=self.s.rows('SELECT id FROM projects')[0]['id']
        self.s.save_task({'title':'Proje işi','project_ids':[project]},attachments=[{'name':'is.txt','data':b'is'}])
        self.window.show_page(3); self.app.processEvents()
        grid=self.window.body.findChild(QTableWidget,'project_attachments')
        self.assertEqual(sorted(grid.item(r,0).text() for r in range(grid.rowCount())),['gereksinim.pdf','is.txt'])
        self.assertEqual(grid.item(0,4).text() if grid.item(0,0).text()=='is.txt' else grid.item(1,4).text(),'İş: Proje işi')

    def test_english_interface_has_no_untranslated_text(self):
        import re
        from PySide6.QtWidgets import QAbstractButton, QComboBox, QLabel, QListWidget, QTabWidget
        from syncwork.ui import apply_language
        apply_language('en')
        turkish=re.compile('[çğıöşüÇĞİÖŞÜ]')
        def leftovers(root):
            found=[]
            for widget in [root,*root.findChildren(object)]:
                values=[]
                if isinstance(widget,(QLabel,QAbstractButton)): values+=[widget.text(),widget.toolTip()]
                if isinstance(widget,QLineEdit): values+=[widget.placeholderText(),widget.toolTip()]
                if isinstance(widget,QComboBox): values+=[widget.itemText(i) for i in range(widget.count())]
                if isinstance(widget,QTabWidget): values+=[widget.tabText(i) for i in range(widget.count())]
                if isinstance(widget,QTableWidget):
                    values+=[widget.horizontalHeaderItem(i).text() for i in range(widget.columnCount()) if widget.horizontalHeaderItem(i)]
                    values+=[widget.item(r,c).text() for r in range(widget.rowCount()) for c in range(widget.columnCount()) if widget.item(r,c)]
                if isinstance(widget,QListWidget): values+=[widget.item(i).text() for i in range(widget.count())]
                if getattr(widget,'isWindow',lambda:False)(): values.append(widget.windowTitle())
                found+=[v for v in values if turkish.search(v.replace('Türkçe',''))]
            return found
        project=self.s.save_project({'name':'Power Board'})
        person=self.s.save_person({'name':'Alex Smith'})
        meeting=self.s.save_meeting({'title':'Design review','meeting_date':'2026-12-03','project_id':project},[person],attachments=[{'name':'minutes.txt','data':b'x'}])
        note=self.s.save_note('Check connector',project,meeting)
        self.s.convert_note(note,KINDS[0])
        task=self.s.save_task({'title':'Schematic review','project_id':project,'due_at':'2026-01-01','kind':KINDS[1],'person_id':person},attachments=[{'name':'data.pdf','data':PDF}])
        self.s.save_task({'title':'Finished','status':'Tamamlandı','project_id':project})
        window=MainWindow(self.s,notifications=False); window.show()
        problems=[]
        try:
            for i in range(7):
                window.show_page(i); self.app.processEvents()
                problems+=leftovers(window)
            for opener in [lambda:window.edit_task(task),window.edit_task,lambda:window.edit_meeting(meeting),lambda:window.edit_project(project),lambda:window.edit_person(person),lambda:window.edit_note(note),window.show_change_log]:
                QTimer.singleShot(50,lambda:(problems.extend(leftovers(self.app.activeModalWidget())),self.app.activeModalWidget().reject()))
                opener()
            window.global_search.setText('review')
            QTimer.singleShot(50,lambda:(problems.extend(leftovers(self.app.activeModalWidget())),self.app.activeModalWidget().reject()))
            window.global_search_popup()
            problems+=leftovers(Login(Path(self.temp.name)/'new.wcal'))
        finally:
            window.timer.stop(); window.hide(); window.deleteLater()
        self.assertEqual(sorted(set(problems)),[])

    def test_language_switch_from_settings_updates_window_and_preference(self):
        from PySide6.QtWidgets import QComboBox
        from syncwork.i18n import load_language
        self.window.show_page(6)
        choice=self.window.body.findChild(QComboBox,'language_choice')
        choice.setCurrentIndex(choice.findData('en')); self.app.processEvents()
        self.assertEqual([b.text() for b in self.window.nav][:2],['Overview','Tasks'])
        self.assertEqual(self.window.nav[-1].text(),'Settings')
        self.assertEqual(load_language(Path(self.temp.name)),'en')
        self.window.show_page(1)
        self.assertEqual([self.window.body.findChild(QTableWidget).horizontalHeaderItem(c).text() for c in range(9)],
                         ['Status','Priority','Project','Task','Discipline','Responsible','Due Date','Opened','Closed'])
        self.window.show_page(6)
        choice=self.window.body.findChild(QComboBox,'language_choice')
        choice.setCurrentIndex(choice.findData('tr')); self.app.processEvents()
        self.assertEqual(self.window.nav[0].text(),'Genel Bakış')
        self.assertEqual(load_language(Path(self.temp.name)),'tr')

    def test_user_manual_opens_with_f1_in_both_languages_and_images_exist(self):
        import re
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QTextBrowser
        from syncwork.ui import MANUAL_DIR, apply_language
        for code,heading in [('tr','Kullanım Kılavuzu'),('en','User Guide')]:
            html=(MANUAL_DIR/f'{code}.html').read_text(encoding='utf-8')
            images=re.findall(r'<img src="([^"]+)"',html)
            self.assertGreaterEqual(len(images),10)
            self.assertEqual([src for src in images if not (MANUAL_DIR/src).is_file()],[])
            self.assertTrue(all(f'/{code}/' in src for src in images if src.startswith('images/')))   # screenshots per language
            self.assertIn('../assets/syncwork-logo.svg',images)   # the logo is shared
            self.assertEqual(sorted(set(re.findall(r'href="#(\w+)"',html))-set(re.findall(r'<a name="(\w+)"',html))),[])
            apply_language(code)
            window=MainWindow(self.s,notifications=False); window.show(); window.activateWindow(); self.app.processEvents()
            try:
                QTest.keyClick(window,Qt.Key.Key_F1); self.app.processEvents()
                self.assertEqual(window.page_index,6)
                browser=window.body.findChild(QTextBrowser,'user_manual')
                self.assertTrue(browser.isVisible())
                self.assertIn(heading,browser.toPlainText())
            finally:
                window.timer.stop(); window.hide(); window.deleteLater()


if __name__=='__main__':
    unittest.main()
