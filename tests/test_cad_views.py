"""STEP 3D views: drawing the pictures, storing them as hidden encrypted records, and the viewer window."""
import os
import sys
import tempfile
import io
import json
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
sys.path.insert(0,str(Path(__file__).resolve().parent))

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QGraphicsView, QLabel, QMessageBox, QToolButton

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


def old_bundle(*dropped):
    """The same views as an earlier version stored them: by default as the first one (info.json without image_size
    or version); `dropped` names the keys to leave out instead."""
    out=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(bundle())) as source, zipfile.ZipFile(out,'w',zipfile.ZIP_STORED) as copy:
        for name in source.namelist():
            data=source.read(name)
            if name==cad_views.INFO:
                info=json.loads(data); [info.pop(key) for key in dropped or ('image_size','version')]; data=json.dumps(info)
            copy.writestr(name,data)
    return out.getvalue()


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
        task=self.s.save_task({'title':'Model',**extra},attachments=[{'name':'l-bracket.step','data':STEP},{'name':'not.txt','data':b'not'}])
        return task,next(a for a in self.s.attachments(task=task) if a['name']=='l-bracket.step')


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
        self.assertEqual(info['image_size'],list(cad_views.IMAGE_SIZE)); self.assertFalse(cad_views.outdated(info))
        self.assertTrue(cad_views.outdated({'views':info['views']}))   # stored by an earlier version (900 × 680)
        self.assertNotEqual(front.pixelColor(front.width()//2,int(front.height()*0.7)).name(),'#ffffff')   # the base plate is drawn

    def test_views_use_the_models_own_colours(self):
        import numpy
        def shown(colors=None):
            vertices,faces,face_colors=cad_views.mesh_from_step(l_bracket(colors=colors))
            self.assertEqual(len(face_colors),len(faces))
            return vertices,faces,face_colors,{tuple(int(v) for v in c) for c in numpy.unique(face_colors,axis=0)}
        def near(found,expected):   # glTF stores linear light in 8 bits, so dark tones come back a step or two off
            self.assertEqual(len(found),len(expected))
            for a,b in zip(sorted(found),sorted(expected)):
                self.assertLessEqual(max(abs(x-y) for x,y in zip(a,b)),3,(found,expected))
        self.assertEqual(shown()[3],{(*cad_views.BASE_COLOR,255)})   # no colours in the file: steel blue as before
        near(shown({'solid':(0.8,0.1,0.1)})[3],{(204,26,26,255)})   # sRGB as in the file (glTF keeps linear light)
        bottom={2:(0.1,0.6,0.2)}   # only the bottom face coloured: the rest is plain grey, not steel blue
        near(shown(bottom)[3],{(26,153,51,255),(*cad_views.PLAIN_COLOR,255)})
        vertices,faces,colors,_=shown({'solid':(0.8,0.1,0.1),**bottom})
        from PySide6.QtGui import QImage
        front=QImage.fromData(cad_views.render(vertices,faces,(0.0,-1.0,0.0),(0.0,0.0,1.0),size=(450,340),colors=colors))
        red=front.pixelColor(front.width()//2,int(front.height()*0.7))   # the base plate, seen from the front
        self.assertGreater(red.red(),red.green()+80); self.assertGreater(red.red(),red.blue()+80)
        under=QImage.fromData(cad_views.render(vertices,faces,(0.0,0.0,-1.0),(0.0,-1.0,0.0),size=(450,340),colors=colors))
        green=under.pixelColor(under.width()//2,under.height()//2)   # the bottom face
        self.assertGreater(green.green(),green.red()+60)
        info=cad_views.read_bundle(bundle())[0]
        self.assertEqual(info['version'],cad_views.VERSION)
        self.assertTrue(cad_views.needs_drawing(old_bundle('version')))   # sharp but steel blue: drawn again
        self.assertFalse(cad_views.needs_drawing(bundle()))

    def test_views_are_made_in_a_separate_process(self):
        info,images=cad_views.read_bundle(cad_views.make_views(STEP,timeout=120))
        self.assertEqual(len(images),7)
        with self.assertRaises(cad_views.ViewError): cad_views.make_views(b'ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\n',timeout=120)
        with self.assertRaises(InterruptedError): cad_views.make_views(STEP,cancelled=lambda:True)
        with self.assertRaises(cad_views.ViewError): cad_views.read_bundle(b'not a zip')

    def test_a_broken_pipe_stops_the_drawing_process(self):
        from unittest.mock import MagicMock
        process=MagicMock(returncode=None); process.communicate.side_effect=BrokenPipeError('pipe closed')
        with patch('syncwork.cad_views.subprocess.Popen',return_value=process):
            with self.assertRaises(cad_views.ViewError) as caught: cad_views.make_views(STEP,timeout=5)
        process.kill.assert_called_once()   # otherwise the child would wait for its input forever
        self.assertIn('pipe closed',str(caught.exception))


class StorageTests(Base):
    def test_views_are_hidden_encrypted_records_that_go_with_the_step_file(self):
        task,step=self.step_task()
        self.assertEqual([r['name'] for r in self.s.missing_cad_views()],['l-bracket.step'])
        self.assertIsNone(self.s.cad_views(step['id']))
        self.s.save_cad_views(step['id'],bundle())
        self.s.save_cad_views(step['id'],bundle())   # a second save replaces the first
        self.assertEqual(self.s.cad_views(step['id']),bundle())
        self.assertEqual(self.s.missing_cad_views(),[])
        self.assertEqual(sorted(a['name'] for a in self.s.attachments(task=task)),['l-bracket.step','not.txt'])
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
                restored=next(a for a in fresh.attachments(task=task) if a['name']=='l-bracket.step')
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
            view=dialog.findChild(QGraphicsView,'cad_main_view')
            return dict(before=before,after=after,picture=not view.scene().items()[0].pixmap().isNull())
        with patch('syncwork.ui.make_views',return_value=bundle()) as made:
            seen=self.open(step,check)
            self.assertEqual(made.call_count,1)
            self.assertEqual(seen['before'],('İzometrik',['Ön','Arka','Üst','Alt','Sol','Sağ']))
            self.assertEqual(seen['after'],('Üst','İzometrik'))
            self.assertTrue(seen['picture'])
            self.open(step,lambda dialog:{})   # the stored views are used: no second drawing
            self.assertEqual(made.call_count,1)

    def test_tiles_are_filled_by_their_picture_with_the_name_on_top(self):
        task,step=self.step_task()
        def check(dialog):
            tile=[b for b in dialog.findChildren(QToolButton) if b.objectName()=='cad_tile'][0]
            tile.resize(300,300); image=tile.grab().toImage()
            dark=lambda x,y:image.pixelColor(x,y).value()<120
            top=[(x,y) for y in range(0,34) for x in range(0,300,2) if dark(x,y)]   # the picture starts lower: only the name is here
            drawn=[x for y in range(40,262,4) for x in range(4,296,2) if image.pixelColor(x,y).name()!='#ffffff']
            return dict(text=tile.text(),name_on_top=bool(top),spread=(min(drawn),max(drawn)),corner=image.pixelColor(10,290).name(),icon=tile.icon().isNull())
        with patch('syncwork.ui.make_views',return_value=bundle()):
            seen=self.open(step,check)
        self.assertEqual((seen['text'],seen['name_on_top'],seen['icon']),('Ön',True,True))
        self.assertEqual(seen['corner'],'#ffffff')   # the white of the picture, not the grey of a button
        self.assertLess(seen['spread'][0],40); self.assertGreater(seen['spread'][1],260)   # the model spans the tile's width

    def test_large_view_zooms_with_the_wheel_and_moves_by_dragging(self):
        task,step=self.step_task()
        def check(dialog):
            self.app.processEvents()
            view=dialog.findChild(QGraphicsView,'cad_main_view'); screen=view.viewport()
            fitted=view.transform().m11()
            spot=QPointF(screen.width()/2,screen.height()/2)
            QApplication.sendEvent(screen,QWheelEvent(spot,screen.mapToGlobal(spot),QPoint(),QPoint(0,120),Qt.MouseButton.NoButton,
                                                      Qt.KeyboardModifier.NoModifier,Qt.ScrollPhase.NoScrollPhase,False))
            zoomed=view.transform().m11()
            start=view.horizontalScrollBar().value()
            to=spot+QPointF(60,0)
            for kind,at,buttons in [(QEvent.Type.MouseButtonPress,spot,Qt.MouseButton.LeftButton),(QEvent.Type.MouseMove,to,Qt.MouseButton.LeftButton),
                                    (QEvent.Type.MouseButtonRelease,to,Qt.MouseButton.NoButton)]:
                QApplication.sendEvent(screen,QMouseEvent(kind,at,screen.mapToGlobal(at),Qt.MouseButton.LeftButton,buttons,Qt.KeyboardModifier.NoModifier))
            moved=view.horizontalScrollBar().value()-start
            for _ in range(30): view.zoom(1.25)
            biggest=view.transform().m11()
            [b for b in dialog.findChildren(QToolButton) if b.objectName()=='cad_tile'][0].click()   # another view: fitted again
            return dict(fitted=fitted,zoomed=zoomed,moved=moved,biggest=biggest,again=(view.fitted,view.transform().m11()))
        with patch('syncwork.ui.make_views',return_value=bundle()):
            seen=self.open(step,check)
        self.assertAlmostEqual(seen['zoomed'],seen['fitted']*1.2,places=4)   # one wheel step
        self.assertEqual(seen['moved'],-60)   # dragged 60 px to the right: the picture follows the mouse
        self.assertTrue(seen['zoomed']<seen['biggest']<=4)   # zooming stops at 4 screen pixels per picture pixel
        self.assertTrue(seen['again'][0]); self.assertAlmostEqual(seen['again'][1],seen['fitted'],places=4)

    def test_failed_drawing_offers_the_cad_program(self):
        task,step=self.step_task()
        with patch('syncwork.ui.make_views',side_effect=cad_views.ViewError('x')), \
             patch('syncwork.ui.QMessageBox.question',return_value=QMessageBox.StandardButton.Yes) as asked, \
             patch('syncwork.ui.open_external') as external:
            open_attachment(self.window,self.s,step)
        asked.assert_called_once()
        self.assertEqual(external.call_args[0][2],'l-bracket.step')
        self.assertIsNone(self.s.cad_views(step['id']))

    def test_outdated_views_are_shown_and_drawn_again_sharper_in_the_background(self):
        task,step=self.step_task()
        self.s.save_cad_views(step['id'],old_bundle())
        self.assertTrue(cad_views.needs_drawing(self.s.cad_views(step['id'])))
        self.window.background_views=True
        with patch('syncwork.ui.make_views') as made, patch.object(self.window.view_maker,'add') as queued:
            seen=self.open(step,lambda dialog:{'shown':dialog.findChild(QGraphicsView,'cad_main_view') is not None})
        self.assertEqual((seen['shown'],made.called),(True,False))   # the old views are shown at once
        queued.assert_called_once_with(step['id'])
        maker=self.window.view_maker
        def finish(new):   # as when the background drawing of this file has just ended
            done=threading.Thread(target=lambda:None); done.start(); done.join()
            maker.current={'id':step['id'],'thread':done,'bundle':new}; maker.tick()
        finish(bundle())
        stored=self.s.cad_views(step['id'])
        self.assertEqual(stored,bundle()); self.assertFalse(cad_views.needs_drawing(stored))   # replaced
        self.assertEqual(len(self.s.rows('SELECT id FROM attachments WHERE views_of=?',(step['id'],))),1)
        finish(old_bundle())   # up-to-date views are not replaced
        self.assertEqual(self.s.cad_views(step['id']),bundle())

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

    def test_after_sign_in_views_of_an_earlier_version_are_drawn_again(self):
        steps=[self.step_task()[1] for _ in range(3)]
        old,current,missing=(s['id'] for s in steps)
        self.s.save_cad_views(old,old_bundle('version'))   # sharp, but all steel blue
        self.s.save_cad_views(current,bundle())
        self.assertEqual([r['id'] for r in self.s.cad_attachments()],[old,current,missing])
        self.window.background_views=True
        drawn=[]
        def draw(data,**options):
            drawn.append(data); return bundle()
        with patch('syncwork.ui.make_views',side_effect=draw):
            self.window.show_page(1)   # the first page after sign-in queues every STEP file
            for _ in range(200):   # up to 10 s
                if not any(cad_views.needs_drawing(self.s.cad_views(i)) for i in (old,missing)) and not self.window.view_maker.pending: break
                QTest.qWait(50)
        self.assertEqual([self.s.cad_views(i) for i in (old,current,missing)],[bundle()]*3)
        self.assertEqual(len(drawn),2)   # the up-to-date views were left alone
        with patch.object(self.window.view_maker,'add') as queued:
            self.window.show_page(1)   # later rebuilds only queue files without views
        queued.assert_not_called()


if __name__=='__main__':
    unittest.main()
