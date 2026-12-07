"""The change log (LOG): every change made through the Service is logged in the same transaction, and the LOGs
window in Settings lists the entries with date, person, project, record type and text filters."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QDate, QTimer
from PySide6.QtWidgets import QApplication, QComboBox, QDateEdit, QLabel, QLineEdit, QPushButton, QTableWidget

from syncwork.calendar_store import CalendarStore
from syncwork.service import KINDS, LOG_SNIPPET, Service
from syncwork.storage import SCHEMA_VERSION, Vault, migrate
from syncwork.ui import MainWindow, PAGES, change_lines, configure_app

PASSWORD='Test-password-123!'


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        configure_app(cls.app)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.vault=Vault(Path(self.temp.name)/'test.wcal',PASSWORD,create=True)
        self.s=Service(self.vault)

    def tearDown(self):
        self.s.close_open_copies(); self.vault.close(); self.temp.cleanup()

    def entries(self,**filters):
        return self.s.change_log(**filters)[0]

    def change(self,entry,field):
        return next((c for c in entry['changes'] if c['f']==field),None)


class LoggingTests(Base):
    def test_a_task_is_logged_when_added_changed_and_deleted(self):
        project=self.s.save_project({'name':'Alfa'}); ali=self.s.save_person({'name':'Ali'})
        task=self.s.save_task({'title':'Rapor','project_ids':[project],'due_at':'2026-12-10'})
        self.s.save_task({'status':'Tamamlandı','kind':KINDS[1],'person_id':ali,'description':'x'*500},task)
        self.s.save_task({'status':'Tamamlandı'},task)   # nothing changed: no entry
        self.s.delete_task(task)
        added,changed,deleted=reversed(self.entries(kind='İş'))
        self.assertEqual([e['action'] for e in (added,changed,deleted)],['Eklendi','Güncellendi','Silindi'])
        self.assertEqual({e['title'] for e in (added,changed,deleted)},{'Rapor'})
        self.assertEqual(self.change(added,'project_ids'),{'f':'project_ids','add':['Alfa']})
        self.assertEqual(self.change(added,'due_at')['n'],'2026-12-10T23:59')
        self.assertIsNone(self.change(added,'pinned'))   # defaults are left out
        self.assertEqual(self.change(changed,'status'),{'f':'status','o':'Yapılacak','n':'Tamamlandı'})
        self.assertEqual(self.change(changed,'person_id'),{'f':'person_id','o':'','n':'Ali'})
        self.assertEqual(len(self.change(changed,'description')['n']),LOG_SNIPPET)   # long texts keep a snippet
        self.assertEqual(changed['project_names'],['Alfa']); self.assertEqual(changed['person_names'],['Ali'])
        self.assertEqual([e['action'] for e in self.entries(person=ali)],['Silindi','Güncellendi','Eklendi'])   # the task from when Ali came in, and Ali's own record
        self.assertEqual([e['kind'] for e in self.entries(project=project)],['İş','İş','İş','Proje'])
        self.assertIn('Durum: Yapılacak → Tamamlandı',change_lines('İş',changed['changes']))

    def test_meetings_notes_people_projects_and_attachments(self):
        ali=self.s.save_person({'name':'Ali'})
        project=self.s.save_project({'name':'Alfa'})
        meeting=self.s.save_meeting({'title':'Haftalık','meeting_date':'2026-12-03'},[ali],attachments=[{'name':'a.txt','data':b'x'}])
        self.s.save_meeting({'title':'Haftalık','meeting_date':'2026-12-03','project_ids':[project]},[],self.s.get('meetings',meeting) and meeting)
        file=self.s.attachments(meeting=meeting)[0]['id']
        self.s.rename_attachment(file,'b.txt'); self.s.describe_attachment(file,'tutanak')
        self.s.save_note('Kablo seçimi\nayrıntılar',project_ids=[project])
        self.s.save_person({'name':'Ali','active':False},ali)
        self.s.save_project({'name':'Alfa','active':False},project)
        newest=self.entries()
        self.assertEqual([(e['kind'],e['action']) for e in newest[:3]],[('Proje','Güncellendi'),('Personel','Güncellendi'),('Bilgi notu','Eklendi')])
        self.assertEqual(self.change(newest[0],'active'),{'f':'active','o':1,'n':0})
        self.assertEqual(newest[2]['title'],'Kablo seçimi')
        meeting_entries=list(reversed(self.entries(kind='Toplantı')))
        self.assertEqual(self.change(meeting_entries[0],'participants'),{'f':'participants','add':['Ali']})
        self.assertEqual(self.change(meeting_entries[0],'attachments'),{'f':'attachments','add':['a.txt']})
        self.assertEqual(self.change(meeting_entries[1],'participants'),{'f':'participants','del':['Ali']})
        self.assertEqual([self.change(e,'attachments')['chg'] for e in meeting_entries[2:]],[[['a.txt','b.txt']],[['b.txt','b.txt — tutanak']]])
        self.assertEqual(len(self.entries(person=ali,kind='Toplantı')),2)   # added with Ali, then Ali removed

    def test_settings_password_and_google_sync_are_logged(self):
        ali=self.s.save_person({'name':'Ali'})
        self.s.set_setting('startup_alert','0')
        self.s.set_setting('startup_alert','0')   # unchanged
        self.s.set_setting('attachment_open_warned','1')   # internal: not logged
        self.s.set_user_person(ali)
        self.s.change_password(PASSWORD,'Yeni-parola-456!')
        settings=self.entries(kind='Ayar')
        self.assertEqual([(e['title'],e['changes']) for e in reversed(settings)],[
            ('Bildirimler',[{'f':'startup_alert','o':1,'n':0}]),('Kullanıcı',[{'f':'user_person','o':'','n':'Ali'}]),
            ('Güvenlik',[{'f':'password','n':'Değiştirildi'}])])
        self.assertEqual(len(self.entries(person=ali,kind='Ayar')),1)
        meeting=self.s.save_meeting({'title':'Eski','meeting_date':'2026-12-03'})
        with self.vault.transaction():
            CalendarStore(self.s)._apply_fields(meeting,{'title':'Yeni'})
        synced=self.entries(kind='Toplantı')[0]
        self.assertEqual((synced['source'],self.change(synced,'title')),('Google Takvim',{'f':'title','o':'Eski','n':'Yeni'}))

    def test_date_text_and_limit_filters(self):
        for title in ['Bir','İki','Üç']:
            self.s.save_task({'title':title})
        self.vault.conn.execute("UPDATE change_log SET at='2026-01-15T10:00:00' WHERE title='Bir'")
        self.assertEqual([e['title'] for e in self.entries(start='2026-01-01',end='2026-01-31')],['Bir'])
        self.assertEqual([e['title'] for e in self.entries(end='2026-01-15')],['Bir'])   # the last day is included
        self.assertEqual([e['title'] for e in self.entries(search='iki')],['İki'])   # accents and case ignored
        self.assertEqual(self.s.change_log_start(),'2026-01-15')
        rows,more=self.s.change_log(limit=2)
        self.assertEqual((len(rows),more),(2,True))

    def test_restoring_a_backup_is_logged_after_its_own_entries(self):
        self.s.save_task({'title':'Yedekteki iş'})
        target=Path(self.temp.name)/'yedek.wcalbak'
        self.s.backup(target)
        self.s.save_task({'title':'Sonraki iş'})
        self.s.restore_backup(target,PASSWORD)
        self.assertEqual([(e['action'],e['title']) for e in self.entries()],[('Geri yüklendi','yedek.wcalbak'),('Eklendi','Yedekteki iş')])

    def test_schema_thirteen_starts_the_log_from_the_records_dates(self):
        project=self.s.save_project({'name':'Alfa'})
        task=self.s.save_task({'title':'Biten','project_ids':[project],'status':'Tamamlandı'},attachments=[{'name':'a.txt','data':b'x'}])
        meeting=self.s.save_meeting({'title':'Toplantı','meeting_date':'2026-12-03'})
        conn=self.vault.conn
        conn.execute("UPDATE tasks SET created_at='2026-11-01T09:00',completed_at='2026-11-05T17:00'")
        conn.execute("UPDATE attachments SET created_at='2026-11-02T10:00'")
        conn.execute("UPDATE meetings SET created_at='2026-11-03 08:30:00'")   # as the old meeting application stored it
        conn.execute('DROP TABLE change_log'); conn.execute("UPDATE metadata SET value='13' WHERE key='schema'")
        migrate(conn)
        self.assertEqual(conn.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()[0],SCHEMA_VERSION)
        rows=list(reversed(self.entries()))
        self.assertEqual([(e['at'],e['kind'],e['action'],e['record_id'],e['source']) for e in rows],[
            ('2026-11-01T09:00','İş','Eklendi',task,'Önceki kayıtlar'),('2026-11-02T10:00','İş','Güncellendi',task,'Önceki kayıtlar'),
            ('2026-11-03T08:30:00','Toplantı','Eklendi',meeting,'Önceki kayıtlar'),('2026-11-05T17:00','İş','Güncellendi',task,'Önceki kayıtlar')])
        self.assertEqual((rows[1]['changes'],rows[3]['changes']),([{'f':'attachments','add':['a.txt']}],[{'f':'status','n':'Tamamlandı'}]))
        self.assertEqual(rows[0]['project_names'],['Alfa'])
        migrate(conn)   # the next open does not add them again
        self.assertEqual(len(self.entries()),4)


class WindowTests(Base):
    def setUp(self):
        super().setUp()
        self.window=MainWindow(self.s,notifications=False)

    def tearDown(self):
        self.window.timer.stop(); self.window.deleteLater(); self.app.processEvents()
        super().tearDown()

    def test_logs_button_in_settings_opens_the_filtered_list(self):
        alfa=self.s.save_project({'name':'Alfa'}); beta=self.s.save_project({'name':'Beta'})
        ali=self.s.save_person({'name':'Ali'})
        self.s.save_task({'title':'Alfa işi','project_ids':[alfa]})
        self.s.save_task({'title':'Ali işi','project_ids':[beta],'kind':KINDS[1],'person_id':ali})
        self.window.show_page(PAGES.index('Ayarlar'))
        logs=self.window.body.findChild(QPushButton,'show_change_log')
        self.assertEqual(logs.text(),'LOG Kayıtları')
        seen={}
        def look(dialog):
            grid=dialog.findChild(QTableWidget,'log_table')
            titles=lambda:sorted(grid.item(r,3).text() for r in range(grid.rowCount()))
            seen['all']=titles()
            seen['headers']=[grid.horizontalHeaderItem(c).text() for c in range(grid.columnCount())]
            pick=lambda name,value:(lambda box:box.setCurrentIndex(box.findData(value)))(dialog.findChild(QComboBox,name))
            pick('log_project',alfa); seen['alfa']=titles(); pick('log_project',None)
            pick('log_person',ali); seen['ali']=titles(); pick('log_person',None)
            pick('log_kind','Proje'); seen['projects']=titles(); pick('log_kind',None)
            dialog.findChild(QLineEdit,'log_search').setText('ali işi'); seen['search']=titles()
            seen['changes']=grid.item(0,6).text()
            dialog.findChild(QLineEdit,'log_search').clear()
            dialog.findChild(QDateEdit,'log_start').setDate(QDate.currentDate().addDays(1)); seen['tomorrow']=titles()
            seen['count']=dialog.findChild(QLabel,'log_count').text()
            dialog.accept()
        QTimer.singleShot(50,lambda:look(self.app.activeModalWidget()))
        logs.click()
        self.assertEqual(seen['headers'],['Zaman','Kayıt türü','İşlem','Kayıt','Projeler','Personel','Değişiklikler'])
        self.assertEqual(seen['all'],['Alfa','Alfa işi','Ali','Ali işi','Beta'])
        self.assertEqual(seen['alfa'],['Alfa','Alfa işi'])
        self.assertEqual(seen['ali'],['Ali','Ali işi'])
        self.assertEqual(seen['projects'],['Alfa','Beta'])
        self.assertEqual(seen['search'],['Ali işi'])
        self.assertIn('Sorumlu personel: Ali',seen['changes'])
        self.assertEqual((seen['tomorrow'],seen['count']),([],'0 kayıt'))


if __name__=='__main__':
    unittest.main()
