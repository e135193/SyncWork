"""KiCad attachments: content checks, drawing without KiCad, the viewer window and opening in KiCad."""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
sys.path.insert(0,str(Path(__file__).resolve().parent))   # kicad_sample

from PySide6.QtCore import QRectF, QTimer
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QCheckBox, QGraphicsView, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QWidget

from syncwork.attachments import inspect_file, type_label
from syncwork.kicad_view import VIAS, KiCadError, build, field_layout, hidden, kicad_program, parse, plain
from syncwork.service import Service
from syncwork.storage import Vault
from syncwork.ui import configure_app, open_attachment, open_external

PASSWORD='Test-password-123!'
DEMOS=Path(os.environ.get('LOCALAPPDATA','.'))/'Programs/KiCad/10.0/share/kicad/demos'

SCH=b'''(kicad_sch (version 20231120) (generator "eeschema") (paper "A4")
  (title_block (title "Deneme"))
  (lib_symbols
    (symbol "Device:R" (pin_numbers (hide yes)) (pin_names (offset 0))
      (property "Reference" "R" (at 2.032 0 90) (effects (font (size 1.27 1.27))))
      (symbol "R_0_1" (rectangle (start -1.016 -2.54) (end 1.016 2.54) (stroke (width 0.254)) (fill (type none))))
      (symbol "R_1_1"
        (pin passive line (at 0 3.81 270) (length 1.27) (name "~" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
        (pin passive line (at 0 -3.81 90) (length 1.27) (name "~" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27))))))))
  (wire (pts (xy 50 50) (xy 60 50)) (stroke (width 0) (type default)))
  (junction (at 50 50) (diameter 0) (color 0 0 0 0))
  (no_connect (at 70 70))
  (label "VPP{slash}MCLR" (at 52 50 0) (effects (font (size 1.27 1.27)) (justify left bottom)))
  (global_label "GND" (shape input) (at 60 50 180) (effects (font (size 1.27 1.27)) (justify right)))
  (symbol (lib_id "Device:R") (at 50 60 90) (unit 1)
    (property "Reference" "R1" (at 50 58 90) (effects (font (size 1.27 1.27))))
    (property "Value" "10K" (at 50 60 90) (effects (font (size 1.27 1.27))))
    (property "Footprint" "R_0805" (at 50 60 0) (effects (font (size 1.27 1.27)) (hide yes)))))
'''
PCB=b'''(kicad_pcb (version 20240108) (generator "pcbnew")
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
  (footprint "R_0805" (layer "F.Cu") (at 20 20 90)
    (property "Reference" "R1" (at 0 -1.5 90) (layer "F.SilkS") (effects (font (size 1 1))))
    (property "Value" "10K" (at 0 1.5 90) (layer "F.Fab") (effects (font (size 1 1))))
    (fp_line (start -1 -0.6) (end 1 -0.6) (stroke (width 0.12) (type solid)) (layer "F.SilkS"))
    (pad "1" smd roundrect (at -0.9 0 90) (size 1 1.2) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25))
    (pad "2" thru_hole circle (at 0.9 0 90) (size 1.5 1.5) (drill 0.8) (layers "*.Cu" "*.Mask")))
  (segment (start 10 10) (end 20 10) (width 0.25) (layer "F.Cu") (net 1))
  (arc (start 20 10) (mid 22 12) (end 20 14) (width 0.25) (layer "B.Cu") (net 1))
  (via (at 20 14) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net 1))
  (zone (net 1) (layer "B.Cu") (filled_polygon (layer "B.Cu") (pts (xy 5 5) (xy 35 5) (xy 35 25) (xy 5 25))))
  (gr_rect (start 0 0) (end 40 30) (stroke (width 0.1) (type default)) (fill none) (layer "Edge.Cuts"))
  (gr_text "Kart" (at 10 25 0) (layer "F.SilkS") (effects (font (size 1.5 1.5)))))
'''
MOD=b'''(footprint "SOT-23" (version 20240108) (layer "F.Cu")
  (fp_text reference "REF**" (at 0 -2.5) (layer "F.SilkS") (effects (font (size 1 1))))
  (pad "1" smd rect (at -0.95 1 0) (size 0.6 0.7) (layers "F.Cu" "F.Paste" "F.Mask"))
  (pad "2" smd rect (at 0.95 1 0) (size 0.6 0.7) (layers "F.Cu" "F.Paste" "F.Mask"))
  (pad "3" smd rect (at 0 -1 0) (size 0.6 0.7) (layers "F.Cu" "F.Paste" "F.Mask")))
'''
PRO=b'{\n  "meta": {"filename": "kart.kicad_pro", "version": 1}\n}\n'
SYM=b'(kicad_symbol_lib (version 20231120) (generator "kicad_symbol_editor"))\n'


def drawn_pixels(scene,view,size=(400,300)):
    """How many pixels of a rendering differ from the background."""
    image=QImage(*size,QImage.Format.Format_RGB32); background=scene.backgroundBrush().color()
    image.fill(background)
    painter=QPainter(image); scene.render(painter,QRectF(0,0,*size),view); painter.end()
    rgb=background.rgb()
    return sum(1 for y in range(0,size[1],2) for x in range(0,size[0],2) if image.pixel(x,y)!=rgb)


class KiCadFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        configure_app(cls.app)

    def test_attachments_accept_kicad_files_by_content(self):
        for name,data in [('sema.kicad_sch',SCH),('kart.kicad_pcb',PCB),('sot.kicad_mod',MOD),('kart.kicad_pro',PRO),('lib.kicad_sym',SYM),
                          ('eski.kicad_mod',b'\xef\xbb\xbf\n(module "R" (layer F.Cu))')]:
            self.assertEqual(type_label(name),'KiCad')
            self.assertEqual(inspect_file(name,data)['name'],name)
        for name,data in [('kart.kicad_pcb',SCH),('sema.kicad_sch',b'MZ\x90\x00'),('kart.kicad_pro',b'(kicad_pcb)'),('lib.kicad_sym',MOD)]:
            with self.assertRaises(ValueError,msg=name): inspect_file(name,data)

    def test_parser_reads_strings_atoms_and_markup(self):
        self.assertEqual(parse(b'(a "b \\"c\\"" (d 1 2) "x\\ny")'),['a','b "c"',['d','1','2'],'x\ny'])
        for bad in (b'',b'(a (b)',b'(a))',b'a b',b'(a)(b)'):
            with self.assertRaises(KiCadError,msg=bad): parse(bad)
        self.assertEqual(plain('VPP{slash}MCLR'),'VPP/MCLR')
        self.assertEqual(plain('~{RESET} V_{CC} {brl}x{brr}'),'RESET VCC {x}')
        self.assertTrue(hidden(['property','Footprint','x',['effects',['font'],['hide','yes']]]))
        self.assertTrue(hidden(['pin_names',['offset','0'],'hide']))
        self.assertFalse(hidden(['property','Value','x',['hide','no']]))

    def test_fields_turn_with_their_symbol(self):
        # a field written at 90° on a symbol turned 90° reads horizontally; its justification turns too
        self.assertEqual(field_layout(90,{'left'},lambda vx,vy:(vy,-vx)),(0,{'right'}))
        self.assertEqual(field_layout(90,{'left'},lambda vx,vy:(vx,vy)),(90,{'left'}))
        self.assertEqual(field_layout(0,set(),lambda vx,vy:(vx,vy)),(0,set()))

    def test_schematic_is_drawn(self):
        scene,info,layers,view=build('sema.kicad_sch',SCH)
        self.assertEqual(info,{'kind':'schematic','title':'Deneme','symbols':1,'sheets':0})
        self.assertEqual(layers,{})
        self.assertTrue(QRectF(0,0,297,210).contains(view))
        self.assertTrue(view.contains(QRectF(49,49,12,12)))   # opens on the circuit, not on the whole page
        self.assertGreater(drawn_pixels(scene,view),200)

    def test_board_is_drawn_with_layers(self):
        scene,info,layers,view=build('kart.kicad_pcb',PCB)
        self.assertEqual(info,{'kind':'board','width':40.0,'height':30.0,'copper':2,'footprints':1,'pads':2,'tracks':2,'vias':1})
        self.assertEqual(set(layers),{'F.Cu','B.Cu','F.SilkS','F.Fab','Edge.Cuts',VIAS})
        self.assertTrue(all(not item.isVisible() for item in layers['F.Fab']))   # off until ticked, as in KiCad
        self.assertTrue(all(item.isVisible() for item in layers['F.SilkS']))
        # pad 1 sits at (-0.9, 0) of a footprint at (20, 20) turned 90°: (20, 20.9), 1.2 × 1 mm after turning
        pads=[item.sceneBoundingRect() for item in layers['F.Cu'] if abs(item.sceneBoundingRect().center().x()-20)<0.01
              and abs(item.sceneBoundingRect().center().y()-20.9)<0.01]
        self.assertEqual(len(pads),1)
        self.assertAlmostEqual(pads[0].width(),1.2,places=2); self.assertAlmostEqual(pads[0].height(),1.0,places=2)
        self.assertTrue(view.contains(QRectF(0,0,40,30)) and view.width()<40.5)   # the outline, with its line width
        self.assertGreater(drawn_pixels(scene,view),2000)

    def test_footprint_and_bad_files(self):
        scene,info,layers,view=build('sot.kicad_mod',MOD)
        self.assertEqual(info,{'kind':'footprint','name':'SOT-23','pads':3})
        self.assertIn('F.Cu',layers)
        self.assertFalse(view.isEmpty())
        for name,data in [('lib.kicad_sym',SYM),('kart.kicad_pcb',b'(kicad_pcb (footprint'),('x.kicad_sch','yok'.encode())]:
            with self.assertRaises(KiCadError,msg=name): build(name,data)

    def test_kicad_program_prefers_the_newest_version(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            for version in ('7.0','10.0'):
                (root/version/'bin').mkdir(parents=True); (root/version/'bin'/'pcbnew.exe').write_bytes(b'')
            (root/'9.0'/'bin').mkdir(parents=True)   # an older install without the program
            (root/'7.0'/'bin'/'eeschema.exe').write_bytes(b'')
            self.assertEqual(kicad_program('kicad_pcb',[root]),str(root/'10.0'/'bin'/'pcbnew.exe'))
            self.assertEqual(kicad_program('kicad_sch',[root]),str(root/'7.0'/'bin'/'eeschema.exe'))
            self.assertIsNone(kicad_program('kicad_pro',[root]))
            self.assertIsNone(kicad_program('kicad_mod',[root]))   # footprints have no program of their own
            self.assertIsNone(kicad_program('kicad_pcb',[root/'yok']))

    def test_sample_board_of_the_screenshots(self):
        from kicad_sample import sample_board   # also used by preview.py
        data=sample_board()
        inspect_file('kart.kicad_pcb',data)
        scene,info,layers,view=build('kart.kicad_pcb',data)
        self.assertEqual(info,{'kind':'board','width':60.0,'height':40.0,'copper':2,'footprints':12,'pads':28,'tracks':39,'vias':6})
        self.assertGreater(drawn_pixels(scene,view),10000)

    @unittest.skipUnless((DEMOS/'ecc83'/'ecc83-pp.kicad_pcb').exists(),'KiCad demos are not installed')
    def test_kicad_demo_projects_are_drawn(self):
        expected={'ecc83/ecc83-pp.kicad_sch':dict(symbols=17,sheets=0),
                  'ecc83/ecc83-pp.kicad_pcb':dict(footprints=15,pads=33,tracks=59,vias=0),
                  'pic_programmer/pic_programmer.kicad_pcb':dict(footprints=63,vias=6),
                  'pic_programmer/pic_programmer.kicad_sch':dict(sheets=1)}
        for rel,counts in expected.items():
            data=(DEMOS/rel).read_bytes()
            inspect_file(Path(rel).name,data)
            scene,info,layers,view=build(Path(rel).name,data)
            self.assertEqual({key:info[key] for key in counts},counts,rel)
            self.assertGreater(drawn_pixels(scene,view),1500,rel)


class KiCadViewerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        configure_app(cls.app)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.vault=Vault(Path(self.temp.name)/'test.wcal',PASSWORD,create=True)
        self.s=Service(self.vault)
        self.s.set_setting('attachment_open_warned','1')
        self.parent=QWidget()
        self.copy=Path(self.temp.name)/'kopya'
        # no plaintext copy in the real temp folder and no program is started
        patches=[patch.object(self.s,'open_copy',side_effect=lambda name,data:self.copy/name),
                 patch('syncwork.ui.subprocess.Popen'),patch('syncwork.ui.QDesktopServices.openUrl',return_value=True),
                 patch('syncwork.ui.kicad_program',side_effect=lambda ext:{'kicad_pcb':r'C:\KiCad\bin\pcbnew.exe','kicad_sch':r'C:\KiCad\bin\eeschema.exe','kicad_pro':r'C:\KiCad\bin\kicad.exe'}.get(ext))]
        self.open_copy,self.popen,self.open_url,self.program=[p.start() for p in patches]
        for p in patches: self.addCleanup(p.stop)

    def tearDown(self):
        from syncwork.ui import apply_language
        apply_language('tr')
        self.parent.deleteLater(); self.app.processEvents()
        self.vault.close(); self.temp.cleanup()

    def open(self,name,data,look):
        seen={}
        def run():
            dialog=self.app.activeModalWidget()
            try: look(dialog,seen)
            finally: dialog.reject()
        QTimer.singleShot(50,run)
        open_attachment(self.parent,self.s,{'name':name,'data':data,'kind':'Dosya'})
        return seen

    def press(self,dialog,text):
        next(b for b in dialog.findChildren(QPushButton) if b.text()==text).click()
        self.app.processEvents()

    def test_board_viewer_has_layers_and_opens_kicad(self):
        def look(dialog,seen):
            seen['name']=dialog.objectName()
            seen['info']=dialog.findChildren(QLabel)[0].text()
            boxes={b.text():b for b in dialog.findChildren(QCheckBox,'kicad_layer')}
            seen['boxes']=list(boxes)
            seen['fab']=boxes['F.Fab'].isChecked()
            scene=dialog.findChild(QGraphicsView,'kicad_view').scene()
            visible=lambda:sum(item.isVisible() for item in scene.items())
            before=visible(); boxes['F.SilkS'].setChecked(False); seen['hidden']=before-visible()
            boxes['F.Fab'].setChecked(True); seen['fab_shown']=visible()-(before-seen['hidden'])
            view=dialog.findChild(QGraphicsView,'kicad_view')
            scale=view.transform().m11(); self.press(dialog,'Yakınlaştır'); seen['zoomed']=view.transform().m11()>scale
            self.press(dialog,'Harici Programla Aç')
        seen=self.open('kart.kicad_pcb',PCB,look)
        self.assertEqual(seen['name'],'kicad_viewer')
        self.assertTrue(seen['info'].startswith('Baskı devre kartı • 40 × 30 mm • 2 bakır katman • 1 footprint • 2 iz • 1 via'),seen['info'])
        self.assertEqual(seen['boxes'],['F.Cu','B.Cu','Vialar','F.SilkS','F.Fab','Edge.Cuts'])
        self.assertFalse(seen['fab'])
        self.assertGreater(seen['hidden'],0); self.assertGreater(seen['fab_shown'],0)
        self.assertTrue(seen['zoomed'])
        self.popen.assert_called_once_with([r'C:\KiCad\bin\pcbnew.exe',str(self.copy/'kart.kicad_pcb')])
        self.open_url.assert_not_called()

    def test_schematic_and_footprint_viewers(self):
        def look(dialog,seen):
            seen['info']=dialog.findChildren(QLabel)[0].text()
            seen['boxes']=[b.text() for b in dialog.findChildren(QCheckBox,'kicad_layer')]
        seen=self.open('sema.kicad_sch',SCH,look)
        self.assertTrue(seen['info'].startswith('Deneme • Şema • 1 sembol'),seen['info'])
        self.assertEqual(seen['boxes'],[])
        seen=self.open('sot.kicad_mod',MOD,look)
        self.assertTrue(seen['info'].startswith('Footprint SOT-23 • 3 pad'),seen['info'])
        self.assertEqual(seen['boxes'],['F.Cu','F.SilkS'])

    def test_project_and_symbol_library_show_as_text(self):
        def look(dialog,seen):
            seen['text']=dialog.findChild(QPlainTextEdit,'text_view').toPlainText()
            self.press(dialog,'Harici Programla Aç')
        self.assertIn('"meta"',self.open('kart.kicad_pro',PRO,look)['text'])
        self.popen.assert_called_once_with([r'C:\KiCad\bin\kicad.exe',str(self.copy/'kart.kicad_pro')])
        self.assertIn('kicad_symbol_lib',self.open('lib.kicad_sym',SYM,look)['text'])
        self.open_url.assert_called_once()   # no KiCad program for symbol libraries: the Windows association is used

    def test_unreadable_file_offers_kicad(self):
        broken=b'(kicad_sch (version 1) (symbol'
        with patch('syncwork.ui.QMessageBox.question',return_value=QMessageBox.StandardButton.No) as ask:
            open_attachment(self.parent,self.s,{'name':'bozuk.kicad_sch','data':broken,'kind':'Dosya'})
        ask.assert_called_once(); self.popen.assert_not_called()
        with patch('syncwork.ui.QMessageBox.question',return_value=QMessageBox.StandardButton.Yes):
            open_attachment(self.parent,self.s,{'name':'bozuk.kicad_sch','data':broken,'kind':'Dosya'})
        self.popen.assert_called_once_with([r'C:\KiCad\bin\eeschema.exe',str(self.copy/'bozuk.kicad_sch')])

    def test_without_kicad_the_file_association_is_used(self):
        self.program.side_effect=lambda ext:None
        open_external(None,self.s,'kart.kicad_pcb',PCB)
        self.popen.assert_not_called(); self.open_url.assert_called_once()

    def test_english_viewer(self):
        from syncwork.ui import apply_language
        apply_language('en')
        turkish=re.compile('[çğıöşüÇĞİÖŞÜ]')
        def look(dialog,seen):
            seen['texts']=[w.text() for w in dialog.findChildren(QLabel)+dialog.findChildren(QCheckBox)+dialog.findChildren(QPushButton)]
        texts=self.open('kart.kicad_pcb',PCB,look)['texts']+self.open('sot.kicad_mod',MOD,look)['texts']
        self.assertIn('Vias',texts); self.assertIn('Open in External Program',texts)
        self.assertEqual([t for t in texts if turkish.search(t)],[])


if __name__=='__main__':
    unittest.main()
