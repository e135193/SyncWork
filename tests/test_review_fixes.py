"""Regression tests for the bugs found in the December 2026 code review, and the enhancements made with them."""
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')

from PySide6.QtCore import QDate, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QTableWidget, QTextEdit

from syncwork.attachments import MissingAttachmentsError, OLE_SIGNATURE, _remove_tree, decode_text, inspect_file
from syncwork.i18n import set_language
from syncwork.service import KINDS, Service, folded, shown_date
from syncwork.storage import Vault, remove_leftovers
from syncwork.ui import CheckCombo, MainWindow, ProjectPicker, configure_app, fill_table, show_text, table

PASSWORD='Test-password-123!'
SVG=b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" width="40" height="20" viewBox="0 0 40 20"><rect width="40" height="20" fill="#008b80"/></svg>'
STEP=b'ISO-10303-21;\nHEADER;\nFILE_NAME(\'parca.step\');\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n'


def stored_files(root):
    """File ids of the records in the attachment pack(s) of the vaults in `root`."""
    from syncwork.attachments import scan_pack
    ids=[]
    for pack in sorted(Path(root).glob('*.attachments.bin')):
        with pack.open('rb') as stream:
            ids+=list(scan_pack(stream,pack.stat().st_size)[0])
    return sorted(ids)


class ServiceFixTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.path=self.root/'test.wcal'
        self.vault=Vault(self.path,PASSWORD,create=True)
        self.s=Service(self.vault)

    def tearDown(self):
        set_language('tr')
        self.s.close_open_copies()
        self.vault.close()
        self.temp.cleanup()

    def test_a_meeting_is_held_on_the_days_from_its_date_to_its_end(self):
        from syncwork.service import held_on
        m=lambda **f:{'meeting_date':'2027-01-04','meeting_time':'09:00','end_at':'2027-01-04T09:30','all_day':0,'calendar_cancelled':0,**f}
        days=lambda meeting:[held_on(meeting,f'2027-01-0{d}') for d in (3,4,5,6)]
        self.assertEqual(days(m()),[False,True,False,False])
        self.assertEqual(days(m(end_at='')),[False,True,False,False])   # no end: its own day
        self.assertEqual(days(m(all_day=1,meeting_time='',end_at='2027-01-06')),[False,True,True,False])   # the end date is excluded
        self.assertEqual(days(m(meeting_time='23:00',end_at='2027-01-05T00:00')),[False,True,False,False])   # ends at midnight
        self.assertEqual(days(m(meeting_time='23:00',end_at='2027-01-05T01:00')),[False,True,True,False])   # runs past midnight
        self.assertEqual(days(m(end_at='bozuk')),[False,True,False,False])
        self.assertFalse(held_on(m(calendar_cancelled=1),'2027-01-04'))
        saved=self.s.get('meetings',self.s.save_meeting({'title':'Tüm gün','meeting_date':'2027-01-04','all_day':True}))
        self.assertEqual(days(saved),[False,True,False,False])

    def test_task_progress_is_saved_kept_logged_and_added_to_older_vaults(self):
        from syncwork.storage import SCHEMA_VERSION, migrate
        from syncwork.ui import change_lines
        task=self.s.save_task({'title':'Gömülü yazılım','status':'Devam ediyor','progress':40})
        self.assertEqual(self.s.get('tasks',task)['progress'],40)
        self.s.save_task({'status':'Beklemede'},task)   # other changes keep it
        self.assertEqual(self.s.get('tasks',task)['progress'],40)
        for wrong in (101,-5,'50',True,4.5):
            with self.assertRaises(ValueError): self.s.save_task({'progress':wrong},task)
        self.assertEqual(self.s.get('tasks',self.s.copy_task(task))['progress'],0)   # a copy starts again at 0
        self.s.save_task({'status':'Devam ediyor','progress':75},task)
        changes=[c for r in self.s.change_log()[0] for c in r['changes'] if c['f']=='progress']
        self.assertEqual(changes,[{'f':'progress','o':40,'n':75},{'f':'progress','n':40}])   # newest first; a copy at 0 logs nothing
        self.assertEqual(change_lines('İş',changes),['% İlerleme: %40 → %75','% İlerleme: %40'])
        set_language('en')
        self.assertEqual(change_lines('İş',changes[:1]),['% Progress: 40% → 75%'])
        # a vault of schema 14 gets the column, at 0, at the next sign-in
        conn=self.vault.conn
        conn.execute('ALTER TABLE tasks DROP COLUMN progress'); conn.execute("UPDATE metadata SET value='14' WHERE key='schema'")
        migrate(conn)
        self.assertEqual((self.s.get('tasks',task)['progress'],conn.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()[0]),(0,SCHEMA_VERSION))

    def test_meeting_time_is_normalized_and_errors_are_translated(self):
        meeting=lambda time,**extra:self.s.get('meetings',self.s.save_meeting({'title':'T','meeting_date':'2026-12-03','meeting_time':time,**extra}))['meeting_time']
        self.assertEqual([meeting('9:30'),meeting('9.05'),meeting(' 14:00 '),meeting('')],['09:30','09:05','14:00',''])
        with self.assertRaisesRegex(ValueError,'SS:DD'): meeting('9-30')
        with self.assertRaisesRegex(ValueError,'tarihi geçersiz'): self.s.save_meeting({'title':'T','meeting_date':'03.12.2026'})
        # times now sort correctly as strings
        self.assertEqual([m['meeting_time'] for m in self.s.meetings()][:2],['14:00','09:30'])

    def test_compaction_heals_stale_positions_first(self):
        task=self.s.save_task({'title':'Ekli'},attachments=[{'name':f'{n}.txt','data':n.encode()*400_000} for n in 'abc'])
        files=self.s.attachments(task=task)
        self.s.save_task({},task,attachments=[{'id':files[0]['id']},{'id':files[2]['id']}])   # b becomes garbage
        self.s.compact_attachments()
        # positions as if a compaction had replaced the pack but the vault write failed: every record looks absent
        with self.vault.transaction():
            self.s.db.execute('UPDATE attachments SET pack_offset=pack_offset+7')
        self.s.compact_attachments()
        self.assertEqual(self.s.verify_attachments(),dict(ok=2,missing=[],damaged=[]))

    def test_excel_import_prefers_email_and_keeps_known_values(self):
        from openpyxl import Workbook
        a=self.s.save_person({'name':'Ayşe Kaya','email':'a@x.test','company':'ACME','role':'Mühendis'})
        b=self.s.save_person({'name':'Ayşe K.','email':'ayse@y.test','company':'Beta','role':'Şef'})
        book=Workbook(); sheet=book.active
        sheet.append(['Adı Soyadı','E-mail','Firma / Bölüm','Unvan'])
        sheet.append(['Ayşe Kaya','ayse@y.test',None,None])
        path=self.root/'kisiler.xlsx'; book.save(path); book.close()
        self.assertEqual(self.s.import_excel(path),{'inserted':0,'updated':1,'skipped':0})
        self.assertEqual({k:self.s.get('people',b)[k] for k in ('name','email','company','role')},
                         {'name':'Ayşe Kaya','email':'ayse@y.test','company':'Beta','role':'Şef'})
        self.assertEqual(self.s.get('people',a)['company'],'ACME')

    def test_folding_ignores_all_accents_and_keeps_offsets(self):
        self.assertEqual(folded('Kâğıt İŞLEMİ ılık'),'kagit islemi ilik')
        for text in ['Kâğıt','İstanbul','ẞtraße','ﬁle']:
            self.assertEqual(len(folded(text)),len(text))
        self.s.save_task({'title':'Kâğıt siparişi','description':'Uzun bir açıklama: KAĞIT ve mürekkep'})
        results=self.s.search_all('kagit')
        self.assertEqual([r['field'] for r in results],['Başlık'])
        self.assertEqual(self.s.search_all('murekkep')[0]['snippet'][-8:],'mürekkep')

    def test_search_finds_statuses_as_shown_and_dates_as_listed(self):
        self.s.save_task({'title':'Rapor','status':'Tamamlandı','due_at':'2026-12-03T17:00'})
        self.assertEqual([r['field'] for r in self.s.search_all('03.12.2026')],['Son tarih'])
        self.assertEqual(self.s.search_all('03.12.2026')[0]['snippet'],'03.12.2026 17:00')
        self.assertEqual(len(self.s.search_all('2026-12-03')),1)
        set_language('en')
        hits=self.s.search_all('done')
        self.assertEqual([(r['field'],r['snippet']) for r in hits],[('Durum','Done')])
        self.assertEqual(self.s.search_all('tamamland'),[])   # the English interface shows no Turkish status

    def test_word_export_is_safe_and_complete(self):
        from docx import Document
        project=self.s.save_project({'name':'Güç Kartı'})
        meeting=self.s.save_meeting({'title':'Toplantı\x0b','meeting_date':'2026-12-03','meeting_time':'9:30','meeting_notes':'Not\x01 metni','project_ids':[project]})
        task=self.s.convert_note(self.s.save_note('Bağlantılı iş\nayrıntı satırı',meeting=meeting),KINDS[0])
        self.s.save_task({'due_at':'2026-12-05T17:00'},task)
        target=self.root/'cikti.docx'; self.s.export_word(meeting,target)
        text='\n'.join(p.text for p in Document(target).paragraphs)
        for expected in ['Tarih: 03.12.2026','Saat: 09:30','Projeler: Güç Kartı','Not metni','Bağlantılı iş — Ben — 05.12.2026 17:00']:
            self.assertIn(expected,text)
        self.assertEqual(self.s.get('tasks',task)['title'],'Bağlantılı iş')   # the note's first line

    def test_unreadable_files_give_translated_errors(self):
        bad=self.root/'bozuk.db'; bad.write_bytes(b'not a database at all'*100)
        with self.assertRaisesRegex(ValueError,'SQLite veritabanı değil'): self.s.import_legacy(bad)
        task=self.s.save_task({'title':'Yedekli'},attachments=[{'name':'a.txt','data':b'x'*5000}])
        backup=self.root/'yedek.wcalbak'; self.s.backup(backup)
        cut=self.root/'kesik.wcalbak'; cut.write_bytes(backup.read_bytes()[:-40])
        with self.assertRaisesRegex(ValueError,'okunamadı'): self.s.restore_backup(cut,PASSWORD)
        self.assertEqual(self.s.get('tasks',task)['title'],'Yedekli')

    def test_delete_records_keeps_what_belongs_to_others(self):
        project=self.s.save_project({'name':'P'})
        meeting=self.s.save_meeting({'title':'M','meeting_date':'2026-12-03','project_ids':[project]},attachments=[{'name':'m.txt','data':b'meeting'}])
        note=self.s.save_note('Not',meeting=meeting,project_ids=[project])
        task=self.s.convert_note(note,KINDS[0])
        self.s.save_task({},task,attachments=[{'name':'t.txt','data':b'task'}])
        self.s.delete_meeting(meeting)
        self.assertIsNone(self.s.get('meetings',meeting))
        self.assertEqual((self.s.get('notes',note)['meeting_id'],self.s.get('tasks',task)['meeting_id']),(None,None))
        self.assertEqual([a['name'] for a in self.s.rows('SELECT name FROM attachments')],['t.txt'])
        self.s.delete_note(note)
        self.assertEqual((self.s.get('notes',note),self.s.get('tasks',task)['note_id']),(None,None))
        self.s.delete_task(task)
        self.assertEqual(self.s.rows('SELECT * FROM tasks')+self.s.rows('SELECT * FROM attachments')+self.s.rows('SELECT * FROM task_projects'),[])
        with self.assertRaisesRegex(ValueError,'Kayıt bulunamadı'): self.s.delete_task(task)
        self.s.collect_garbage(compact_min=0,compact_ratio=0)
        self.assertEqual(stored_files(self.root),[])
        self.assertEqual(self.s.db.execute('PRAGMA foreign_key_check').fetchall(),[])

    def test_schema_nine_gets_the_area_column(self):
        from syncwork.storage import SCHEMA_VERSION
        task=self.s.save_task({'title':'Eski iş'})
        with self.vault.transaction():
            self.s.db.execute('ALTER TABLE tasks DROP COLUMN area')
            self.s.db.execute("UPDATE metadata SET value='9' WHERE key='schema'")
        backup=self.root/'v9.wcal'; self.vault.backup(backup)
        self.s=Service(self.vault)
        self.assertEqual(self.s.get('tasks',task)['area'],'')
        self.assertEqual(self.s.db.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()[0],SCHEMA_VERSION)
        self.s.save_task({'area':'Yazılım'},task)
        self.s.restore_backup(backup,PASSWORD)     # an older backup is upgraded the same way
        self.assertEqual(self.s.get('tasks',task)['area'],'')

    def test_schema_seven_gets_the_resolution_column(self):
        from syncwork.storage import SCHEMA_VERSION
        task=self.s.save_task({'title':'Eski iş','status':'Tamamlandı'})
        with self.vault.transaction():
            self.s.db.execute('ALTER TABLE tasks DROP COLUMN resolution')
            self.s.db.execute("UPDATE metadata SET value='7' WHERE key='schema'")
        backup=self.root/'v7.wcal'; self.vault.backup(backup)
        self.s=Service(self.vault)
        self.assertEqual(self.s.get('tasks',task)['resolution'],'')
        self.assertEqual(self.s.db.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()[0],SCHEMA_VERSION)
        self.s.save_task({'resolution':'Bitti.'},task)
        self.s.restore_backup(backup,PASSWORD)     # an older backup is upgraded the same way
        self.assertEqual(self.s.get('tasks',task)['resolution'],'')

    def test_task_modes_for_due_today_and_overdue(self):
        from syncwork.service import now
        today=now().date().isoformat()
        self.s.save_task({'title':'Bugün','due_at':today+'T23:59'})
        self.s.save_task({'title':'Geçmiş','due_at':'2026-01-01T09:00'})
        self.s.save_task({'title':'Bitmiş','due_at':'2026-01-01T09:00','status':'Tamamlandı'})
        self.assertEqual([t['title'] for t in self.s.tasks(mode='Bugün Son Gün')],['Bugün'])
        self.assertEqual([t['title'] for t in self.s.tasks(mode='Geciken')],['Geçmiş'])

    def test_copy_task_makes_a_fresh_copy_with_attachments(self):
        project=self.s.save_project({'name':'P'}); ali=self.s.save_person({'name':'Ali'})
        meeting=self.s.save_meeting({'title':'M','meeting_date':'2026-12-03'})
        original=self.s.convert_note(self.s.save_note('Not',meeting=meeting),KINDS[0])
        self.s.save_task({'title':'Çizim','project_ids':[project],'kind':KINDS[1],'person_id':ali,'priority':'Yüksek','due_at':'2026-12-10T17:00',
                          'description':'Ayrıntı','status':'Tamamlandı','resolution':'Bitti','pinned':True},original,
                         attachments=[{'name':'a.txt','data':b'birinci'},{'name':'b.txt','data':b'ikinci'}])
        broken=next(a for a in self.s.attachments(task=original) if a['name']=='b.txt')
        with self.vault.transaction():
            self.s.db.execute('UPDATE attachments SET pack_offset=pack_offset+1 WHERE id=?',(broken['id'],))   # its data cannot be read
        with patch.object(self.s,'_heal',return_value=0):
            copy=self.s.copy_task(original)
        old,new=self.s.get('tasks',original),self.s.get('tasks',copy)
        same=('project_ids','kind','person_id','priority','due_at','description','meeting_id')
        self.assertEqual({k:new[k] for k in same},{k:old[k] for k in same})
        self.assertEqual((new['title'],new['status'],new['pinned'],new['resolution'],new['note_id'],new['completed_at']),('Çizim (kopya)','Yapılacak',0,'',None,None))
        files=self.s.attachments(task=copy)
        self.assertEqual([f['name'] for f in files],['a.txt'])
        self.assertEqual(self.s.attachment_data(files[0]['id']),b'birinci')
        self.assertEqual(len(self.s.attachments(task=original)),2)   # the original is unchanged
        with self.assertRaisesRegex(ValueError,'Kayıt bulunamadı'): self.s.copy_task(9999)

    def test_shown_date(self):
        self.assertEqual([shown_date('2026-12-03T09:30'),shown_date('2026-12-03'),shown_date(''),shown_date('dün')],['03.12.2026 09:30','03.12.2026','','dün'])

    def test_attachment_descriptions(self):
        from syncwork.service import ATTACHMENT_NOTE_MAX
        task=self.s.save_task({'title':'Kart'},attachments=[{'name':'şema.txt','data':b'abc','description':'Müşteri  onaylı\n Rev B '}])
        first=self.s.attachments(task=task)[0]
        self.assertEqual(first['description'],'Müşteri onaylı Rev B')   # one line, white space collapsed
        self.s.save_task({'title':'Kart'},task,attachments=[{'id':first['id'],'description':'Rev C'},{'name':'yeni.txt','data':b'x'}])
        self.assertEqual([(a['name'],a['description']) for a in self.s.attachments(task=task)],[('şema.txt','Rev C'),('yeni.txt','')])
        self.s.save_task({'title':'Kart'},task,attachments=[{'id':a['id']} for a in self.s.attachments(task=task)])   # no description given: kept
        self.assertEqual(self.s.attachments(task=task)[0]['description'],'Rev C')
        with self.assertRaises(ValueError):
            self.s.save_task({'title':'Kart'},task,attachments=[{'id':first['id'],'description':'x'*(ATTACHMENT_NOTE_MAX+1)}])
        self.assertEqual(self.s.describe_attachment(first['id'],'  Kalibrasyon   raporu '),'Kalibrasyon raporu')   # lists without Save
        project=self.s.save_project({'name':'P'})
        self.s.save_task({'title':'Kart','project_ids':[project]},task)
        self.assertEqual([a['description'] for a in self.s.project_attachments(project)],['','Kalibrasyon raporu'])
        found=[(r['kind'],r['field'],r['title']) for r in self.s.search_all('kalibrasyon')]
        self.assertEqual(found,[('Ek dosya','Açıklama','şema.txt')])
        copy=self.s.copy_task(task)
        self.assertEqual([a['description'] for a in self.s.attachments(task=copy)],['Kalibrasyon raporu',''])
        with self.assertRaises(ValueError): self.s.describe_attachment(9999,'x')

    def test_info_notes_have_attachments(self):
        project=self.s.save_project({'name':'Güç Kartı'})
        note=self.s.save_note('Ölçüm sonuçları\nayrıntılar',project_ids=[project],attachments=[{'name':'olcum.csv','data':b'V;A\n12;3\n','description':'İlk ölçüm'}])
        files=self.s.attachments(note=note)
        self.assertEqual([(a['name'],a['description']) for a in files],[('olcum.csv','İlk ölçüm')])
        self.assertEqual(self.s.attachment_data(files[0]['id']),b'V;A\n12;3\n')
        self.s.save_note('Ölçüm sonuçları',ident=note,project_ids=[project])   # attachments=None keeps them
        self.assertEqual(len(self.s.attachments(note=note)),1)
        listed=self.s.project_attachments(project)   # the project's Files tab lists them with the note as source
        self.assertEqual([(a['name'],a['note_id'],a['note_body']) for a in listed],[('olcum.csv',note,'Ölçüm sonuçları')])
        found=[r for r in self.s.search_all('ilk ölçüm') if r['kind']=='Ek dosya']
        self.assertEqual([(r['title'],r['note_id']) for r in found],[('olcum.csv',note)])
        self.s.describe_attachment(files[0]['id'],'Tekrar ölçüldü')
        changes=[c for c in self.s.change_log()[0][0]['changes'] if c['f']=='attachments']
        self.assertEqual(changes,[{'f':'attachments','chg':[['olcum.csv — İlk ölçüm','olcum.csv — Tekrar ölçüldü']]}])
        self.s.delete_note(note)   # the attachments go with the note
        self.assertEqual(self.s.db.execute('SELECT COUNT(*) FROM attachments').fetchone()[0],0)

    def test_schema_16_builds_the_attachments_table_again_for_info_notes(self):
        from syncwork.storage import ATTACHMENTS_TABLE, SCHEMA_VERSION, has_column, has_table
        task=self.s.save_task({'title':'Eski iş'},attachments=[{'name':'a.txt','data':b'a','description':'not'},{'name':'v.zip','data':b'PK\x05\x06'+bytes(18)}])
        self.s.save_meeting({'title':'Eski toplantı','meeting_date':'2026-12-01'},attachments=[{'name':'b.txt','data':b'b'}])
        self.s.save_project({'name':'Eski proje'},attachments=[{'name':'c.txt','data':b'c'}])
        conn=self.vault.conn
        first,hidden=[a['id'] for a in self.s.attachments(task=task)]
        old=ATTACHMENTS_TABLE.replace(' note_id INTEGER REFERENCES notes(id) ON DELETE CASCADE,','').replace('+(note_id IS NOT NULL)','')
        self.assertNotEqual(old,ATTACHMENTS_TABLE)
        with self.vault.transaction():   # the table as schema 15 had it, with a hidden STEP-views row pointing at its file
            conn.execute('UPDATE attachments SET views_of=? WHERE id=?',(first,hidden))
            columns=','.join(r[1] for r in conn.execute('PRAGMA table_info(attachments)') if r[1]!='note_id')
            conn.execute('ALTER TABLE attachments RENAME TO attachments_16')
            conn.execute(old)
            conn.execute(f'INSERT INTO attachments({columns}) SELECT {columns} FROM attachments_16')
            conn.execute('DROP TABLE attachments_16')
            conn.execute("UPDATE metadata SET value='15' WHERE key='schema'")
        self.assertFalse(has_column(conn,'attachments','note_id'))
        before=self.s.rows('SELECT * FROM attachments ORDER BY id')
        self.s=Service(self.vault)   # signing in again migrates
        self.assertEqual(conn.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()[0],SCHEMA_VERSION)
        after=self.s.rows('SELECT * FROM attachments ORDER BY id')
        self.assertEqual([{k:v for k,v in row.items() if k!='note_id'} for row in after],before)   # every row, unchanged
        self.assertFalse(has_table(conn,'attachments_old'))
        indexes={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='attachments'")}
        self.assertLessEqual({'attachments_task','attachments_meeting','attachments_project','attachments_note','attachments_views'},indexes)
        backup=Vault(self.path.with_name('test.before-note-attachments.wcal'),PASSWORD)   # the vault as it was
        try: self.assertEqual(backup.conn.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()[0],'15')
        finally: backup.close()
        self.assertEqual(self.s.attachment_data(first),b'a')
        note=self.s.save_note('Yeni not',attachments=[{'name':'d.txt','data':b'd'}])
        self.assertEqual([a['name'] for a in self.s.attachments(note=note)],['d.txt'])
        self.s.delete_task(task)   # the links work as before: the hidden row goes with its file
        self.assertEqual(self.s.db.execute('SELECT COUNT(*) FROM attachments WHERE id IN (?,?)',(first,hidden)).fetchone()[0],0)

    def test_schema_11_adds_the_description_column(self):
        from syncwork.storage import SCHEMA_VERSION, has_column, migrate
        self.s.save_task({'title':'Eski'},attachments=[{'name':'eski.txt','data':b'eski'}])
        conn=self.vault.conn
        conn.execute("ALTER TABLE attachments DROP COLUMN description"); conn.execute("UPDATE metadata SET value='10' WHERE key='schema'")
        migrate(conn)
        self.assertTrue(has_column(conn,'attachments','description'))
        self.assertEqual(conn.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()[0],SCHEMA_VERSION)
        self.assertEqual([(a['name'],a['description']) for a in self.s.attachments(task=self.s.tasks()[0]['id'])],[('eski.txt','')])

    def test_attachments_may_be_up_to_100_mb(self):
        from syncwork.attachments import MAX_ATTACHMENT_BYTES
        self.assertEqual(MAX_ATTACHMENT_BYTES,100*1024*1024)
        big=b'olcum;deger'+bytes([10])   # one CSV line
        big*=60*1024*1024//len(big)   # about 60 MB: over the old 50 MB limit
        task=self.s.save_task({'title':'Büyük ölçüm'},attachments=[{'name':'olcum.csv','data':big}])
        row=self.s.attachments(task=task)[0]
        self.assertEqual((row['size'],len(self.s.attachment_data(row['id']))),(len(big),len(big)))   # stored in the pack and read back
        with self.assertRaises(ValueError) as caught: inspect_file('cok-buyuk.txt',b'a'*(MAX_ATTACHMENT_BYTES+1))
        self.assertIn('100 MB',str(caught.exception))

    def test_zip_7z_and_rar_archives_are_attachments(self):
        import io, zipfile
        from syncwork.attachments import type_label
        buffer=io.BytesIO()
        with zipfile.ZipFile(buffer,'w') as archive: archive.writestr('rapor.txt','içerik')
        files={'paket.zip':buffer.getvalue(),'yedek.7z':bytes.fromhex('377abcaf271c0004')+bytes(24),
               'cizimler.rar':bytes.fromhex('526172211a070100')+bytes(16),'eski.rar':bytes.fromhex('526172211a0700')+bytes(16)}
        task=self.s.save_task({'title':'Arşivler'},attachments=[{'name':n,'data':d} for n,d in files.items()])
        saved={a['name']:a for a in self.s.attachments(task=task)}
        self.assertEqual(set(saved),set(files))
        self.assertEqual({type_label(n) for n in files},{'Arşiv'})
        for name,data in files.items():
            self.assertEqual(self.s.attachment_data(saved[name]['id']),data)   # stored encrypted and read back unchanged
        for name in ('sahte.zip','sahte.7z','sahte.rar'):
            with self.assertRaises(ValueError): inspect_file(name,b'not an archive at all')

    def test_project_folder_is_saved_kept_and_checked(self):
        from syncwork.storage import has_column, migrate
        b=chr(92)   # a backslash
        folder='C:'+b+'Projeler'+b+'BRA-13000'
        ident=self.s.save_project({'name':'BRA','folder':' "'+folder+'" '})   # as Explorer's "Copy as path" gives it
        self.assertEqual(self.s.get('projects',ident)['folder'],folder)
        self.s.save_project({'name':'BRA','active':False},ident)   # saved without a folder (e.g. made inactive): kept
        self.assertEqual(self.s.get('projects',ident)['folder'],folder)
        share=b+b+'sunucu'+b+'pay'+b+'BRA'
        self.s.save_project({'name':'BRA','folder':share},ident)
        self.assertEqual(self.s.get('projects',ident)['folder'],share)
        with self.assertRaises(ValueError): self.s.save_project({'name':'BRA','folder':'Projeler'+b+'BRA'},ident)   # not a full path
        conn=self.vault.conn
        conn.execute('ALTER TABLE projects DROP COLUMN folder'); conn.execute("UPDATE metadata SET value='12' WHERE key='schema'")
        migrate(conn)   # schema 12 -> 13 adds the column back, empty
        self.assertTrue(has_column(conn,'projects','folder'))
        self.assertEqual(self.s.get('projects',ident)['folder'],'')


class StorageFixTests(unittest.TestCase):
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

    def test_backup_with_a_damaged_attachment_restores_the_rest(self):
        task=self.s.save_task({'title':'İş'},attachments=[{'name':'iyi.txt','data':b'good'*100},{'name':'bozuk.txt','data':b'bad'*100}])
        bad=next(a for a in self.s.rows('SELECT * FROM attachments') if a['name']=='bozuk.txt')
        pack=self.vault.attachment_store.path
        data=bytearray(pack.read_bytes()); data[bad['pack_offset']+bad['pack_length']-1]^=1; pack.write_bytes(bytes(data))
        backup=self.root/'yedek.wcalbak'
        self.assertEqual({k:v for k,v in self.s.backup(backup).items() if k!='size'},{'attachments':1,'missing':1})
        with tempfile.TemporaryDirectory() as other:
            vault=Vault(Path(other)/'yeni.wcal',PASSWORD,create=True)
            try:
                fresh=Service(vault)
                with self.assertRaises(MissingAttachmentsError): fresh.restore_backup(backup,PASSWORD)
                self.assertEqual(fresh.restore_backup(backup,PASSWORD,allow_missing=True)['missing'],1)
                self.assertEqual(fresh.get('tasks',task)['title'],'İş')
                self.assertEqual(fresh.verify_attachments(),dict(ok=1,missing=['bozuk.txt'],damaged=[]))
            finally: vault.close()

    def test_restore_reuses_intact_local_records(self):
        self.s.save_task({'title':'İş'},attachments=[{'name':'a.txt','data':b'a'*200_000}])
        backup=self.root/'yedek.wcalbak'; self.s.backup(backup)
        size=self.vault.attachment_store.size()
        self.s.restore_backup(backup,PASSWORD)
        self.assertEqual(self.vault.attachment_store.size(),size)   # not appended a second time
        self.assertEqual(self.s.verify_attachments()['ok'],1)

    def test_new_vault_sets_an_orphaned_attachment_file_aside(self):
        self.s.save_task({'title':'İş'},attachments=[{'name':'a.txt','data':b'veri'}])
        self.s.close_open_copies(); self.vault.close()
        self.path.rename(self.root/'tasindi.wcal')   # the vault is moved away; its pack stays
        self.vault=Vault(self.path,PASSWORD,create=True)
        self.s=Service(self.vault); self.s.collect_garbage(compact_min=0,compact_ratio=0)
        orphans=list(self.root.glob('test.attachments.bin.orphan-*'))
        self.assertEqual(len(orphans),1)
        self.assertFalse(self.vault.attachment_store.path.exists())
        # moving it back next to the old vault brings the attachment back
        self.s.close_open_copies(); self.vault.close()
        orphans[0].rename(self.root/'tasindi.attachments.bin')
        self.vault=Vault(self.root/'tasindi.wcal',PASSWORD); self.s=Service(self.vault)
        self.assertEqual(self.s.verify_attachments()['ok'],1)

    def test_backup_never_overwrites_the_vaults_own_files(self):
        self.s.save_task({'title':'İş'},attachments=[{'name':'a.txt','data':b'veri'}])
        for target in [self.path,self.vault.attachment_store.path,self.root/'preferences.json']:
            with self.assertRaises(ValueError): self.s.backup(target)
        self.assertEqual(self.s.verify_attachments()['ok'],1)

    def test_leftover_temporary_files_are_removed(self):
        for name in ['.encrypted-abc','.backup-xyz']: (self.root/name).write_bytes(b'x')
        (self.root/'keep.txt').write_bytes(b'x')
        self.assertEqual(remove_leftovers(self.root),2)
        self.assertEqual(sorted(p.name for p in self.root.iterdir() if p.name.startswith(('.','keep'))),['keep.txt'])

    def test_office_files_that_are_encrypted_or_html_are_accepted(self):
        for name,data in [('sifreli.docx',OLE_SIGNATURE+b' encrypted'),('sifreli.xlsx',OLE_SIGNATURE+b' encrypted'),
                          ('web.doc',b'<html><body>x</body></html>'),('web.doc',b'MIME-Version: 1.0\r\n'),('web.xls',b'mime-version: 1.0')]:
            self.assertEqual(inspect_file(name,data)['kind'],'Dosya')
        with self.assertRaises(ValueError): inspect_file('program.docx',b'MZ\x90\x00')

    def test_cut_utf8_text_still_decodes(self):
        text='şğüöçı'*10
        self.assertEqual(decode_text(text.encode('utf-8')[:-1]),text[:-1])
        self.assertEqual(decode_text('Türkçe'.encode('cp1254')),'Türkçe')

    def test_step_and_svg_attachments_are_accepted_and_checked(self):
        from syncwork.attachments import dialog_filter, type_label
        QApplication.instance() or QApplication([])   # SVG drawing needs Qt's GUI side
        svg=inspect_file('cizim.svg',SVG)
        self.assertEqual((svg['kind'],svg['format'],svg['width'],svg['height']),('Resim','svg',40,20))
        self.assertTrue(svg['thumbnail'])
        huge=SVG.replace(b'width="40" height="20"',b'width="40000" height="20000"')   # vector size is no pixel limit
        self.assertEqual(inspect_file('plan.svg',huge)['kind'],'Resim')
        for name in ['parca.step','PARCA.STP','bom-ile.stp']:
            self.assertEqual((inspect_file(name,STEP)['kind'],type_label(name)),('Dosya','CAD'))
        self.assertEqual(inspect_file('bomlu.step',b'\xef\xbb\xbf\r\n'+STEP)['kind'],'Dosya')
        for name,data in [('sahte.svg',b'<html>not svg</html>'),('sahte.step',b'solid model\nendsolid'),('program.stp',b'MZ\x90\x00')]:
            with self.assertRaises(ValueError): inspect_file(name,data)
        self.assertIn('*.svg',dialog_filter()); self.assertIn('*.step *.stp',dialog_filter())
        task=self.s.save_task({'title':'Model'},attachments=[{'name':'cizim.svg','data':SVG},{'name':'parca.step','data':STEP}])
        self.assertEqual([self.s.attachment_data(a['id']) for a in self.s.attachments(task=task)],[SVG,STEP])

    @unittest.skipUnless(sys.platform=='win32','Windows keeps open files locked')
    def test_removing_temp_copies_skips_a_locked_file(self):
        folder=self.root/'kopyalar'; folder.mkdir()
        for name in ['a.txt','b.txt']: (folder/name).write_bytes(b'x')
        with open(folder/'a.txt','rb'):
            _remove_tree(folder)
            self.assertEqual([p.name for p in folder.iterdir()],['a.txt'])
        _remove_tree(folder)
        self.assertFalse(folder.exists())


class UIFixTests(unittest.TestCase):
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

    def modal(self,action,opener,delay=50):
        QTimer.singleShot(delay,lambda:action(self.app.activeModalWidget()))
        opener()

    def test_info_note_window_adds_and_removes_attachments(self):
        from syncwork.ui import AttachmentPanel
        folder=Path(self.temp.name)/'kaynak'; folder.mkdir()
        (folder/'olcum.txt').write_bytes(b'12 V')
        project=self.s.save_project({'name':'Güç Kartı'})
        seen={}
        def add(dialog):
            dialog.findChild(QTextEdit).setPlainText('Ölçüm notu')
            panel=dialog.findChild(AttachmentPanel,'note_attachments')
            with patch('syncwork.ui.QFileDialog.getOpenFileNames',return_value=([str(folder/'olcum.txt')],'')):
                panel.add_files()
            dialog.submit()
        self.modal(add,lambda:self.window.edit_note(projects=[project]))
        note=self.s.notes()[0]['id']
        self.assertEqual([a['name'] for a in self.s.attachments(note=note)],['olcum.txt'])
        def remove(dialog):
            panel=dialog.findChild(AttachmentPanel,'note_attachments')
            seen['listed']=[panel.gallery.item(r,AttachmentPanel.NAME).text() for r in range(panel.gallery.rowCount())]
            panel.select(0)
            with patch('syncwork.ui.QMessageBox.question',return_value=QMessageBox.StandardButton.Yes):
                panel.remove_selected()
            dialog.submit()
        self.modal(remove,lambda:self.window.edit_note(note))
        self.assertEqual((seen['listed'],self.s.attachments(note=note)),(['olcum.txt'],[]))
        # the project's Files tab names the note as the source
        self.s.save_note('Ölçüm notu',ident=note,project_ids=[project],attachments=[{'name':'rapor.txt','data':b'r'}])
        self.window.show_page(3)
        files=self.window.findChild(QTableWidget,'project_attachments')
        self.assertEqual((files.item(0,0).text(),files.item(0,4).text()),('rapor.txt','Bilgi notu: Ölçüm notu'))

    def test_progress_can_be_typed_only_while_the_task_is_in_progress(self):
        from PySide6.QtWidgets import QComboBox, QSpinBox
        task=self.s.save_task({'title':'Gömülü yazılım'})
        seen={}
        def fields(dialog):
            spin=dialog.findChild(QSpinBox,'task_progress')
            return spin,next(c for c in dialog.findChildren(QComboBox) if c.findData('Devam ediyor')>=0)
        def type_in(dialog):
            spin,status=fields(dialog)
            form=spin.parentWidget().layout()
            seen['rows']=form.getWidgetPosition(spin)[0]-form.getWidgetPosition(status)[0]
            seen['label']=form.labelForField(spin).text()
            seen['to do']=spin.isEnabled()
            status.setCurrentIndex(status.findData('Devam ediyor'))
            seen['in progress']=spin.isEnabled()
            spin.setValue(60); seen['text']=spin.text()
            dialog.submit()
        self.modal(type_in,lambda:self.window.edit_task(task))
        self.assertEqual((seen['rows'],seen['label'],seen['to do'],seen['in progress'],seen['text']),(1,'% İlerleme',False,True,'%60'))
        self.assertEqual(self.s.get('tasks',task)['progress'],60)
        def finish(dialog):
            spin,status=fields(dialog)
            status.setCurrentIndex(status.findData('Tamamlandı'))
            seen['done']=(spin.isEnabled(),spin.value())   # greyed out, the value kept
            dialog.submit()
        self.modal(finish,lambda:self.window.edit_task(task))
        self.assertEqual((seen['done'],self.s.get('tasks',task)['progress']),((False,60),60))
        from syncwork.ui import apply_language
        apply_language('en')
        def english(dialog):
            spin,_=fields(dialog)
            seen['en']=(spin.parentWidget().layout().labelForField(spin).text(),spin.text()); dialog.reject()
        self.modal(english,lambda:self.window.edit_task(task))
        self.assertEqual(seen['en'],('% Progress','60%'))

    def test_task_lists_show_the_progress_after_the_status(self):
        for data in [{'title':'Yarısı','status':'Devam ediyor','progress':50},{'title':'Az','status':'Devam ediyor','progress':5},
                     {'title':'Bitti','status':'Tamamlandı','progress':30},{'title':'Başlamadı'}]:
            self.s.save_task(data)
        self.window.open_tasks(mode='Tümü')
        grid=self.window.body.findChild(QTableWidget)
        self.assertEqual([grid.horizontalHeaderItem(c).text() for c in range(3)],['Durum','% İlerleme','Öncelik'])
        self.assertEqual({grid.item(r,4).text():grid.item(r,1).text() for r in range(grid.rowCount())},
                         {'Yarısı':'%50','Az':'%5','Bitti':'%100','Başlamadı':'—'})   # a done task is at 100 %
        grid.sortItems(1,Qt.SortOrder.AscendingOrder)
        self.assertEqual([grid.item(r,4).text() for r in range(grid.rowCount())],['Az','Yarısı','Bitti','Başlamadı'])   # by number, blanks last

    def test_a_record_cannot_be_opened_twice_in_nested_dialogs(self):
        meeting=self.s.save_meeting({'title':'Kaynak','meeting_date':'2026-12-03'})
        task=self.s.convert_note(self.s.save_note('İş',meeting=meeting),KINDS[0])
        notes=[]
        def in_task(dialog):
            source=next(b for b in dialog.findChildren(QPushButton) if b.text()=='Kaynak Toplantıyı Aç')
            QTimer.singleShot(50,lambda:in_meeting(self.app.activeModalWidget()))
            source.click()
            dialog.reject()
        def in_meeting(dialog):
            linked=dialog.findChild(QTableWidget,'meeting_linked_tasks')
            linked.setCurrentCell(0,0)
            with patch('syncwork.ui.QMessageBox.information',side_effect=lambda *a:notes.append(a[1])):
                linked.cellDoubleClicked.emit(0,0)   # the task is open behind: refused instead of a second copy
            dialog.reject()
        self.modal(in_task,lambda:self.window.edit_task(task))
        self.assertEqual(notes,['Kayıt zaten açık'])
        self.assertEqual(self.window.open_records,set())

    def test_enter_presses_only_the_primary_button(self):
        project=self.s.save_project({'name':'Alfa'})
        picker=ProjectPicker(self.s,[project])
        def press_enter(dialog):
            QTest.keyClick(dialog.findChild(QLineEdit),Qt.Key.Key_Return)
        self.modal(press_enter,picker.choose)
        self.assertEqual(picker.value(),[project])   # applied, not cleared
        with patch('syncwork.ui.QDesktopServices.openUrl') as opened:
            def enter_in_viewer(dialog):
                QTest.keyClick(dialog.findChild(QPlainTextEdit),Qt.Key.Key_Return)
                dialog.reject()
            self.modal(enter_in_viewer,lambda:show_text(self.window,'not.txt',b'metin',[('Harici Programla Aç',lambda:opened('x'))]))
            opened.assert_not_called()

    def test_check_combo_keeps_showing_the_ticked_projects(self):
        combo=CheckCombo([('Alfa',1),('Beta',2),('Gama',3)],[3],'Yok')
        combo.show(); combo.activateWindow(); combo.setFocus(); self.app.processEvents()
        QTest.keyClick(combo,Qt.Key.Key_Down); self.app.processEvents()
        self.assertTrue(combo.view().isVisible())          # the arrow opens the list instead of picking an item
        combo.view().setCurrentIndex(combo.model().index(0,0))
        QTest.keyClick(combo.view(),Qt.Key.Key_Return); self.app.processEvents()
        self.assertTrue(combo.view().isVisible())          # Enter ticks Alfa and keeps the list open
        combo.hidePopup(); self.app.processEvents()
        self.assertEqual((combo.value(),combo.lineEdit().text()),([1,3],'Alfa, Gama'))
        combo.setCurrentIndex(1); self.app.processEvents()
        self.assertNotEqual(combo.lineEdit().text(),'Beta')
        combo.hide()

    def test_projects_page_details_follow_the_list_and_selection_survives_refresh(self):
        alfa,beta=[self.s.save_project({'name':n}) for n in ['Alfa','Beta']]
        self.s.save_task({'title':'Alfa işi','project_ids':[alfa]}); self.s.save_task({'title':'Beta işi','project_ids':[beta]})
        self.window.show_page(3); self.app.processEvents()
        grids=lambda:{t.horizontalHeaderItem(0).text():t for t in self.window.body.findChildren(QTableWidget) if t.columnCount()}
        search=self.window.body.findChild(QLineEdit)
        search.setText('Beta'); self.app.processEvents()
        self.assertEqual(grids()['Durum'].item(0,4).text(),'Beta işi')
        self.window.show_page(3); self.app.processEvents()   # as after saving a dialog
        self.assertEqual((self.window.body.findChild(QLineEdit).text(),grids()['Durum'].item(0,4).text()),('Beta','Beta işi'))
        self.window.show_page(4); self.window.show_page(3); self.app.processEvents()   # another page clears it
        self.assertEqual(self.window.body.findChild(QLineEdit).text(),'')

    def test_task_filters_survive_a_refresh(self):
        self.window.show_page(1)
        self.window.body.findChild(QLineEdit).setText('rapor')
        self.window.show_page(1)
        self.assertEqual(self.window.body.findChild(QLineEdit).text(),'rapor')

    def test_overview_shows_today_the_week_and_waiting(self):
        from datetime import timedelta
        from syncwork.service import now
        today=now().date(); tomorrow=(today+timedelta(days=1)).isoformat(); later=(today+timedelta(days=9)).isoformat()
        ali=self.s.save_person({'name':'Ali'})
        self.s.save_task({'title':'Bugün planlı','planned_at':today.isoformat()+'T10:00'})
        self.s.save_task({'title':'Yarın teslim','due_at':tomorrow+'T17:00'})
        self.s.save_task({'title':'Çok sonra','due_at':later+'T17:00'})
        self.s.save_task({'title':'Ali çizimi','kind':KINDS[1],'person_id':ali,'due_at':'2026-01-01T09:00'})
        meeting=self.s.save_meeting({'title':'Haftalık','meeting_date':today.isoformat(),'meeting_time':'14:00'})
        self.window.show_page(0)
        grids={t.horizontalHeaderItem(0).text():t for t in self.window.body.findChildren(QTableWidget) if t.columnCount()}
        column=lambda grid,c:[grid.item(r,c).text() for r in range(grid.rowCount())]
        self.assertEqual(column(grids['Saat'],2),['Bugün planlı','Haftalık'])
        self.assertEqual(column(grids['Gün'],3),['Yarın teslim'])   # tomorrow is in, nine days later is not
        self.assertNotIn('Bilgi notu',grids)   # meeting notes are not listed on the Overview
        self.assertEqual([column(grids['Sorumlu'],c) for c in range(3)],[['Ali'],['1'],['1']])
        from PySide6.QtWidgets import QLabel
        texts=[l.text() for l in self.window.body.findChildren(QLabel)]
        self.assertNotIn('Son tamamlananlar',' '.join(texts))

    def test_overview_cards_open_filtered_tasks(self):
        from datetime import timedelta
        from syncwork.service import now
        self.s.save_task({'title':'Geç kalan','due_at':'2026-01-01T09:00'})
        self.s.save_task({'title':'Sonra','due_at':(now()+timedelta(days=3)).isoformat(timespec='minutes')})
        self.window.show_page(0)
        from PySide6.QtWidgets import QLabel
        from syncwork.ui import ClickCard
        cards={c.findChildren(QLabel)[0].text():c for c in self.window.body.findChildren(ClickCard)}
        self.assertEqual(sorted(cards),['Açık İşler','Bugün Son Gün','Geciken'])
        cards['Geciken'].action()
        self.assertEqual(self.window.page_index,1)
        grid=self.window.body.findChild(QTableWidget)
        self.assertEqual([grid.item(r,4).text() for r in range(grid.rowCount())],['Geç kalan'])
        self.assertEqual([t['title'] for t in self.s.tasks(mode='Bugün Son Gün')],[])

    def test_resolution_is_editable_for_tasks_in_progress_or_done(self):
        from PySide6.QtWidgets import QComboBox
        task=self.s.save_task({'title':'Çözülecek'})
        seen={}
        def fill(dialog):
            resolution=dialog.findChild(QTextEdit,'task_resolution')
            seen['before']=resolution.isEnabled()
            status=next(c for c in dialog.findChildren(QComboBox) if c.findData('Tamamlandı')>=0)
            status.setCurrentIndex(status.findData('Tamamlandı'))
            seen['after']=resolution.isEnabled()
            resolution.setPlainText('Konektör değiştirildi.')
            dialog.submit()
        def in_progress(dialog):
            status=next(c for c in dialog.findChildren(QComboBox) if c.findData('Tamamlandı')>=0)
            status.setCurrentIndex(status.findData('Devam ediyor'))
            seen['in_progress']=dialog.findChild(QTextEdit,'task_resolution').isEnabled()
            dialog.reject()
        self.modal(in_progress,lambda:self.window.edit_task(task))
        self.modal(fill,lambda:self.window.edit_task(task))
        self.assertEqual((seen['before'],seen['in_progress'],seen['after']),(False,True,True))
        saved=self.s.get('tasks',task)
        self.assertEqual((saved['status'],saved['resolution']),('Tamamlandı','Konektör değiştirildi.'))
        self.assertEqual([r['field'] for r in self.s.search_all('konektör değişti')],['Çözüm'])
        def reopen(dialog):
            status=next(c for c in dialog.findChildren(QComboBox) if c.findData('Tamamlandı')>=0)
            status.setCurrentIndex(status.findData('Beklemede'))
            seen['reopened']=dialog.findChild(QTextEdit,'task_resolution').isEnabled()
            dialog.submit()
        self.modal(reopen,lambda:self.window.edit_task(task))
        self.assertFalse(seen['reopened'])
        self.assertEqual(self.s.get('tasks',task)['resolution'],'Konektör değiştirildi.')   # kept, only greyed out

    def test_alerts_beyond_eight_are_counted(self):
        for n in range(10): self.s.save_task({'title':f'Geç {n}','due_at':'2026-01-01T09:00'})
        self.window.notifications=True
        with patch.object(self.s,'setting',return_value='1'):
            self.window.check_deadlines()
        text=self.window.alert_box.text()
        self.assertEqual(text.count('\n'),8)
        self.assertIn('2 uyarı daha',text)
        self.window.alert_box.close()

    def test_clearing_a_sort_in_a_dialog_restores_the_order(self):
        dialog=QDialog(); grid=table(['Ad']); grid.setParent(dialog)
        fill_table(grid,[(i,[name]) for i,name in enumerate(['Gama','Alfa','Beta'])])
        grid.setSortingEnabled(True)
        grid.sortItems(0)
        grid.horizontalHeader().setSortIndicator(-1,Qt.SortOrder.AscendingOrder)
        grid._sorted(-1,Qt.SortOrder.AscendingOrder)
        QTest.qWait(20)
        self.assertEqual([grid.item(r,0).text() for r in range(3)],['Gama','Alfa','Beta'])
        dialog.deleteLater()

    def test_calendar_new_records_start_on_the_selected_day(self):
        self.window.show_page(2)
        from PySide6.QtWidgets import QCalendarWidget
        cal=self.window.body.findChild(QCalendarWidget); cal.setSelectedDate(QDate(2027,1,15))
        seen={}
        def look(dialog):
            from PySide6.QtWidgets import QDateEdit
            seen['meeting']=dialog.findChild(QDateEdit).date().toString('yyyy-MM-dd'); dialog.reject()
        self.modal(look,next(b for b in self.window.body.findChildren(QPushButton) if b.text()=='+ Toplantı').click)
        self.assertEqual(seen['meeting'],'2027-01-15')
        self.window.show_page(2)
        self.assertEqual(self.window.body.findChild(QCalendarWidget).selectedDate(),QDate(2027,1,15))   # kept after a refresh

    def test_delete_buttons_ask_first(self):
        task=self.s.save_task({'title':'Silinecek'})
        def delete(dialog,answer):
            with patch('syncwork.ui.QMessageBox.question',return_value=answer):
                dialog.findChild(QPushButton,'delete_record').click()
            if dialog.isVisible(): dialog.reject()
        self.modal(lambda d:delete(d,QMessageBox.StandardButton.No),lambda:self.window.edit_task(task))
        self.assertIsNotNone(self.s.get('tasks',task))
        self.modal(lambda d:delete(d,QMessageBox.StandardButton.Yes),lambda:self.window.edit_task(task))
        self.assertIsNone(self.s.get('tasks',task))
        meeting=self.s.save_meeting({'title':'Silinecek toplantı','meeting_date':'2026-12-03'})
        note=self.s.save_note('Silinecek not',meeting=meeting)
        self.modal(lambda d:delete(d,QMessageBox.StandardButton.Yes),lambda:self.window.edit_note(note))
        self.modal(lambda d:delete(d,QMessageBox.StandardButton.Yes),lambda:self.window.edit_meeting(meeting))
        self.assertEqual((self.s.get('notes',note),self.s.get('meetings',meeting)),(None,None))
        with patch('syncwork.ui.QMessageBox.information') as told:
            self.window.edit_meeting(meeting)
        told.assert_called_once()
        self.assertEqual(self.window.open_records,set())

    def test_meeting_save_keeps_the_window_open_and_close_asks_about_changes(self):
        seen={}
        def work(dialog):
            title=dialog.findChild(QLineEdit,'meeting_title'); title.setText('Haftalık toplantı')
            delete=dialog.findChild(QPushButton,'delete_record')
            seen['delete_before']=delete.isVisible()
            dialog.submit()
            seen['open_after_save']=dialog.isVisible()
            seen['saved_at']=dialog.findChild(QLabel,'meeting_saved_at').text()
            seen['delete_after']=delete.isVisible()
            dialog.reject()                              # nothing changed since the save: closes at once
            seen['closed']=not dialog.isVisible()
        self.modal(work,self.window.edit_meeting)
        self.assertEqual({k:v for k,v in seen.items() if k!='saved_at'},{'delete_before':False,'open_after_save':True,'delete_after':True,'closed':True})
        self.assertTrue(seen['saved_at'].startswith('✓ Kaydedildi: '))
        meeting=self.s.meetings()[0]['id']
        def answer(text):
            """Click the button with `text` in the unsaved-changes question."""
            def click():
                box=self.app.activeModalWidget()
                next(b for b in box.buttons() if b.text()==text).click()
            QTimer.singleShot(50,click)
        def change_and_close(choice):
            def run(dialog):
                dialog.findChild(QTextEdit,'meeting_notes').setPlainText(f'{choice} notu')
                answer(choice); dialog.reject()
                seen[choice]=dialog.isVisible()
                if dialog.isVisible():
                    answer('Kaydetme'); dialog.reject()
            self.modal(run,lambda:self.window.edit_meeting(meeting))
        change_and_close('Vazgeç')     # stays open, then closed without saving
        change_and_close('Kaydetme')
        self.assertEqual(self.s.get('meetings',meeting)['meeting_notes'],'')
        change_and_close('Kaydet')
        self.assertEqual(self.s.get('meetings',meeting)['meeting_notes'],'Kaydet notu')
        self.assertEqual((seen['Vazgeç'],seen['Kaydetme'],seen['Kaydet']),(True,False,False))

    def test_new_meetings_start_in_the_usual_room(self):
        old=self.s.save_meeting({'title':'Eski','meeting_date':'2026-12-03'})   # saved without a location
        seen={}
        def new(dialog):
            location=dialog.findChild(QLineEdit,'meeting_location'); seen['new']=location.text()
            dialog.findChild(QLineEdit,'meeting_title').setText('Yeni'); location.setText('Müşteri ofisi')
            dialog.submit(); dialog.reject()
        self.modal(new,self.window.edit_meeting)
        def existing(dialog):
            seen['old']=dialog.findChild(QLineEdit,'meeting_location').text(); dialog.reject()
        self.modal(existing,lambda:self.window.edit_meeting(old))
        self.assertEqual((seen['new'],seen['old']),('Brensan Toplantı Odası',''))
        self.assertEqual({m['title']:m['location'] for m in self.s.meetings()},{'Yeni':'Müşteri ofisi','Eski':''})

    def test_task_lists_show_priority_first_and_opened_and_closed_times(self):
        done=self.s.save_task({'title':'Biten','priority':'Yüksek'})
        with self.s.vault.transaction():
            self.s.db.execute("UPDATE tasks SET created_at='2026-11-02T08:15',status='Tamamlandı',completed_at='2026-11-05T16:40' WHERE id=?",(done,))
        self.s.save_task({'title':'Açık iş'})
        self.window.show_page(1)
        grid=self.window.body.findChild(QTableWidget)
        self.assertEqual([grid.item(r,4).text() for r in range(grid.rowCount())],['Açık iş'])   # open tasks by default
        self.window.open_tasks(mode='Tümü')
        grid=self.window.body.findChild(QTableWidget)
        rows={grid.item(r,4).text():[grid.item(r,c).text() for c in range(grid.columnCount())] for r in range(grid.rowCount())}
        self.assertEqual(rows['Biten'],['Tamamlandı','%100','Yüksek','Genel','Biten','—','Ben','—','02.11.2026 08:15','05.11.2026 16:40'])
        self.assertEqual((rows['Açık iş'][1],rows['Açık iş'][2],rows['Açık iş'][9]),('—','Normal','—'))   # no progress typed, not closed yet

    def test_right_click_menu_on_task_lists(self):
        task=self.s.save_task({'title':'Menülü iş'})
        def right_click(*path):
            """Right-click the task row and choose the menu entry `path` (e.g. 'Durum', 'Devam ediyor')."""
            self.window.show_page(1)
            grid=self.window.body.findChild(QTableWidget)
            menu=self.window.build_task_menu(grid,grid.visualItemRect(grid.item(0,1)).center())
            entries=[a.text() for a in menu.actions() if a.text()]
            actions=menu.actions()
            for name in path[:-1]: actions=next(a for a in actions if a.text()==name).menu().actions()
            next(a for a in actions if a.text()==path[-1]).trigger()
            self.app.processEvents()   # the chosen entry runs after the menu has closed
            menu.deleteLater()
            return entries
        entries=right_click('Durum','Devam ediyor')
        self.assertEqual(entries,['Aç / Düzenle','Durum','Öncelik','Disiplin','Bugün Odaklan bölümüne sabitle','Kopyala','Yapıştır','Sil…'])
        right_click('Öncelik','Yüksek'); right_click('Bugün Odaklan bölümüne sabitle')
        saved=self.s.get('tasks',task)
        self.assertEqual((saved['status'],saved['priority'],saved['pinned']),('Devam ediyor','Yüksek',1))
        seen={}
        def look(dialog): seen['title']=dialog.findChild(QLineEdit,'task_title').text(); dialog.reject()
        QTimer.singleShot(50,lambda:look(self.app.activeModalWidget()))
        right_click('Aç / Düzenle')
        self.assertEqual(seen['title'],'Menülü iş')
        with patch('syncwork.ui.QMessageBox.question',return_value=QMessageBox.StandardButton.No):
            right_click('Sil…')
        self.assertIsNotNone(self.s.get('tasks',task))
        with patch('syncwork.ui.QMessageBox.question',return_value=QMessageBox.StandardButton.Yes):
            right_click('Sil…')
        self.assertIsNone(self.s.get('tasks',task))

    def test_copy_and_paste_tasks_from_the_menu_and_keyboard(self):
        self.s.save_task({'title':'Kaynak iş','priority':'Yüksek'},attachments=[{'name':'not.txt','data':b'veri'}])
        self.window.show_page(1)
        grid=self.window.body.findChild(QTableWidget)
        empty=grid.viewport().rect().bottomLeft()-grid.viewport().rect().topLeft()   # below the rows
        self.assertIsNone(self.window.build_task_menu(grid,empty))   # nothing copied yet: no menu outside the rows
        def choose(menu,text):
            next(a for a in menu.actions() if a.text()==text).trigger(); self.app.processEvents(); menu.deleteLater()
        menu=self.window.build_task_menu(grid,grid.visualItemRect(grid.item(0,1)).center())
        self.assertFalse(next(a for a in menu.actions() if a.text()=='Yapıştır').isEnabled())
        choose(menu,'Kopyala')
        self.assertIn('kopyalandı',self.window.statusBar().currentMessage())
        grid=self.window.body.findChild(QTableWidget)
        menu=self.window.build_task_menu(grid,empty)   # outside the rows: only Paste
        self.assertEqual([a.text() for a in menu.actions() if a.text()],['Yapıştır'])
        choose(menu,'Yapıştır')
        self.assertEqual(sorted(t['title'] for t in self.s.tasks()),['Kaynak iş','Kaynak iş (kopya)'])
        copy=next(t for t in self.s.tasks() if t['title']=='Kaynak iş (kopya)')
        self.assertEqual([a['name'] for a in self.s.attachments(task=copy['id'])],['not.txt'])
        grid=self.window.body.findChild(QTableWidget)
        self.assertEqual(grid.rowCount(),2)   # the list shows the copy at once
        from PySide6.QtGui import QShortcut
        keys={s.key().toString():s for s in grid.findChildren(QShortcut)}
        keys['Ctrl+V'].activated.emit()   # Ctrl+V pastes again
        self.assertEqual(len(self.s.tasks()),3)

    def test_svg_and_step_open_in_the_app(self):
        from syncwork import ui
        task=self.s.save_task({'title':'Model'},attachments=[{'name':'cizim.svg','data':SVG},{'name':'parca.step','data':STEP}])
        items={a['name']:a for a in self.s.attachments(task=task)}
        with patch('syncwork.ui.show_image') as shown, patch('syncwork.ui.show_cad') as cad:
            ui.open_attachment(self.window,self.s,items['cizim.svg'])
            ui.open_attachment(self.window,self.s,items['parca.step'])
        self.assertEqual(shown.call_args[0][1:3],('cizim.svg',SVG))   # drawn from memory, no copy on disk
        self.assertEqual((cad.call_args[0][2]['name'],cad.call_args[0][3]),('parca.step',STEP))   # the 3D view window
        pixmap=ui.load_pixmap(SVG)
        self.assertEqual((pixmap.width(),pixmap.height()),(2400,1200))   # drawn large, so it stays sharp when fitted
        self.assertFalse(ui.file_icon('parca.step').isNull())

    def test_task_area_is_chosen_shown_filtered_and_changed_from_the_menu(self):
        from PySide6.QtWidgets import QComboBox
        task=self.s.save_task({'title':'Kart tasarımı'})
        self.s.save_task({'title':'Kutu','area':'Mekanik'})
        def choose(dialog):
            combo=dialog.findChild(QComboBox,'task_area')
            seen['items']=[combo.itemText(i) for i in range(combo.count())]
            combo.setCurrentIndex(combo.findData('Elektronik')); dialog.submit()
        seen={}
        self.modal(choose,lambda:self.window.edit_task(task))
        self.assertEqual(seen['items'],['Seçilmedi','Elektronik','Mekanik','Yazılım','Proje','Üretim','Satın Alma','Kalite'])
        self.assertEqual(self.s.get('tasks',task)['area'],'Elektronik')
        self.window.show_page(1)
        grid=self.window.body.findChild(QTableWidget)
        self.assertEqual(sorted((grid.item(r,4).text(),grid.item(r,5).text()) for r in range(grid.rowCount())),[('Kart tasarımı','Elektronik'),('Kutu','Mekanik')])
        area=next(c for c in self.window.body.findChildren(QComboBox) if c.findData('Üretim')>=0)
        area.setCurrentIndex(area.findData('Mekanik'))
        grid=self.window.body.findChild(QTableWidget)
        self.assertEqual([grid.item(r,4).text() for r in range(grid.rowCount())],['Kutu'])
        self.window.show_page(1)   # the filter is kept after a refresh
        self.assertEqual(self.window.body.findChild(QTableWidget).rowCount(),1)
        self.assertEqual([t['title'] for t in self.s.tasks(area='Elektronik')],['Kart tasarımı'])
        self.assertEqual([r['field'] for r in self.s.search_all('elektronik')],['Disiplin'])
        with self.assertRaises(ValueError): self.s.save_task({'area':'Kimya'},task)
        self.assertEqual(self.s.get('tasks',self.s.copy_task(task))['area'],'Elektronik')
        grid=self.window.body.findChild(QTableWidget)
        menu=self.window.build_task_menu(grid,grid.visualItemRect(grid.item(0,1)).center())
        next(a for a in next(a for a in menu.actions() if a.text()=='Disiplin').menu().actions() if a.text()=='Üretim').trigger()
        self.app.processEvents(); menu.deleteLater()
        self.assertEqual(self.s.get('tasks',[t for t in self.s.tasks() if t['title']=='Kutu'][0]['id'])['area'],'Üretim')
        self.s.save_task({'area':'Satın Alma'},task)   # purchasing is a discipline too, shown as Purchasing in English
        self.assertEqual([t['title'] for t in self.s.tasks(area='Satın Alma')],['Kart tasarımı'])
        from syncwork.lang_en import EN
        self.assertEqual((EN['Satın Alma'],EN['Kalite'],EN['Üretim']),('Purchasing','Quality','Production'))

    def test_users_name_replaces_me_as_the_responsible_person(self):
        from docx import Document
        ali=self.s.save_person({'name':'Ali'})
        mine=self.s.save_task({'title':'Kendi işim'})
        self.s.save_task({'title':'Ali işi','kind':KINDS[1],'person_id':ali})
        responsible=lambda:{self.window.body.findChild(QTableWidget).item(r,4).text():self.window.body.findChild(QTableWidget).item(r,6).text()
                            for r in range(self.window.body.findChild(QTableWidget).rowCount())}
        self.window.show_page(1)
        self.assertEqual(responsible(),{'Kendi işim':'Ben','Ali işi':'Ali'})
        me=self.s.save_person({'name':'Engin Demir'})
        gone=self.s.save_person({'name':'Eski Çalışan','active':False})
        self.window.show_page(6)
        from PySide6.QtWidgets import QComboBox
        choice=self.window.body.findChild(QComboBox,'user_person')
        self.assertEqual([choice.itemText(i) for i in range(choice.count())],['Seçilmedi','Ali','Engin Demir'])   # active people
        choice.setCurrentIndex(choice.findData(me))
        self.assertEqual((self.s.user_person(),self.s.user_name()),(me,'Engin Demir'))
        self.assertIn('Engin Demir',self.window.statusBar().currentMessage())
        self.window.show_page(1)
        self.assertEqual(responsible(),{'Kendi işim':'Engin Demir','Ali işi':'Ali'})
        meeting=self.s.save_meeting({'title':'M','meeting_date':'2026-12-03'})
        self.s.save_task({'meeting_id':meeting},mine)
        target=Path(self.temp.name)/'m.docx'; self.s.export_word(meeting,target)
        self.assertTrue(any('Kendi işim — Engin Demir' in p.text for p in Document(target).paragraphs))
        self.s.save_person({'name':'Engin Demir Yılmaz'},me)   # a renamed person is shown with the new name
        self.assertEqual(self.s.me(),'Engin Demir Yılmaz')
        with self.assertRaises(ValueError): self.s.set_user_person(9999)
        self.s.set_user_person(None)
        self.assertEqual(self.s.me(),'Ben')

    def test_meeting_dates_are_shown_like_other_dates(self):
        from syncwork.service import now
        today=now().date()   # Meeting Notes lists only the current week, so the meeting is dated today
        self.s.save_meeting({'title':'M','meeting_date':today.isoformat()})
        self.window.show_page(4)
        self.assertEqual(self.window.body.findChild(QTableWidget).item(0,2).text(),today.strftime('%d.%m.%Y'))

    def test_syncwork_name_icon_and_logos(self):
        from syncwork.ui import Login
        self.assertEqual(self.app.applicationName(),'SyncWork')
        self.assertEqual(self.window.windowTitle(),'SyncWork')
        icon=self.app.windowIcon()
        self.assertFalse(icon.isNull())
        self.assertEqual({s.width() for s in icon.availableSizes()},{16,20,24,32,40,48,64,128,256})
        brand=self.window.findChild(QLabel,'brand')
        self.assertEqual((brand.pixmap().isNull(),round(brand.pixmap().width()/brand.pixmap().devicePixelRatio())),(False,150))
        login=Login(Path(self.temp.name)/'yeni.wcal')
        try:
            self.assertEqual(login.windowTitle(),'SyncWork — Güvenli Giriş')
            login.show(); self.app.processEvents()
            logo=login.findChild(QLabel,'login_logo')
            self.assertFalse(logo.pixmap().isNull())
            self.assertGreaterEqual(logo.height(),logo.pixmap().height()/logo.pixmap().devicePixelRatio())   # not cut
        finally:
            login.deleteLater()

    def test_calendar_ignores_clicks_on_other_months_days(self):
        from PySide6.QtWidgets import QCalendarWidget, QTableView
        self.window.show_page(2); self.window.show(); self.app.processEvents()
        cal=self.window.body.findChild(QCalendarWidget)
        cal.setSelectedDate(QDate(2026,12,4)); self.app.processEvents()
        view=cal.findChild(QTableView,'qt_calendar_calendarview')
        def click(row,column):
            QTest.mouseClick(view.viewport(),Qt.MouseButton.LeftButton,pos=view.visualRect(view.model().index(row,column)).center())
            self.app.processEvents()
        click(1,0)   # 30 November, top left
        click(6,6)   # 10 January, bottom right
        self.assertEqual((cal.monthShown(),cal.selectedDate()),(12,QDate(2026,12,4)))
        click(3,1)   # 15 December
        self.assertEqual(cal.selectedDate(),QDate(2026,12,15))
        grey=lambda row,column:view.model().index(row,column).data(Qt.ItemDataRole.ForegroundRole).name()=='#b3bcc8'
        self.assertEqual([grey(1,0),grey(6,6),grey(5,3)],[True,True,False])   # 30 November, 10 January, 31 December
        cal.showNextMonth(); self.app.processEvents()   # the arrows still turn the page; the greyed days follow it
        self.assertEqual(cal.monthShown(),1)
        self.assertEqual([grey(1,3),grey(2,6)],[True,False])   # 31 December, 10 January

    def test_settings_sits_under_people_and_ctrl_l_locks(self):
        from PySide6.QtWidgets import QPushButton
        layout=self.window.nav[0].parentWidget().layout()
        items=[layout.itemAt(i) for i in range(layout.count())]
        widgets=[item.widget() for item in items]
        self.assertEqual(widgets.index(self.window.nav[-1]),widgets.index(self.window.nav[-2])+1)   # Ayarlar right after Personel
        self.assertEqual([self.window.nav[-2].text(),self.window.nav[-1].text()],['Personel','Ayarlar'])
        self.assertIsNotNone(items[widgets.index(self.window.nav[-1])+1].spacerItem())   # the space is below the buttons
        self.assertIs(widgets[-1],self.window.sync_status)   # and the calendar sync line at the bottom
        self.assertEqual([b for b in self.window.findChildren(QPushButton) if 'Kilitle' in b.text()],[])
        self.assertTrue(any(s.key().toString()=='Ctrl+L' for s in self.window.shortcuts))

    def test_attachment_list_shows_thumbnail_name_description_and_size(self):
        from PySide6.QtCore import QSize
        from syncwork.ui import AttachmentPanel
        ident=self.s.save_task({'title':'Ekli'},attachments=[{'name':'Charger.kicad_sch','data':b'(kicad_sch (version 20231120))','description':'Şarj devresi'},
                                                            {'name':'çizim.svg','data':SVG}])
        seen={}
        def edit(dialog):
            panel=dialog.findChild(AttachmentPanel); grid=panel.gallery
            seen['headers']=[grid.horizontalHeaderItem(c).text() for c in range(grid.columnCount())]
            seen['rows']=[[grid.item(r,c).text() for c in (1,2)] for r in range(grid.rowCount())]
            seen['editable']=[bool(grid.item(0,c).flags()&Qt.ItemFlag.ItemIsEditable) for c in range(4)]
            seen['icons']=(grid.iconSize(),[grid.item(r,0).icon().isNull() for r in range(grid.rowCount())])
            with patch('syncwork.ui.open_attachment') as opened:
                grid.cellDoubleClicked.emit(1,2)   # the description cell is edited, not opened
                grid.cellDoubleClicked.emit(1,1)
                seen['opened']=[call.args[2]['name'] for call in opened.call_args_list]
            grid.item(1,2).setText('  Logo   taslağı '); self.app.processEvents()
            seen['staged']=(panel.items[1]['description'],grid.item(1,1).font().italic(),grid.item(0,1).font().italic())
            dialog.submit()
        self.modal(edit,lambda:self.window.edit_task(ident))
        self.assertEqual(seen['headers'],['','Dosya adı','Açıklama','Boyut'])
        self.assertEqual(seen['rows'],[['Charger.kicad_sch','Şarj devresi'],['çizim.svg','']])
        self.assertEqual(seen['editable'],[False,False,True,False])
        self.assertEqual(seen['icons'],(QSize(48,36),[False,False]))
        self.assertEqual(seen['opened'],['çizim.svg'])
        self.assertEqual(seen['staged'],('Logo taslağı',True,False))
        self.assertEqual([a['description'] for a in self.s.attachments(task=ident)],['Şarj devresi','Logo taslağı'])

    def test_meeting_window_creates_a_task_linked_to_the_meeting(self):
        from PySide6.QtWidgets import QTabWidget, QWidget
        project=self.s.save_project({'name':'Güç Kartı'})
        ident=self.s.save_meeting({'title':'Tasarım gözden geçirme','meeting_date':'2026-12-04','meeting_time':'10:00','project_ids':[project]})
        seen={}
        def meeting(dialog):
            notes=dialog.findChild(QWidget,'meeting_notes')
            notes.setPlainText('Konnektörü değiştir\nEski parça stokta yok')
            notes.selectAll()
            create=next(b for b in dialog.findChildren(QPushButton) if b.text()=='İş Oluştur / Seçili Metni Al')
            seen['text']=create.objectName()
            def task(form):
                seen['title']=form.findChild(QLineEdit,'task_title').text()   # the user writes the title
                form.findChild(QLineEdit,'task_title').setText('Konnektör değişikliği')
                form.submit()
            QTimer.singleShot(50,lambda:task(self.app.activeModalWidget()))
            create.click()
            seen['tab']=dialog.findChild(QTabWidget,'meeting_tabs').currentIndex()
            seen['linked']=dialog.findChild(QTableWidget,'meeting_linked_tasks').rowCount()
            dialog.confirm_close=None; dialog.reject()
        self.modal(meeting,lambda:self.window.edit_meeting(ident))
        task=self.s.tasks()[0]
        self.assertEqual(seen,{'text':'primary','title':'','tab':2,'linked':1})
        self.assertEqual((task['title'],task['description'],task['meeting_id'],task['project_ids']),
                         ('Konnektör değişikliği','Konnektörü değiştir\nEski parça stokta yok',ident,[project]))

    def test_completed_tasks_stay_at_the_bottom_of_a_project(self):
        from PySide6.QtCore import Qt
        project=self.s.save_project({'name':'Kart'})
        for title,status in [('A işi','Tamamlandı'),('B işi','Yapılacak'),('C işi','Tamamlandı'),('D işi','Devam ediyor')]:
            self.s.save_task({'title':title,'status':status,'project_ids':[project]})
        self.window.show_page(3); self.app.processEvents()
        grid=next(g for g in self.window.body.findChildren(QTableWidget) if g.columnCount()==10)
        titles=lambda:[grid.item(r,4).text() for r in range(grid.rowCount())]
        done=lambda:[grid.item(r,0).text()=='Tamamlandı' for r in range(grid.rowCount())]
        self.assertEqual(done(),[False,False,True,True])
        for column in (3,0):   # task title, then status, both directions
            for order in (Qt.SortOrder.AscendingOrder,Qt.SortOrder.DescendingOrder):
                grid.horizontalHeader().setSortIndicator(column,order)   # what a header click does
                self.assertEqual(done(),[False,False,True,True],(column,order,titles()))
        grid.horizontalHeader().setSortIndicator(3,Qt.SortOrder.DescendingOrder)
        self.assertEqual(titles(),['D işi','B işi','C işi','A işi'])

    def test_meeting_end_moves_with_its_start(self):
        from PySide6.QtWidgets import QCheckBox, QDateEdit, QDateTimeEdit
        from PySide6.QtCore import QDate
        seen={}
        def change(dialog):
            day=dialog.findChild(QDateEdit); end=dialog.findChild(QDateTimeEdit,'meeting_end')
            clock_field=next(e for e in dialog.findChildren(QLineEdit) if e.text()=='09:00')
            dialog.findChild(QLineEdit,'meeting_title').setText('Planlama')
            day.setDate(QDate(2027,1,4))
            for text in ['1','14','14:','14:3','14:30']: clock_field.setText(text)   # typed one key at a time
            seen['timed']=end.dateTime().toString('yyyy-MM-dd HH:mm')
            end.setDateTime(end.dateTime().addSecs(3600))   # the user makes it two hours long
            day.setDate(QDate(2027,1,5))
            seen['longer']=end.dateTime().toString('yyyy-MM-dd HH:mm')
            dialog.findChild(QCheckBox,'meeting_all_day').setChecked(True); day.setDate(QDate(2027,1,8))
            seen['all_day']=end.date().toString('yyyy-MM-dd')
            dialog.findChild(QCheckBox,'meeting_all_day').setChecked(False)
            dialog.submit(); dialog.confirm_close=None; dialog.reject()
        self.modal(change,self.window.edit_meeting)
        self.assertEqual(seen,{'timed':'2027-01-04 15:30','longer':'2027-01-05 16:30','all_day':'2027-01-09'})
        self.assertEqual(len(self.s.meetings()),1)

    def test_a_short_meeting_keeps_its_length_and_an_imported_bad_time_still_opens(self):
        from PySide6.QtWidgets import QDateEdit, QDateTimeEdit
        short=self.s.save_meeting({'title':'Kısa','meeting_date':'2027-01-04','meeting_time':'09:00','end_at':'2027-01-04T09:30'})
        odd=self.s.save_meeting({'title':'Eski','meeting_date':'2027-01-04','meeting_time':'10:00'})
        with self.s.vault.transaction():   # the old meeting app allowed any text; import_legacy keeps it
            self.s.db.execute("UPDATE meetings SET meeting_time='14:00 - 15:00' WHERE id=?",(odd,))
        seen={}
        def move(dialog):
            dialog.findChild(QDateEdit).setDate(QDate(2027,1,5))
            seen['end']=dialog.findChild(QDateTimeEdit,'meeting_end').dateTime().toString('yyyy-MM-dd HH:mm')
            dialog.confirm_close=None; dialog.reject()
        self.modal(move,lambda:self.window.edit_meeting(short))
        def opened(dialog):
            seen['odd']=dialog.findChild(QLineEdit,'meeting_title').text()
            dialog.confirm_close=None; dialog.reject()
        self.modal(opened,lambda:self.window.edit_meeting(odd))
        self.assertEqual(seen,{'end':'2027-01-05 09:30','odd':'Eski'})   # half an hour stays half an hour

    def test_ctrl_s_keeps_an_attachment_description_still_being_typed(self):
        from syncwork.ui import AttachmentPanel
        task=self.s.save_task({'title':'Ekli iş'},attachments=[{'name':'not.txt','data':b'metin'}])
        def type_and_save(dialog):
            panel=dialog.findChild(AttachmentPanel); item=panel.gallery.item(0,panel.NOTE)
            panel.gallery.setCurrentItem(item); panel.gallery.editItem(item)
            panel.gallery.viewport().findChild(QLineEdit).setText('Son sürüm')   # the cell editor is still open
            try: dialog.submit()
            finally: dialog.reject()   # never leaves the test waiting on an open window
        self.modal(type_and_save,lambda:self.window.edit_task(task))
        self.assertEqual(self.s.attachments(task=task)[0]['description'],'Son sürüm')

    def test_a_menu_does_not_change_a_task_whose_window_is_open_behind(self):
        task=self.s.save_task({'title':'Açık pencere'})
        def complete(dialog):
            with patch('syncwork.ui.QMessageBox.information') as told:
                self.window.update_tasks([task],status='Tamamlandı')   # e.g. from the source meeting's linked tasks
            self.assertEqual(told.call_count,1)
            dialog.reject()
        self.modal(complete,lambda:self.window.edit_task(task))
        self.assertEqual(self.s.get('tasks',task)['status'],'Yapılacak')

    def test_this_week_panel_runs_from_tomorrow_to_sunday(self):
        from datetime import datetime
        from PySide6.QtWidgets import QLabel
        for day in ['2027-01-07','2027-01-08','2027-01-10','2027-01-11']:   # Thursday, Friday, Sunday, next Monday
            self.s.save_meeting({'title':'T '+day,'meeting_date':day,'meeting_time':'10:00'})
        def week(today):
            with patch('syncwork.ui.now',return_value=today):
                self.window.show_page(0)
            grids=[g for g in self.window.body.findChildren(QTableWidget) if g.columnCount()==4 and g.horizontalHeaderItem(0).text()=='Gün']
            titles={g.item(r,3).text() for g in grids for r in range(g.rowCount())}
            texts=[l.text() for l in self.window.body.findChildren(QLabel)]
            return titles,[x for x in texts if x.startswith('Bu Hafta')],'Bu haftanın kalan günlerinde kayıt yok.' in texts
        self.assertEqual(week(datetime(2027,1,7,8,0)),({'T 2027-01-08','T 2027-01-10'},['Bu Hafta'],False))   # Thursday; the title has no number
        self.assertEqual(week(datetime(2027,1,10,8,0)),(set(),['Bu Hafta'],True))   # Sunday: nothing left this week

    def test_archives_open_in_the_archive_program(self):
        from syncwork.ui import open_attachment
        task=self.s.save_task({'title':'Arşiv'},attachments=[{'name':'paket.7z','data':bytes.fromhex('377abcaf271c0004')+bytes(24)}])
        with patch('syncwork.ui.open_external') as external:
            open_attachment(self.window,self.s,self.s.attachments(task=task)[0])
        self.assertEqual(external.call_args.args[2],'paket.7z')

    def test_project_folder_field_and_open_from_the_projects_list(self):
        from PySide6.QtWidgets import QPushButton
        folder=self.temp.name   # a folder that exists
        seen={}
        def fill(dialog):
            dialog.findChild(QLineEdit,'project_name').setText('BRA-13000')
            field=dialog.findChild(QLineEdit,'project_folder'); opener=dialog.findChild(QPushButton,'project_folder_open')
            seen['empty']=opener.isEnabled()
            field.setText(folder); seen['filled']=opener.isEnabled()
            dialog.submit()
        self.modal(fill,self.window.edit_project)
        ident=self.s.rows('SELECT id FROM projects')[0]['id']
        self.assertEqual((self.s.get('projects',ident)['folder'],seen),(folder,{'empty':False,'filled':True}))
        def open_from_menu():
            self.window.show_page(3); self.app.processEvents()
            grid=next(g for g in self.window.body.findChildren(QTableWidget) if g.horizontalHeaderItem(0) and g.horizontalHeaderItem(0).text()=='Proje')
            menu=grid.build_menu(grid.visualItemRect(grid.item(0,0)).center())
            next(a for a in menu.actions() if a.text()=='Proje Klasörünü Aç').trigger()
            self.app.processEvents(); menu.deleteLater()
        with patch('syncwork.ui.QDesktopServices.openUrl') as opened:
            open_from_menu()
        self.assertEqual(Path(opened.call_args.args[0].toLocalFile()),Path(folder))
        self.s.save_project({'name':'BRA-13000','folder':str(Path(folder)/'tasindi')},ident)   # moved or deleted meanwhile
        with patch('syncwork.ui.QDesktopServices.openUrl') as opened, patch('syncwork.ui.QMessageBox.warning') as warning:
            open_from_menu()
        self.assertFalse(opened.called); self.assertTrue(warning.called)


class HangRecorderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def test_a_freeze_writes_every_threads_stack_and_a_quiet_session_leaves_nothing(self):
        import time
        from syncwork.watchdog import HangRecorder
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder)/'hang-20260101-000000.txt').write_text('')   # left by a session that was killed without a freeze
            recorder=HangRecorder(folder,seconds=1)
            time.sleep(1.6)   # the main thread is stuck: no event loop re-arms the alarm
            recorder.stop()
            reports=list(Path(folder).glob('hang-*.txt'))
            self.assertEqual(len(reports),1)
            text=reports[0].read_text(encoding='utf-8')
            self.assertIn('Timeout',text); self.assertIn('test_a_freeze_writes_every_threads_stack',text)
            reports[0].unlink()
            recorder=HangRecorder(folder,seconds=1)
            for _ in range(15): self.app.processEvents(); time.sleep(0.1)   # responsive for longer than the limit
            recorder.stop()
            self.assertEqual(list(Path(folder).glob('hang-*.txt')),[])


# Opens an A3 landscape PDF in the viewer, sizes the window around 1000×780 (where the freeze happened) and counts how
# often the scroll bars show or hide by themselves once the window has settled. Runs in its own process, because a
# window that freezes never gives control back.
PDF_WINDOW_SIZES = r'''
import json,os,sys
sys.path.insert(0,sys.argv[1])
from PySide6.QtCore import QBuffer, QElapsedTimer, QEvent, QIODevice, QObject, QTimer, Qt
from PySide6.QtGui import QPageLayout, QPageSize, QPainter, QPdfWriter
from PySide6.QtWidgets import QApplication, QPushButton, QWidget
from PySide6.QtPdfWidgets import QPdfView
app=QApplication([])
from syncwork.i18n import tr
from syncwork.ui import configure_app, show_pdf
configure_app(app)
buffer=QBuffer(); buffer.open(QIODevice.OpenModeFlag.WriteOnly)
writer=QPdfWriter(buffer); writer.setPageSize(QPageSize(QPageSize.PageSizeId.A3)); writer.setPageOrientation(QPageLayout.Orientation.Landscape)
painter=QPainter(writer); painter.drawText(200,200,'A3'); painter.end()
class Count(QObject):
    n=0
    def eventFilter(self,watched,event):
        if event.type() in (QEvent.Type.Show,QEvent.Type.Hide): Count.n+=1
        return False
counter=Count(); result={}
def wait(ms):
    timer=QElapsedTimer(); timer.start()
    while timer.elapsed()<ms: app.processEvents()
def drive():
    dialog=app.activeModalWidget(); view=dialog.findChild(QPdfView)
    for bar in (view.verticalScrollBar(),view.horizontalScrollBar()): bar.installEventFilter(counter)
    buttons={b.text():b for b in dialog.findChildren(QPushButton)}
    for mode in ('Genişliğe Sığdır','Sayfaya Sığdır'):
        buttons[tr(mode)].click(); toggles=[]
        for height in range(774,792):
            dialog.resize(1000,height); wait(30)
            Count.n=0; wait(100); toggles.append(Count.n)
        result[mode]=max(toggles)
    result['bars']=[view.verticalScrollBar().isVisible(),view.horizontalScrollBar().isVisible()]
    buttons[tr('Yakınlaştır')].click()
    result['zoomed']=view.horizontalScrollBarPolicy()==Qt.ScrollBarPolicy.ScrollBarAsNeeded
    dialog.accept()
QTimer.singleShot(100,drive)
show_pdf(QWidget(),'a3.pdf',bytes(buffer.data()))
print(json.dumps(result))
'''


class PdfViewerTests(unittest.TestCase):
    def test_the_viewer_never_keeps_showing_and_hiding_its_scroll_bars(self):
        import json, subprocess
        root=Path(__file__).resolve().parent.parent
        try:
            done=subprocess.run([sys.executable,'-c',PDF_WINDOW_SIZES,str(root)],capture_output=True,text=True,encoding='utf-8',timeout=90,
                                env={**os.environ,'QT_QPA_PLATFORM':'offscreen'},creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        except subprocess.TimeoutExpired:
            self.fail('the PDF window froze')
        self.assertEqual(done.returncode,0,done.stderr)
        result=json.loads(done.stdout.strip().splitlines()[-1])
        self.assertEqual((result['Genişliğe Sığdır'],result['Sayfaya Sığdır']),(0,0))   # settled: the bars no longer change
        self.assertEqual(result['bars'],[True,False])   # vertical always there, horizontal off while the page is fitted
        self.assertTrue(result['zoomed'])   # zoomed by hand, a wide page can be scrolled sideways


if __name__=='__main__':
    unittest.main()
