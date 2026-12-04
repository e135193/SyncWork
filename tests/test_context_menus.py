"""Right-click menus on every screen's lists."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')

from PySide6.QtCore import QPoint, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QTableWidget

from syncwork.service import KINDS, Service, now
from syncwork.storage import Vault
from syncwork.ui import MainWindow, configure_app

PASSWORD='Test-password-123!'


class ContextMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        configure_app(cls.app)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.vault=Vault(Path(self.temp.name)/'test.wcal',PASSWORD,create=True)
        self.s=Service(self.vault)
        self.window=MainWindow(self.s,notifications=False)
        today=now().date().isoformat()
        self.project=self.s.save_project({'name':'Alfa'})
        self.person=self.s.save_person({'name':'Ali'})
        self.task=self.s.save_task({'title':'Bugünkü iş','project_ids':[self.project],'planned_at':today+'T10:00'})
        self.follow=self.s.save_task({'title':'Ali işi','kind':KINDS[1],'person_id':self.person,'due_at':'2026-01-01T09:00'})
        self.meeting=self.s.save_meeting({'title':'Haftalık','meeting_date':today,'meeting_time':'14:00','project_ids':[self.project]})
        self.note=self.s.save_note('Toplantı notu',meeting=self.meeting,project_ids=[self.project])

    def tearDown(self):
        self.window.timer.stop(); self.window.hide(); self.window.deleteLater()
        self.app.processEvents()
        self.vault.close(); self.temp.cleanup()

    def grids(self):
        return {t.horizontalHeaderItem(0).text():t for t in self.window.body.findChildren(QTableWidget) if t.columnCount() and t.horizontalHeaderItem(0)}

    def entries(self,grid,row=0):
        """The menu texts for a row (or, with row=None, for the empty space below the rows)."""
        point=grid.visualItemRect(grid.item(row,0)).center() if row is not None else QPoint(5,grid.viewport().height()-5)
        menu=grid.build_menu(point)
        try: return [a.text() for a in menu.actions() if a.text()] if menu else []
        finally: menu and menu.deleteLater()

    def choose(self,grid,text,row=0):
        point=grid.visualItemRect(grid.item(row,0)).center() if row is not None else QPoint(5,grid.viewport().height()-5)
        menu=grid.build_menu(point)
        next(a for a in menu.actions() if a.text()==text).trigger()
        self.app.processEvents(); menu.deleteLater()

    def test_overview_lists(self):
        self.window.show_page(0)
        grids=self.grids()
        today=grids['Saat']
        rows={today.item(r,2).text():r for r in range(today.rowCount())}
        self.assertEqual(self.entries(today,rows['Bugünkü iş']),['Aç / Düzenle','Tamamlandı olarak işaretle'])
        self.assertEqual(self.entries(today,rows['Haftalık']),['Aç / Düzenle','Word Çıktısı'])
        self.assertEqual(self.entries(today,None),['+ Yeni İş','+ Toplantı'])
        self.assertEqual(self.entries(grids['Sorumlu']),['İşlerini Göster','Kişiyi Düzenle'])
        self.choose(today,'Tamamlandı olarak işaretle',rows['Bugünkü iş'])
        self.assertEqual(self.s.get('tasks',self.task)['status'],'Tamamlandı')
        self.choose(self.grids()['Sorumlu'],'İşlerini Göster')
        self.assertEqual(self.window.page_index,1)
        grid=self.window.body.findChild(QTableWidget)
        self.assertEqual([grid.item(r,3).text() for r in range(grid.rowCount())],['Ali işi'])

    def test_calendar_list(self):
        self.window.show_page(2)
        events=self.window.body.findChild(QTableWidget)
        self.assertEqual(self.entries(events),['Aç / Düzenle','Tamamlandı olarak işaretle'])
        self.assertEqual(self.entries(events,None),['+ Yeni İş','+ Toplantı'])

    def test_projects_page_lists(self):
        self.window.show_page(3)
        grids=self.grids()
        self.assertEqual(self.entries(grids['Proje']),['Projeyi Düzenle','+ Projeye İş','+ Bilgi Notu','Pasife Al'])
        self.assertEqual(self.entries(grids['Proje'],None),['+ Proje'])
        self.assertEqual(self.entries(grids['Toplantı']),['Aç / Düzenle','Word Çıktısı','Sil…'])
        self.assertEqual(self.entries(grids['Bilgi notu']),['Aç / Düzenle','Bana İş Oluştur','Takip İşi Oluştur','Sil…'])
        self.choose(grids['Proje'],'Pasife Al')
        self.assertFalse(self.s.get('projects',self.project)['active'])
        self.assertEqual(self.entries(self.grids()['Proje']),['Projeyi Düzenle','+ Projeye İş','+ Bilgi Notu','Aktif Yap'])
        with patch('syncwork.ui.QMessageBox.question',return_value=QMessageBox.StandardButton.Yes):
            self.choose(self.grids()['Bilgi notu'],'Sil…')
        self.assertIsNone(self.s.get('notes',self.note))

    def test_meetings_and_people_pages(self):
        self.window.show_page(4)
        grid=self.window.body.findChild(QTableWidget)
        self.assertEqual(self.entries(grid),['Aç / Düzenle','Word Çıktısı','Sil…'])
        self.assertEqual(self.entries(grid,None),['+ Toplantı','Eski Verileri Aktar'])
        with patch('syncwork.ui.QMessageBox.question',return_value=QMessageBox.StandardButton.No):
            self.choose(grid,'Sil…')
        self.assertIsNotNone(self.s.get('meetings',self.meeting))   # asked first
        with patch('syncwork.ui.QMessageBox.question',return_value=QMessageBox.StandardButton.Yes):
            self.choose(self.window.body.findChild(QTableWidget),'Sil…')
        self.assertIsNone(self.s.get('meetings',self.meeting))
        self.window.show_page(5)
        people=self.window.body.findChild(QTableWidget)
        self.assertEqual(self.entries(people),['Düzenle','İşlerini Göster','Pasife Al'])
        self.assertEqual(self.entries(people,None),['+ Personel','Excel’den Aktar'])
        self.choose(people,'Pasife Al')
        self.assertFalse(self.s.get('people',self.person)['active'])

    def test_meeting_window_and_search_results(self):
        seen={}
        def look(dialog):
            notes=dialog.findChild(QTableWidget,'meeting_info_notes'); linked=dialog.findChild(QTableWidget,'meeting_linked_tasks')
            seen['notes']=self.entries(notes); seen['blank']=self.entries(notes,None); seen['linked']=self.entries(linked) if linked.rowCount() else []
            dialog.reject()
        self.s.save_task({'meeting_id':self.meeting},self.task)
        QTimer.singleShot(50,lambda:look(self.app.activeModalWidget()))
        self.window.edit_meeting(self.meeting)
        self.assertEqual(seen,{'notes':['Aç / Düzenle','Bana İş Oluştur','Takip İşi Oluştur','Sil…'],'blank':['+ Bilgi Notu'],
                               'linked':['Aç / Düzenle','Tamamlandı olarak işaretle']})
        def search(popup):
            grid=popup.findChild(QTableWidget,'global_search_results')
            seen['search']=self.entries(grid); popup.reject()
        self.window.global_search.setText('haftalık')
        QTimer.singleShot(50,lambda:search(self.app.activeModalWidget()))
        self.window.global_search_popup()
        self.assertEqual(seen['search'],['Aç'])

    def test_show_my_tasks_check_box(self):
        from PySide6.QtWidgets import QCheckBox
        me=self.s.save_person({'name':'Deniz Kaya'})
        self.s.save_task({'title':'Deniz işi','kind':KINDS[1],'person_id':me})
        self.window.show_page(1)
        titles=lambda:sorted(self.window.body.findChild(QTableWidget).item(r,3).text() for r in range(self.window.body.findChild(QTableWidget).rowCount()))
        self.assertEqual(titles(),['Ali işi','Bugünkü iş','Deniz işi'])
        box=self.window.body.findChild(QCheckBox,'show_mine')
        self.assertEqual(box.text(),'Benim İşlerimi Göster')
        box.setChecked(True)
        self.assertEqual(titles(),['Bugünkü iş'])   # no user picked yet: only tasks without a responsible person
        self.s.set_user_person(me)
        self.window.show_page(1)   # kept after a refresh
        self.assertTrue(self.window.body.findChild(QCheckBox,'show_mine').isChecked())
        self.assertEqual(titles(),['Bugünkü iş','Deniz işi'])
        self.assertEqual([t['title'] for t in self.s.tasks(mine=True)],['Deniz işi','Bugünkü iş'])
        self.window.body.findChild(QCheckBox,'show_mine').setChecked(False)
        self.assertEqual(titles(),['Ali işi','Bugünkü iş','Deniz işi'])

    def test_show_tasks_of_the_user_includes_their_own_tasks(self):
        me=self.s.save_person({'name':'Engin Kavak'})
        self.s.save_task({'title':'Engin takip','kind':KINDS[1],'person_id':me})
        self.s.set_user_person(me)
        self.window.show_page(5)
        people=self.window.body.findChild(QTableWidget)
        rows={people.item(r,0).text():r for r in range(people.rowCount())}
        self.assertEqual((people.item(rows['Engin Kavak'],4).text(),people.item(rows['Ali'],4).text()),('2','1'))   # open tasks
        self.choose(people,'İşlerini Göster',rows['Engin Kavak'])
        grid=self.window.body.findChild(QTableWidget)
        self.assertEqual(sorted(grid.item(r,3).text() for r in range(grid.rowCount())),['Bugünkü iş','Engin takip'])
        self.assertEqual(sorted(t['title'] for t in self.s.tasks(person=self.person)),['Ali işi'])   # others unchanged


if __name__=='__main__':
    unittest.main()
