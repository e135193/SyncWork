"""Render sample-only screenshots; never opens the user's real vault.

    python preview.py [output-dir] [--lang tr|en] [--width PIXELS]

The user manual images are produced with:
    python preview.py syncwork/manual/images/tr --lang tr --width 1000
    python preview.py syncwork/manual/images/en --lang en --width 1000
"""
import argparse
import json
import os
import tempfile
import time
from datetime import timedelta
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')

import sys
sys.path.insert(0,str(Path(__file__).resolve().parent/'tests'))   # step_sample, kicad_sample: a STEP model and a KiCad board for the screenshots
from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QApplication
from syncwork import __version__, updater
from syncwork.google_calendar import canonical
from syncwork.i18n import tr
from syncwork.storage import Vault
from syncwork.service import Service, now
from syncwork.ui import AttachmentPanel, CheckCombo, Login, MainWindow, apply_language, configure_app

SAMPLE={
    'tr':dict(project='Güç Kartı',project_desc='Elektronik kart tasarımı ve doğrulama',project2='Kontrol Ünitesi',project3='Test Düzeneği',
              person=('Ali Yılmaz','Mekanik Tasarım','Tasarım Mühendisi','ali@example.test'),person2=('Ayşe Demir','Satın Alma','Satın Alma Sorumlusu'),
              meeting='Tasarım değerlendirmesi',location='Toplantı odası',agenda='Konektör seçimi ve mekanik uyum',
              meeting_notes='Yeni kartta kilitli konektör kullanılacak.\nKonektör alternatifleri araştırılacak.',
              note='Konektör alternatiflerini araştır',resolution='BOM listesi tedarikçi teklifleriyle güncellendi.',task='Şema kontrolünü tamamla',task_desc='Konektör pin çıkışlarını veri sayfasıyla karşılaştır.',
              followup='Mekanik çizimi ilet',plan='Test planını hazırla',done='BOM listesini güncelle',search='konektör',
              files=[('yerlesim-taslagi.png','Güç kartı yerleşim taslağı'),('konektor-veri-sayfasi.pdf','Konektör veri sayfası (örnek)'),
                     ('teklif.docx','Örnek teklif'),('malzeme-listesi.xlsx',('Parça','Adet','Konektör')),('notlar.txt','Konektör seçimi: kilitli tip.')],
              step_task='Montaj braketi',step_file='montaj-braketi.step',user='Deniz Kaya',
              kicad_task='Güç kartı PCB tasarımı',kicad_file='guc-karti.kicad_pcb',board_title='GUC KARTI v1',
              meeting_file=('toplanti-tutanagi.pdf','Toplantı tutanağı (örnek)'),note_file=('konektor-secenekleri.pdf','Konektör seçenekleri karşılaştırması'),project_file=('gereksinimler.pdf','Gereksinimler (örnek)')),
    'en':dict(project='Power Board',project_desc='Electronic board design and verification',project2='Control Unit',project3='Test Rig',
              person=('Alex Morgan','Mechanical Design','Design Engineer','alex@example.test'),person2=('Sam Taylor','Purchasing','Purchasing Lead'),
              meeting='Design review',location='Meeting room',agenda='Connector choice and mechanical fit',
              meeting_notes='The new board will use a locking connector.\nResearch connector alternatives.',
              note='Research connector alternatives',resolution='BOM updated with the supplier quotes.',task='Finish schematic check',task_desc='Compare the connector pinout with the datasheet.',
              followup='Send mechanical drawing',plan='Prepare test plan',done='Update BOM',search='connector',
              files=[('layout-draft.png','Power board layout draft'),('connector-datasheet.pdf','Connector datasheet (sample)'),
                     ('quote.docx','Sample quote'),('bill-of-materials.xlsx',('Part','Qty','Connector')),('notes.txt','Connector choice: locking type.')],
              step_task='Mounting bracket',step_file='mounting-bracket.step',user='Jordan Lee',
              kicad_task='Power board PCB layout',kicad_file='power-board.kicad_pcb',board_title='POWER BOARD v1',
              meeting_file=('meeting-minutes.pdf','Meeting minutes (sample)'),note_file=('connector-options.pdf','Connector options comparison'),project_file=('requirements.pdf','Requirements (sample)')),
}


def make_file(name,content):
    from io import BytesIO
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QColor, QImage, QPainter, QPdfWriter
    if name.endswith('.png'):
        image=QImage(640,400,QImage.Format.Format_RGB32); image.fill(QColor('#cceee8'))
        painter=QPainter(image); painter.setPen(QColor('#005c54')); painter.drawRect(40,40,560,320); painter.drawText(80,200,content); painter.end()
        buffer=QBuffer(); buffer.open(QIODevice.OpenModeFlag.WriteOnly); image.save(buffer,'PNG')
        return bytes(buffer.data())
    if name.endswith('.pdf'):
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QFont
        buffer=QBuffer(); buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        writer=QPdfWriter(buffer); writer.setResolution(96)
        painter=QPainter(writer)
        painter.fillRect(QRect(0,0,794,90),QColor('#13253d'))
        painter.setPen(QColor('white')); painter.setFont(QFont('Segoe UI',20,QFont.Weight.Bold)); painter.drawText(QRect(48,0,700,90),Qt.AlignmentFlag.AlignVCenter,content)
        painter.setPen(QColor('#223247')); painter.setFont(QFont('Segoe UI',11))
        for row in range(6):
            top=150+row*42
            painter.fillRect(QRect(48,top,698,40),QColor('#edf2f7' if row==0 else ('#f8fafc' if row%2 else 'white')))
            for col,x in enumerate([60,250,450,620]):
                painter.drawText(x,top+26,['Pin','Signal','Voltage','Note'][col] if row==0 else f'{row}' if col==0 else ['','VCC','GND','CAN_H','CAN_L','SHIELD'][row] if col==1 else ['','12 V','0 V','2.5 V','2.5 V','—'][row] if col==2 else '')
        painter.setPen(QColor('#66768b')); painter.drawText(48,460,'Sample document generated by preview.py')
        painter.end()
        return bytes(buffer.data())
    if name.endswith('.docx'):   # the smallest Word document: one paragraph
        import zipfile
        from xml.sax.saxutils import escape
        out=BytesIO()
        with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as package:
            package.writestr('[Content_Types].xml','<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
            package.writestr('_rels/.rels','<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
            package.writestr('word/document.xml','<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>'+escape(content)+'</w:t></w:r></w:p></w:body></w:document>')
        return out.getvalue()
    if name.endswith('.xlsx'):
        from openpyxl import Workbook
        out=BytesIO(); book=Workbook(); book.active.append(list(content[:2])); book.active.append([content[2],4]); book.save(out)
        return out.getvalue()
    return content.encode('utf-8')


class Shots:
    def __init__(self,app,output,width):
        self.app,self.output,self.width=app,output,width
        self.count=0

    def save(self,widget,name,size=None,settle=0.0,overlay=None):
        """Capture `widget`; `overlay` is a popup window (e.g. an open dropdown) painted on top, at its pos() relative to `widget`."""
        if size:
            widget.resize(*size)
        deadline=time.monotonic()+settle
        for passes in range(1000):
            self.app.processEvents()   # deferred work (column widths, PDF pages) needs a few passes
            if passes>=5 and time.monotonic()>=deadline: break
            time.sleep(0.02)
        pixmap=widget.grab()
        if overlay is not None:
            painter=QPainter(pixmap)
            painter.drawPixmap(overlay.pos(),overlay.grab())
            painter.end()
        if self.width and pixmap.width()>self.width:
            pixmap=pixmap.scaledToWidth(self.width,Qt.TransformationMode.SmoothTransformation)
        pixmap.save(str(self.output/(name+'.png')))
        self.count+=1

    def modal(self,name,size,opener,then=None):
        """Open a modal dialog with `opener`, capture it, optionally run `then(dialog)`, close it."""
        def grab():
            dialog=self.app.activeModalWidget()
            self.save(dialog,name,size)
            if then: then(dialog)
            dialog.reject()
        QTimer.singleShot(300,grab)
        opener()


def main():
    parser=argparse.ArgumentParser(description='Render sample screenshots of SyncWork.')
    parser.add_argument('output',nargs='?',default='test-output')
    parser.add_argument('--lang',choices=['tr','en'],default='tr')
    parser.add_argument('--width',type=int,default=0,help='scale images down to this width')
    args=parser.parse_args()
    output=Path(args.output); output.mkdir(parents=True,exist_ok=True)
    app=QApplication([])
    configure_app(app)
    apply_language(args.lang)
    d=SAMPLE[args.lang]
    shots=Shots(app,output,args.width)
    with tempfile.TemporaryDirectory() as folder:
        vault=Vault(Path(folder)/'preview.wcal','Preview-only-123!',create=True)
        s=Service(vault)
        day=lambda offset:(now().date()+timedelta(days=offset)).isoformat()   # project dates around today
        project=s.save_project({'name':d['project'],'description':d['project_desc'],'start_date':day(-60),'end_date':day(120)},
                               attachments=[{'name':d['project_file'][0],'data':make_file(*d['project_file'])}])
        project2=s.save_project({'name':d['project2'],'start_date':day(-20)})
        s.set_user_person(s.save_person({'name':d['user']}))   # shown instead of Me on the user's own tasks
        s.save_project({'name':d['project3'],'start_date':day(-200),'end_date':day(-10)})
        name,company,role,email=d['person']
        person=s.save_person({'name':name,'company':company,'role':role,'email':email})
        s.save_person(dict(zip(['name','company','role'],d['person2'])))
        meeting=s.save_meeting({'title':d['meeting'],'project_ids':[project,project2],'meeting_date':now().date().isoformat(),'meeting_time':'14:00','location':d['location'],'agenda':d['agenda'],'meeting_notes':d['meeting_notes']},[person],
                               attachments=[{'name':d['meeting_file'][0],'data':make_file(*d['meeting_file'])}])
        note=s.save_note(d['note'],meeting=meeting,project_ids=[project,project2],
                         attachments=[{'name':d['note_file'][0],'data':make_file(*d['note_file']),'description':d['note_file'][1]}])
        s.convert_note(note,'Benim işim',due=(now()-timedelta(days=1)).isoformat(timespec='minutes'))
        at=lambda hour:now().replace(hour=hour,minute=0).isoformat(timespec='minutes')
        task=s.save_task({'title':d['task'],'project_id':project,'area':'Elektronik','status':'Devam ediyor','progress':60,'priority':'Yüksek','due_at':at(17),'planned_at':at(9),'description':d['task_desc']},
                         attachments=[{'name':file,'data':make_file(file,content),'description':content if isinstance(content,str) else ''} for file,content in d['files']])
        s.save_task({'title':d['followup'],'project_id':project2,'area':'Mekanik','kind':'Takip ettiğim iş','person_id':person,'due_at':at(17),'status':'Beklemede','followup_at':at(11)})
        s.save_task({'title':d['plan'],'project_id':project,'area':'Proje','due_at':(now()+timedelta(days=2)).date().isoformat()})
        s.save_task({'title':d['done'],'project_id':project,'area':'Üretim','status':'Tamamlandı','resolution':d['resolution']})
        synced=(now()-timedelta(minutes=3)).isoformat(timespec='minutes')
        with vault.transaction():   # calendar sync as it looks after a sync (sidebar and Settings); no Google connection is made
            for key,value in {'google_calendar':canonical(dict(account='user@example.com',calendar_id='primary',calendar_name=tr('İş takvimi'),credentials={})),
                              'google_sync_enabled':'1','google_sync_time':synced,
                              'google_sync_status':tr('Son eşitleme: {time} • Alınan: {received} • Gönderilen: {sent} • Çakışma: {conflicts}',time=synced,received=1,sent=2,conflicts=0)}.items():
                s.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',(key,value))
            sender=dict(client_id='00000000-0000-0000-0000-000000000000',tenant='organizations',refresh_token='preview',address='user@example.com',name=d['user'])
            for key,value in {'mail_account':json.dumps(sender),'mail_address':sender['address'],'mail_client_id':sender['client_id']}.items():   # e-mail as when connected; nothing is sent
                s.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',(key,value))
        updater.set_source(folder,tr(r'\\sunucu\paylaşım\SyncWork'))   # a sample update folder, not the default network drive
        window=MainWindow(s,notifications=False)
        window.show()
        for i,shot in enumerate(['01-overview','02-tasks','03-calendar','04-projects','05-meetings','06-people','07-settings']):
            if shot=='07-settings':   # the sidebar's update button, as when the update folder holds a newer version
                major,minor=__version__.split('.')[:2]
                window.updates.version=window.updates.remote=f'{major}.{int(minor)+1}.0'
                window.show_update()
            window.show_page(i)
            shots.save(window,shot)
        window.updates.version=''; window.show_update()
        window.show_page(1)
        def pdf_viewer(form):
            panel=form.findChild(AttachmentPanel); panel.select(1)
            def capture():
                viewer=app.activeModalWidget(); shots.save(viewer,'10-pdf-viewer',(1000,760),settle=1.5); viewer.accept()  # QtPdf renders asynchronously
            QTimer.singleShot(300,capture); panel.open_selected()
        shots.modal('09-task-attachments',(1180,760),lambda:window.edit_task(task),pdf_viewer)
        shots.modal('11-meeting',(1040,760),lambda:window.edit_meeting(meeting))
        def info_note():
            dialog=app.activeModalWidget(); dialog.resize(760,680)
            combo=dialog.findChild(CheckCombo,'note_projects'); combo.showPopup()
            popup=combo.view().window(); app.processEvents()
            popup.setGeometry(QRect(combo.mapTo(dialog,QPoint(0,combo.height())),QSize(combo.width(),popup.height())))   # offscreen popups have no real screen position
            shots.save(dialog,'13-info-note',overlay=popup)   # the open list shows the check boxes
            combo.hidePopup(); dialog.reject()
        QTimer.singleShot(300,info_note); window.edit_note(note)
        window.global_search.setText(d['search'])
        shots.modal('12-search',(1100,520),window.global_search_popup)
        from step_sample import l_bracket
        from syncwork import cad_views
        from syncwork.ui import open_attachment
        bracket=l_bracket(colors={'solid':(0.86,0.47,0.16),2:(0.62,0.64,0.66)})   # painted orange, the bottom face bare steel
        step=s.save_task({'title':d['step_task'],'project_id':project,'area':'Mekanik'},attachments=[{'name':d['step_file'],'data':bracket}])
        model=s.attachments(task=step)[0]
        s.save_cad_views(model['id'],cad_views.build_bundle(bracket))   # drawn here, not in a separate process
        def cad_viewer():
            viewer=app.activeModalWidget()
            if viewer is None or viewer.objectName()!='cad_viewer':
                QTimer.singleShot(100,cad_viewer); return
            shots.save(viewer,'14-step-views',(1100,720)); viewer.accept()
        QTimer.singleShot(300,cad_viewer); open_attachment(window,s,model)
        from kicad_sample import sample_board
        board=s.save_task({'title':d['kicad_task'],'project_id':project,'area':'Elektronik'},attachments=[{'name':d['kicad_file'],'data':sample_board(d['board_title'])}])
        def kicad_viewer():
            viewer=app.activeModalWidget()
            if viewer is None or viewer.objectName()!='kicad_viewer':
                QTimer.singleShot(100,kicad_viewer); return
            shots.save(viewer,'15-kicad-board',(1100,700)); viewer.accept()
        QTimer.singleShot(300,kicad_viewer); open_attachment(window,s,s.attachments(task=board)[0])
        s.save_task({'status':'Devam ediyor','priority':'Yüksek'},step); s.save_task({'status':'Tamamlandı'},board)   # so the log shows changes, not only additions
        shots.modal('16-change-log',(1200,640),window.show_change_log)   # every change above is in the log
        shots.modal('17-email',(900,760),lambda:window.mail('meetings',[meeting]))   # the compose window of the sample meeting
        window.timer.stop(); window.hide()
        login=Login(Path(folder)/'first-run.wcal'); login.show()
        shots.save(login,'08-login')
        login.hide()
        s.close_open_copies()
        vault.close()
    print(f'{shots.count} screenshots ({args.lang}) written to {output}')


if __name__=='__main__': main()
