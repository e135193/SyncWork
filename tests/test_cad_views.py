"""STEP 3D views: drawing the pictures, storing them as hidden encrypted records, and the viewer window."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
sys.path.insert(0,str(Path(__file__).resolve().parent))

from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QToolButton

from step_sample import l_bracket
from syncwork import cad_views
from syncwork.service import Service
from syncwork.storage import SCHEMA_VERSION, Vault
from syncwork.ui import MainWindow, configure_app, open_attachment

PASSWORD='Test-password-123!'
STEP=l_bracket()
_BUNDLE=[]


def bundle():
    """The views of the sample model, drawn once in this process (the app draws them in a separate one)."""
    if not _BUNDLE:
        QApplication.instance() or QApplication([])
        _BUNDLE.append(cad_views.build_bundle(STEP))
    return _BUNDLE[0]


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        configure_app(cls.app)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.vault=Vault(self.root/'test.wcal',PASSWORD,create=True)
        self.s=Service(self.vault)

    def tearDown(self):
        self.s.close_open_copies()
        self.vault.close()
        self.temp.cleanup()

    def step_task(self,**extra):
        task=self.s.save_task({'title':'Model',**extra},attachments=[{'name':'l-braket.step','data':STEP},{'name':'not.txt','data':b'not'}])
        return task,next(a for a in self.s.attachments(task=task) if a['name']=='l-braket.step')


class DrawingTests(Base):
    def test_bundle_has_seven_views_and_the_size(self):
        info,images=cad_views.read_bundle(bundle())
        self.assertEqual(info['views'],['iso','front','back','top','bottom','left','right'])
        self.assertEqual(info['size_mm'],[120.0,80.0,60.0])
        for key,png in images.items():
            self.assertTrue(png.startswith(b'\x89PNG'),key)
        from PySide6.QtGui import QImage
        front=QImage.fromData(images['front'])
        self.assertEqual((front.width(),front.height()),cad_views.IMAGE_SIZE)
        self.assertNotEqual(front.pixelColor(front.width()//2,int(front.height()*0.7)).name(),'#ffffff')   # the base plate is drawn

    def test_views_are_made_in_a_separate_process(self):
        info,images=cad_views.read_bundle(cad_views.make_views(STEP,timeout=120))
        self.assertEqual(len(images),7)
        with self.assertRaises(cad_views.ViewError): cad_views.make_views(b'ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\n',timeout=120)
        with self.assertRaises(InterruptedError): cad_views.make_views(STEP,cancelled=lambda:True)
        with self.assertRaises(cad_views.ViewError): cad_views.read_bundle(b'not a zip')


class StorageTests(Base):
    def test_views_are_hidden_encrypted_records_that_go_with_the_step_file(self):
        task,step=self.step_task()
        self.assertEqual([r['name'] for r in self.s.missing_cad_views()],['l-braket.step'])
        self.assertIsNone(self.s.cad_views(step['id']))
        self.s.save_cad_views(step['id'],bundle())
        self.s.save_cad_views(step['id'],bundle())   # a second save replaces the first
        self.assertEqual(self.s.cad_views(step['id']),bundle())
        self.assertEqual(self.s.missing_cad_views(),[])
        self.assertEqual(sorted(a['name'] for a in self.s.attachments(task=task)),['l-braket.step','not.txt'])
        self.assertEqual(self.s.attachment_stats()['count'],2)
        self.assertEqual(self.s.verify_attachments()['ok'],2)
        self.assertEqual([r['field'] for r in self.s.search_all('views')],[])
        self.assertNotIn(b'Isometric',self.s.vault.attachment_store.path.read_bytes())   # stored encrypted
        with self.assertRaises(ValueError): self.s.save_cad_views(next(a for a in self.s.attachments(task=task) if a['name']=='not.txt')['id'],bundle())
        copy=self.s.copy_task(task)   # a copy gets its own views later
        self.assertEqual(len(self.s.rows('SELECT id FROM attachments WHERE task_id=?',(copy,))),2)
        # removing the STEP file removes its views too
        self.s.save_task({},task,attachments=[{'id':a['id']} for a in self.s.attachments(task=task) if a['name']=='not.txt'])
        self.assertEqual(self.s.rows('SELECT name FROM attachments WHERE task_id=?',(task,)),[{'name':'not.txt'}])

    def test_views_survive_backup_and_restore(self):
        task,step=self.step_task()
        self.s.save_cad_views(step['id'],bundle())
        backup=self.root/'yedek.wcalbak'
        self.assertEqual(self.s.backup(backup)['attachments'],3)
        with tempfile.TemporaryDirectory() as other:
            vault=Vault(Path(other)/'yeni.wcal',PASSWORD,create=True)
            try:
                fresh=Service(vault); fresh.restore_backup(backup,PASSWORD)
                restored=next(a for a in fresh.attachments(task=task) if a['name']=='l-braket.step')
                self.assertEqual(fresh.cad_views(restored['id']),bundle())
            finally: vault.close()

    def test_schema_eight_gets_the_views_column(self):
        task,step=self.step_task()
        with self.vault.transaction():
            self.s.db.execute('DROP INDEX IF EXISTS attachments_views')
            self.s.db.execute('ALTER TABLE attachments DROP COLUMN views_of')
            self.s.db.execute("UPDATE metadata SET value='8' WHERE key='schema'")
        self.s=Service(self.vault)
        self.assertEqual(self.s.db.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()[0],SCHEMA_VERSION)
        self.s.save_cad_views(step['id'],bundle())
        self.assertIsNotNone(self.s.cad_views(step['id']))


class ViewerTests(Base):
    def setUp(self):
        super().setUp()
        self.window=MainWindow(self.s,notifications=False)

    def tearDown(self):
        self.window.view_maker.stop(); self.window.timer.stop(); self.window.hide(); self.window.deleteLater()
        self.app.processEvents()
        super().tearDown()

    def open(self,item,check):
        seen={}
        def look():
            dialog=self.app.activeModalWidget()
            if dialog is None or dialog.objectName()!='cad_viewer':
                QTimer.singleShot(50,look); return
            seen.update(check(dialog)); dialog.accept()
        QTimer.singleShot(50,look)
        open_attachment(self.window,self.s,item)
        return seen

    def test_double_click_shows_isometric_large_and_six_axes(self):
        task,step=self.step_task()
        def check(dialog):
            tiles=[b for b in dialog.findChildren(QToolButton) if b.objectName()=='cad_tile']
            caption=dialog.findChild(QLabel,'cad_main_caption')
            before=(caption.text(),[t.text() for t in tiles])
            tiles[2].click()   # Üst comes to the large view, İzometrik takes its place
            after=(caption.text(),tiles[2].text())
            return dict(before=before,after=after,picture=not dialog.findChild(QLabel,'cad_main_view').pixmap().isNull())
        with patch('syncwork.ui.make_views',return_value=bundle()) as made:
            seen=self.open(step,check)
            self.assertEqual(made.call_count,1)
            self.assertEqual(seen['before'],('İzometrik',['Ön','Arka','Üst','Alt','Sol','Sağ']))
            self.assertEqual(seen['after'],('Üst','İzometrik'))
            self.assertTrue(seen['picture'])
            self.open(step,lambda dialog:{})   # the stored views are used: no second drawing
            self.assertEqual(made.call_count,1)

    def test_failed_drawing_offers_the_cad_program(self):
        task,step=self.step_task()
        with patch('syncwork.ui.make_views',side_effect=cad_views.ViewError('x')), \
             patch('syncwork.ui.QMessageBox.question',return_value=QMessageBox.StandardButton.Yes) as asked, \
             patch('syncwork.ui.open_external') as external:
            open_attachment(self.window,self.s,step)
        asked.assert_called_once()
        self.assertEqual(external.call_args[0][2],'l-braket.step')
        self.assertIsNone(self.s.cad_views(step['id']))

    def test_saved_step_files_get_their_views_in_the_background(self):
        task,step=self.step_task()
        self.window.background_views=True
        with patch('syncwork.ui.make_views',return_value=bundle()):
            self.window.show_page(1)   # every page rebuild queues the STEP files without views
            for _ in range(100):   # up to 5 s
                if self.s.cad_views(step['id']) is not None: break
                QTest.qWait(50)
            self.assertIsNotNone(self.s.cad_views(step['id']))
        self.assertEqual(self.s.missing_cad_views(),[])


if __name__=='__main__':
    unittest.main()
