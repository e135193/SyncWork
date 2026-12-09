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
        self.assertEqual([grid.item(r,4).text() for r in range(grid.rowCount())],['Ali işi'])

    def test_calendar_list(self):
        self.window.show_page(2)
        events=self.window.body.findChild(QTableWidget)
        self.assertEqual(self.entries(events),['Aç / Düzenle','Tamamlandı olarak işaretle'])
        self.assertEqual(self.entries(events,None),['+ Yeni İş','+ Toplantı'])

    def test_projects_page_lists(self):
        self.window.show_page(3)
        grids=self.grids()
        self.assertEqual(self.entries(grids['Proje']),['Projeyi Düzenle','Proje Klasörünü Aç','+ Projeye İş','+ Bilgi Notu','Pasife Al'])
        self.assertEqual(self.entries(grids['Proje'],None),['+ Proje'])
        self.assertEqual(self.entries(grids['Toplantı']),['Aç / Düzenle','Word Çıktısı','Sil…'])
        self.assertEqual(self.entries(grids['Bilgi notu']),['Aç / Düzenle','Bana İş Oluştur','Takip İşi Oluştur','Sil…'])
        self.choose(grids['Proje'],'Pasife Al')
        self.assertFalse(self.s.get('projects',self.project)['active'])
        self.assertEqual(self.grids()['Proje'].rowCount(),0)   # hidden while Show Active Projects is ticked
        from PySide6.QtWidgets import QCheckBox
        self.window.body.findChild(QCheckBox,'show_active').setChecked(False)
        self.assertEqual(self.entries(self.grids()['Proje']),['Projeyi Düzenle','Proje Klasörünü Aç','+ Projeye İş','+ Bilgi Notu','Aktif Yap'])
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

    def test_task_scope_combo(self):
        from PySide6.QtWidgets import QComboBox
        me=self.s.save_person({'name':'Deniz Kaya'})
        self.s.save_task({'title':'Deniz işi','kind':KINDS[1],'person_id':me})
        self.window.show_page(1)
        titles=lambda:sorted(self.window.body.findChild(QTableWidget).item(r,4).text() for r in range(self.window.body.findChild(QTableWidget).rowCount()))
        scope=lambda:self.window.body.findChild(QComboBox,'task_scope')
        pick=lambda value:scope().setCurrentIndex(scope().findData(value))
        self.assertEqual([scope().itemText(i) for i in range(scope().count())],['Tüm İşler','Benim İşlerimi Göster','Takip Ettiğim İşler'])
        self.assertIsNone(scope().currentData())   # all tasks by default
        self.assertEqual(titles(),['Ali işi','Bugünkü iş','Deniz işi'])
        pick('mine')
        self.assertEqual(titles(),['Bugünkü iş'])   # no user picked yet: only tasks without a responsible person
        pick('others')
        self.assertEqual(titles(),['Ali işi','Deniz işi'])
        self.s.set_user_person(me)
        self.window.show_page(1)   # kept after a refresh
        self.assertEqual((scope().currentData(),titles()),('others',['Ali işi']))
        pick('mine')
        self.assertEqual(titles(),['Bugünkü iş','Deniz işi'])
        self.assertEqual([t['title'] for t in self.s.tasks(mine=True)],['Deniz işi','Bugünkü iş'])
        self.assertEqual([t['title'] for t in self.s.tasks(others=True)],['Ali işi'])
        pick(None)
        self.assertEqual(titles(),['Ali işi','Bugünkü iş','Deniz işi'])

    def test_show_active_projects_check_box(self):
        from PySide6.QtWidgets import QCheckBox
        old=self.s.save_project({'name':'Beta','active':False})
        self.window.show_page(3)
        names=lambda:[self.window.body.findChild(QTableWidget).item(r,0).text() for r in range(self.window.body.findChild(QTableWidget).rowCount())]
        box=lambda:self.window.body.findChild(QCheckBox,'show_active')
        self.assertEqual((box().text(),box().isChecked()),('Aktif Projeleri Göster',True))   # ticked by default
        self.assertEqual(names(),['Alfa'])
        box().setChecked(False)
        self.assertEqual(names(),['Alfa','Beta'])   # unticked: all projects
        self.window.show_page(1); self.window.show_page(3)   # kept when another page was shown meanwhile
        self.assertEqual((box().isChecked(),names()),(False,['Alfa','Beta']))
        box().setChecked(True)
        self.s.save_project({'name':'Beta','active':True},old); self.s.save_project({'name':'Alfa','active':False},self.project)
        self.window.show_page(3)
        self.assertEqual((box().isChecked(),names()),(True,['Beta']))
        self.assertTrue(MainWindow(self.s,notifications=False).show_active_projects)   # ticked again after a sign-in

    def test_projects_page_task_scope(self):
        from PySide6.QtWidgets import QComboBox
        me=self.s.save_person({'name':'Deniz Kaya'})
        self.s.save_task({'title':'Deniz işi','kind':KINDS[1],'person_id':me,'project_ids':[self.project]})
        self.s.save_task({'title':'Ali proje işi','kind':KINDS[1],'person_id':self.person,'project_ids':[self.project]})
        self.s.set_user_person(me)
        self.window.show_page(3)
        grid=lambda:self.grids()['Durum']
        titles=lambda:sorted(grid().item(r,4).text() for r in range(grid().rowCount()))
        scope=lambda:self.window.body.findChild(QComboBox,'task_scope')
        pick=lambda value:scope().setCurrentIndex(scope().findData(value))
        self.assertEqual([scope().itemText(i) for i in range(scope().count())],['Tüm İşler','Benim İşlerimi Göster','Takip Ettiğim İşler'])
        self.assertIsNone(scope().currentData())   # all tasks by default
        self.assertEqual(titles(),['Ali proje işi','Bugünkü iş','Deniz işi'])
        pick('mine')
        self.assertEqual(titles(),['Bugünkü iş','Deniz işi'])   # no responsible person, or the user's person
        pick('others')
        self.assertEqual(titles(),['Ali proje işi'])
        self.window.show_page(3)   # kept after a refresh
        self.assertEqual((scope().currentData(),titles()),('others',['Ali proje işi']))
        pick(None)
        self.assertEqual(titles(),['Ali proje işi','Bugünkü iş','Deniz işi'])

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
        self.assertEqual(sorted(grid.item(r,4).text() for r in range(grid.rowCount())),['Bugünkü iş','Engin takip'])
        self.assertEqual(sorted(t['title'] for t in self.s.tasks(person=self.person)),['Ali işi'])   # others unchanged

    # several rows chosen with Ctrl or Shift + click
    def click(self,grid,row,modifier=None):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        QTest.mouseClick(grid.viewport(),Qt.MouseButton.LeftButton,modifier or Qt.KeyboardModifier.NoModifier,grid.visualItemRect(grid.item(row,0)).center())

    def task_rows(self):
        grid=self.window.body.findChild(QTableWidget)
        return grid,{grid.item(r,4).text():r for r in range(grid.rowCount())}

    def task_menu(self,grid,row,*path):
        """The task menu's texts at `row`; with `path` (e.g. 'Durum', 'Devam ediyor') that entry is chosen."""
        menu=self.window.build_task_menu(grid,grid.visualItemRect(grid.item(row,0)).center())
        texts=[a.text() for a in menu.actions() if a.text()]
        if path:
            actions=menu.actions()
            for name in path[:-1]: actions=next(a for a in actions if a.text()==name).menu().actions()
            next(a for a in actions if a.text()==path[-1]).trigger(); self.app.processEvents()
        menu.deleteLater()
        return texts

    def test_ctrl_click_selects_several_tasks_and_the_menu_acts_on_all_of_them(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QShortcut
        from PySide6.QtWidgets import QPushButton
        from syncwork.ui import selected, selected_all
        third=self.s.save_task({'title':'Üçüncü iş'})
        self.window.show_page(1); self.window.open_tasks(mode='Tümü')
        grid,rows=self.task_rows()
        self.click(grid,rows['Bugünkü iş']); self.click(grid,rows['Üçüncü iş'],Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(set(selected_all(grid)),{self.task,third})
        self.assertEqual(selected(grid),third)   # the row clicked last
        entries=self.task_menu(grid,rows['Bugünkü iş'])   # on a selected row: the menu is for both
        self.assertEqual(entries,['2 iş seçili','Durum','Öncelik','Disiplin','Bugün Odaklan bölümüne sabitle','Kopyala','Yapıştır','Sil…'])
        self.task_menu(grid,rows['Bugünkü iş'],'Durum','Devam ediyor')
        self.assertEqual([self.s.get('tasks',i)['status'] for i in (self.task,third,self.follow)],['Devam ediyor','Devam ediyor','Yapılacak'])
        # a right-click outside the selection selects that row alone
        grid,rows=self.task_rows()
        self.click(grid,rows['Bugünkü iş']); self.click(grid,rows['Üçüncü iş'],Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.task_menu(grid,rows['Ali işi'])[0],'Aç / Düzenle')
        self.assertEqual(selected_all(grid),[self.follow])
        # Shift + click selects a range; the toolbar buttons act on all of it
        grid,rows=self.task_rows()
        self.click(grid,0); self.click(grid,grid.rowCount()-1,Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(len(selected_all(grid)),3)
        next(b for b in self.window.body.findChildren(QPushButton) if b.text()=='Sabitle / Kaldır').click()
        self.assertEqual([self.s.get('tasks',i)['pinned'] for i in (self.task,third,self.follow)],[1,1,1])
        grid,rows=self.task_rows(); self.click(grid,0); self.click(grid,grid.rowCount()-1,Qt.KeyboardModifier.ShiftModifier)
        next(b for b in self.window.body.findChildren(QPushButton) if b.text()=='Tamamlandı').click()
        self.assertEqual({self.s.get('tasks',i)['status'] for i in (self.task,third,self.follow)},{'Tamamlandı'})
        # Ctrl+C / Ctrl+V copy several tasks at once
        grid,rows=self.task_rows()
        self.click(grid,rows['Bugünkü iş']); self.click(grid,rows['Ali işi'],Qt.KeyboardModifier.ControlModifier)
        keys={k.key().toString():k for k in grid.findChildren(QShortcut)}
        keys['Ctrl+C'].activated.emit()
        self.assertIn('2 iş kopyalandı',self.window.statusBar().currentMessage())
        keys['Ctrl+V'].activated.emit()
        self.assertEqual(sorted(t['title'] for t in self.s.tasks()),['Ali işi','Ali işi (kopya)','Bugünkü iş','Bugünkü iş (kopya)','Üçüncü iş'])
        # deleting several asks once
        grid,rows=self.task_rows()
        self.click(grid,rows['Ali işi (kopya)']); self.click(grid,rows['Bugünkü iş (kopya)'],Qt.KeyboardModifier.ControlModifier)
        with patch('syncwork.ui.QMessageBox.question',return_value=QMessageBox.StandardButton.Yes) as asked:
            self.task_menu(grid,rows['Ali işi (kopya)'],'Sil…')
        self.assertEqual(asked.call_count,1); self.assertIn('Seçilen 2 iş',asked.call_args.args[2])
        self.assertEqual(sorted(t['title'] for t in self.s.tasks()),['Ali işi','Bugünkü iş','Üçüncü iş'])

    def test_ctrl_click_on_other_lists(self):
        from PySide6.QtCore import Qt
        other=self.s.save_meeting({'title':'Aylık','meeting_date':now().date().isoformat(),'meeting_time':'16:00'})
        self.window.show_page(4)
        grid=self.window.body.findChild(QTableWidget)
        self.click(grid,0); self.click(grid,1,Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.entries(grid),['2 kayıt seçili','Seçilenleri Sil…'])
        with patch('syncwork.ui.QMessageBox.question',return_value=QMessageBox.StandardButton.Yes) as asked:
            self.choose(grid,'Seçilenleri Sil…')
        self.assertEqual(asked.call_count,1)
        self.assertEqual((self.s.get('meetings',self.meeting),self.s.get('meetings',other)),(None,None))
        # People: several made inactive at once; Ctrl+C copies the selected rows for Excel
        self.s.save_person({'name':'Ayşe','email':'ayse@example.com'})
        self.window.show_page(5)
        people=self.window.body.findChild(QTableWidget)
        self.click(people,0); self.click(people,1,Qt.KeyboardModifier.ControlModifier)
        from PySide6.QtTest import QTest
        QTest.keyClick(people,Qt.Key.Key_C,Qt.KeyboardModifier.ControlModifier)
        lines=QApplication.clipboard().text().splitlines()
        self.assertEqual([line.split('\t')[:2] for line in lines],[['Ali',''],['Ayşe','ayse@example.com']])
        self.assertEqual(self.entries(people),['2 kayıt seçili','Seçilenleri Pasife Al','Seçilenleri Aktif Yap'])
        self.choose(people,'Seçilenleri Pasife Al')
        self.assertEqual({p['active'] for p in self.s.rows('SELECT active FROM people')},{0})
        # Overview: the tasks among several agenda rows are marked done together
        self.s.save_task({'title':'İkinci iş','planned_at':now().date().isoformat()+'T11:00'})
        self.window.show_page(0)
        today=self.grids()['Saat']
        rows={today.item(r,2).text():r for r in range(today.rowCount())}
        self.click(today,rows['Bugünkü iş']); self.click(today,rows['İkinci iş'],Qt.KeyboardModifier.ControlModifier)
        self.choose(today,'Seçilen işleri tamamlandı olarak işaretle',rows['Bugünkü iş'])
        self.assertEqual({t['status'] for t in self.s.tasks() if t['title'] in ('Bugünkü iş','İkinci iş')},{'Tamamlandı'})

    def test_several_changes_are_saved_together_or_not_at_all(self):
        from syncwork.storage import Vault
        second=self.s.save_task({'title':'İkinci'})
        with self.assertRaises(ValueError):
            self.s.each(lambda ident:self.s.save_task({'status':'Devam ediyor' if ident==self.task else 'Yok böyle'},ident),[self.task,second])
        self.assertEqual(self.s.get('tasks',self.task)['status'],'Yapılacak')   # the first change was undone too
        self.s.each(lambda ident:self.s.save_task({'priority':'Yüksek'},ident),[self.task,second])
        path=self.vault.path; self.window.timer.stop(); self.vault.close()
        self.vault=Vault(path,PASSWORD); self.s=Service(self.vault)   # saved to disk
        self.assertEqual([self.s.get('tasks',i)['priority'] for i in (self.task,second)],['Yüksek','Yüksek'])

    def test_attachment_list_saves_and_removes_several_files(self):
        from PySide6.QtCore import Qt
        from syncwork.ui import AttachmentPanel
        task=self.s.save_task({'title':'Ekli'},attachments=[{'name':'a.txt','data':b'bir'},{'name':'b.txt','data':b'iki'},{'name':'c.txt','data':b'uc'}])
        panel=AttachmentPanel(self.s,self.s.attachments(task=task))
        grid=panel.gallery
        self.click(grid,0); self.click(grid,2,Qt.KeyboardModifier.ControlModifier)
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder)/'a.txt').write_bytes(b'eski')   # a file of that name is kept
            with patch('syncwork.ui.QFileDialog.getExistingDirectory',return_value=folder), patch('syncwork.ui.QMessageBox.information'):
                panel.save_selected()
            self.assertEqual({p.name:p.read_bytes() for p in Path(folder).iterdir()},{'a.txt':b'eski','a (2).txt':b'bir','c.txt':b'uc'})
        panel.remove_selected()
        self.assertEqual([i['name'] for i in panel.value()],['b.txt'])
        panel.deleteLater()


if __name__=='__main__':
    unittest.main()
