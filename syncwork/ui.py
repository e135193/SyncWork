from __future__ import annotations

import math
import re
import subprocess
import threading
from datetime import datetime, timedelta
from pathlib import Path
from textwrap import fill

from PySide6.QtCore import (QBuffer, QByteArray, QCollator, QDate, QDateTime, QEvent, QIODevice, QItemSelectionModel, QLibraryInfo, QLocale, QPointF,
                            QRect, QRectF, Qt, QObject, QTimer, QSize, QTranslator, QUrl, Signal)
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QFontDatabase, QIcon, QImage, QImageReader, QKeySequence,
                           QPainter, QPainterPath, QPalette, QPen, QPixmap, QShortcut, QStandardItem, QStandardItemModel, QTextCharFormat, QTransform)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QTextBrowser, QApplication, QAbstractItemView, QCalendarWidget, QCheckBox, QComboBox,
    QDateEdit, QDateTimeEdit, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QFrame, QGraphicsPixmapItem, QGraphicsScene, QGraphicsView, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
    QAbstractButton, QAbstractSpinBox, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QMenu,
    QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter, QTabWidget, QTableView, QTableWidget, QToolButton,
    QTableWidgetItem, QTextEdit, QVBoxLayout, QWidget, QInputDialog,
)

from . import __version__, updater
from .attachments import (MAX_ATTACHMENT_BYTES, MAX_ATTACHMENT_MB, MAX_STAGED_BYTES, MissingAttachmentsError, decode_text, dialog_filter, renamed,
                          extension, safe_filename, svg_size, type_label, SVG_RENDER_SIDE)
from .cad_views import CAPTIONS as CAD_CAPTIONS, make_views, needs_drawing, outdated, read_bundle
from .i18n import LANGUAGES, language, save_language, set_language, tr
from .kicad_view import VIAS, build as kicad_build, kicad_program
from .service import (ATTACHMENT_NOTE_MAX, AREAS, KINDS, LOG_KIND_ORDER, LOG_TYPES, PRIORITIES, STATUSES, Service, clock, folded,
                      held_on, now, shown_date, stamp)
from .storage import Vault

MANUAL_DIR = Path(__file__).resolve().parent / 'manual'
LEGACY_PATH = Path(r'C:\Personal\Prog Codes\meeting\toplanti_notlari_app\toplanti_notlari_app_v5\toplanti_notlari_app\meetings.db')
PAGES = ['Genel Bakış','İşlerim','Takvim','Projeler','Toplantı Notları','Personel','Ayarlar']
STYLE = '''
QWidget { font-family: 'Segoe UI'; font-size: 13px; color: #223247; }
QMainWindow, QDialog { background: #f4f7fb; }
QLabel#heading { font-size: 29px; font-weight: 700; color: #13253d; }
QLabel#subheading { font-size: 18px; font-weight: 600; }
QLabel#muted { color: #66768b; }
QFrame#card { background: white; border: 1px solid #dce4ee; border-radius: 9px; }
QFrame#sidebar { background: #13253d; }
QLabel#brand { padding: 4px 0 16px 0; }
QPushButton { background: white; border: 1px solid #cdd9e5; padding: 9px 13px; border-radius: 6px; }
QPushButton:hover { background: #e7f5f3; border-color: #008d82; }
QPushButton:disabled { color: #9aa7b5; background: #edf1f5; }
QPushButton#primary { background: #008b80; color: white; border: none; font-weight: 600; }
QPushButton#nav { text-align: left; padding: 13px 15px; background: transparent; color: #dce7f4; border: none; font-size: 15px; }
QPushButton#nav:checked { background: #008b80; color: white; }
QPushButton#nav:hover { background: #234059; }
QPushButton#update_button { background: #e0802a; color: white; border: none; border-radius: 6px; padding: 6px 12px; font-weight: 600; }
QPushButton#update_button:hover { background: #c96d1c; }
QFrame#sync_status { border-top: 1px solid #234059; }
QFrame#sync_status:hover { background: #234059; }
QLabel#sync_title { color: #dce7f4; font-weight: 600; }
QLabel#sync_detail { color: #9fb2c8; font-size: 12px; }
QProgressBar#sync_bar { background: #234059; border: none; }
QProgressBar#sync_bar::chunk { background: #2bc0b1; }
QLineEdit, QComboBox, QDateEdit, QDateTimeEdit, QTextEdit { background: white; border: 1px solid #cdd9e5; border-radius: 5px; padding: 7px; selection-background-color: #008b80; }
QLineEdit:disabled, QComboBox:disabled, QDateEdit:disabled, QDateTimeEdit:disabled, QTextEdit:disabled { background: #edf1f5; color: #8a97a6; }
QTableWidget, QListWidget { background: white; border: 1px solid #dce4ee; border-radius: 6px; gridline-color: #edf1f5; alternate-background-color: #f8fafc; }
QHeaderView::section { background: #edf2f7; padding: 10px; border: none; font-weight: 600; }
QTableWidget::item { padding: 5px; }
QTableWidget::item:selected, QListWidget::item:selected { background: #d4eeeb; color: #123d3b; }
QTabWidget::pane { border: 1px solid #dce4ee; background: white; }
QTabBar::tab { padding: 12px 18px; background: #e9eff5; }
QTabBar::tab:selected { background: white; color: #008b80; }
QCalendarWidget QToolButton { color: #223247; padding: 8px; }
QCalendarWidget QWidget#qt_calendar_navigationbar { background: #e4eeef; }
QLabel#alert { background: #ffeded; color: #b22835; padding: 12px; border-radius: 6px; }
'''


def label(text, name=None):
    item = QLabel(text)
    if name:
        item.setObjectName(name)
    item.setWordWrap(True)
    return item


def button(text, callback, primary=False):
    item = QPushButton(text)
    item.setAutoDefault(primary)   # Enter in a dialog presses only its primary button, never e.g. Clear or Open Externally
    if primary:
        item.setObjectName('primary')
    item.clicked.connect(lambda checked=False: callback())
    return item


def shortcut(parent,keys,callback):
    action=QShortcut(QKeySequence(keys),parent)
    action.setContext(Qt.ShortcutContext.WindowShortcut)
    action.activated.connect(callback)
    return action


def combo(items, selected=None):
    item=QComboBox()
    for text, value in items:
        item.addItem(text,value)
    idx=item.findData(selected)
    if idx>=0:
        item.setCurrentIndex(idx)
    return item


def scoped(scope):
    """The `Service.tasks()` arguments for a `MainWindow.task_scope()` combo's choice."""
    return dict(mine=scope.currentData()=='mine',others=scope.currentData()=='others')


def choice(values, selected=None):
    """Combo of stored (Turkish) values; the visible text follows the interface language."""
    return combo([(tr(v),v) for v in values],selected)


def textedit(value='',height=100):
    item=QTextEdit()
    item.setAcceptRichText(False)
    item.setPlainText(value or '')
    item.setMinimumHeight(height)
    return item


SORT_ROLE=Qt.ItemDataRole.UserRole+1
LAST_ROLE=Qt.ItemDataRole.UserRole+2   # True on rows that stay at the bottom whatever the sort (fill_table's `last`)
DATE_TEXT=re.compile(r'^(\d{2})\.(\d{2})\.(\d{4})(?: (\d{2}):(\d{2}))?$')
DEFAULT_MEETING_LOCATION='Brensan Toplantı Odası'   # filled in for new meetings; a place name, so not translated
TABLE_SORT={}   # header labels -> (column, order); MainWindow clears it, pages restore it after every rebuild
_COLLATORS={}
_RANKS={}


class Cell(str):
    """Table text with an explicit sort key, e.g. Cell('1,2 MB', 1258291)."""

    def __new__(cls,text,key):
        value=super().__new__(cls,text)
        value.key=key
        return value


def collator():
    """Locale-aware, case-insensitive text order with numbers compared by value (BRC-2 < BRC-10)."""
    name=QLocale().name()
    if name not in _COLLATORS:
        item=QCollator(QLocale()); item.setNumericMode(True); item.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        _COLLATORS[name]=item
    return _COLLATORS[name]


def sort_key(value,text):
    """(0, key) for a value, (1, None) for an empty cell so blanks go last. A None key means: compare the text."""
    if hasattr(value,'key'): return (0,value.key)
    if value is None or text in ('','—'): return (1,None)
    if isinstance(value,(int,float)) and not isinstance(value,bool): return (0,value)
    match=DATE_TEXT.match(text)
    if match: return (0,f'{match[3]}-{match[2]}-{match[1]} {match[4] or "00"}:{match[5] or "00"}')
    if language() not in _RANKS:
        # workflow order, so the first click puts the most urgent statuses and priorities on top
        _RANKS[language()]={tr(t):rank for t,rank in [('Gecikti',0),('Yapılacak',1),('Devam ediyor',2),('Beklemede',3),('Tamamlandı',4),('Yüksek',0),('Normal',1),('Düşük',2)]}
    rank=_RANKS[language()].get(text)
    return (0,rank) if rank is not None else (0,None)


class SortItem(QTableWidgetItem):
    def __lt__(self,other):
        low,other_low=bool(self.data(LAST_ROLE)),bool(other.data(LAST_ROLE))
        if low!=other_low:   # bottom rows stay last in both directions; Qt reverses __lt__ for a descending sort
            grid=self.tableWidget()
            descending=grid is not None and grid.horizontalHeader().sortIndicatorOrder()==Qt.SortOrder.DescendingOrder
            return low if descending else other_low
        a=self.data(SORT_ROLE) or (0,None); b=other.data(SORT_ROLE) or (0,None)
        if a[0]!=b[0]:
            return a[0]<b[0]
        if a[1] is not None and b[1] is not None and type(a[1]) is type(b[1]) and a[1]!=b[1]:
            return a[1]<b[1]
        return collator().compare(self.text(),other.text())<0


class ContentTable(QTableWidget):
    def __init__(self,columns):
        super().__init__(0,columns)
        self._fitting=False
        self._manual_widths={}
        self._natural=[]
        self.sort_id=None
        self.rows=[]   # what fill_table() last showed, in its original order
        self.last=set()   # idents fill_table() keeps at the bottom
        self.bold=set()   # idents fill_table() writes in bold
        # widths are spread over the visible width once layout settles (scroll bars change the viewport)
        self._stretch_timer=QTimer(self); self._stretch_timer.setSingleShot(True); self._stretch_timer.setInterval(0)
        self._stretch_timer.timeout.connect(self.stretch_columns)
        header=self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setMinimumSectionSize(60)
        header.setResizeContentsPrecision(-1)
        header.setToolTip(tr('Sıralamak için başlığa tıklayın: artan, azalan, varsayılan. Genişlik için sütun kenarını sürükleyin; otomatik sığdırmak için çift tıklayın. Tüm sütunlar için sağ tıklayın.'))
        header.sectionResized.connect(self._resized)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._menu)
        # no sort until the user clicks a header, so each page keeps its own default order
        header.setSortIndicator(-1,Qt.SortOrder.AscendingOrder)
        header.setSortIndicatorClearable(True)
        self.setSortingEnabled(True)
        header.sortIndicatorChanged.connect(self._sorted)
        self.setWordWrap(True)
        self.setTextElideMode(Qt.TextElideMode.ElideNone)

    def keyPressEvent(self,event):
        rows=selected_rows(self)
        if event.matches(QKeySequence.StandardKey.Copy) and len(rows)>1:
            # several rows: one line each, cells separated by tabs, ready to paste into Excel (one row: Qt copies the cell)
            cell=lambda row,column:' / '.join((self.item(row,column).text() if self.item(row,column) else '').splitlines())
            columns=[c for c in range(self.columnCount()) if not self.isColumnHidden(c)]
            QApplication.clipboard().setText('\n'.join('\t'.join(cell(row,c) for c in columns) for row in rows))
            event.accept(); return
        super().keyPressEvent(event)

    def remember_sort(self,sort_id):
        """Share the chosen sort with every later table that has the same columns (pages are rebuilt on refresh)."""
        self.sort_id=sort_id
        if sort_id in TABLE_SORT:
            self.horizontalHeader().setSortIndicator(*TABLE_SORT[sort_id])

    def _sorted(self,column,order):
        if self.sort_id is None:
            return
        if column>=0:
            TABLE_SORT[self.sort_id]=(column,order)
            return
        TABLE_SORT.pop(self.sort_id,None)
        # sorting cleared: rebuild the page so the rows return to its default order
        window=self.window()
        if hasattr(window,'show_page') and window.isAncestorOf(self):
            QTimer.singleShot(0,lambda:window.show_page(window.page_index))
        else:   # a table in a dialog: refill it in the original order
            QTimer.singleShot(0,self,lambda:fill_table(self,self.rows,self.last,self.bold))

    def _resized(self,column,old,new):
        if not self._fitting:
            self._manual_widths[column]=new
            self.resizeRowsToContents()
            self._stretch_timer.start()

    def viewportEvent(self,event):
        if event.type()==QEvent.Type.Resize:
            self._stretch_timer.start()
        return super().viewportEvent(event)

    def stretch_columns(self):
        """Fill the visible width: columns get their content width (or the width the user dragged) and the
        free columns share what is left in proportion to their content. Wider than the view scrolls."""
        if len(self._natural)!=self.columnCount():
            return
        widths=[self._manual_widths.get(c,w) for c,w in enumerate(self._natural)]
        free=[c for c in range(len(widths)) if c not in self._manual_widths] or [len(widths)-1]
        available=self.viewport().width()
        extra=available-sum(widths)
        if extra>0:
            share=sum(widths[c] for c in free) or 1
            for c in free:
                widths[c]+=extra*widths[c]//share
            widths[free[-1]]+=available-sum(widths)
        changed=[c for c,w in enumerate(widths) if self.columnWidth(c)!=w]
        if not changed:
            return
        self._fitting=True
        try:
            for c in changed:
                self.setColumnWidth(c,widths[c])
            self.resizeRowsToContents()
        finally:
            self._fitting=False

    def _menu(self,point):
        menu=QMenu(self)
        action=menu.addAction(tr('Tüm sütunları içeriğe göre sığdır'))
        reset=menu.addAction(tr('Varsayılan sıraya dön'))
        reset.setEnabled(self.horizontalHeader().sortIndicatorSection()>=0)
        chosen=menu.exec(self.horizontalHeader().mapToGlobal(point))
        if chosen==action:
            self._manual_widths.clear()
            self.fit_contents()
        elif chosen==reset:
            self.horizontalHeader().setSortIndicator(-1,Qt.SortOrder.AscendingOrder)

    def fit_contents(self):
        self._fitting=True
        try:
            self.resizeColumnsToContents()
            self._natural=[max(80,min(600,self.columnWidth(column)+16)) for column in range(self.columnCount())]
            for column,width in enumerate(self._natural):
                self.setColumnWidth(column,self._manual_widths.get(column,width))
            self.resizeRowsToContents()
        finally:
            self._fitting=False
        self.stretch_columns()
        self._stretch_timer.start()


def table(headers):
    item=ContentTable(len(headers))
    item.setHorizontalHeaderLabels(headers)
    item.remember_sort(tuple(headers))
    item.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    item.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    item.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)   # Ctrl+click adds or removes a row, Shift+click a range
    item.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    item.setAlternatingRowColors(True)
    item.verticalHeader().hide()
    item.verticalHeader().setDefaultSectionSize(42)
    item.verticalHeader().setMinimumSectionSize(42)
    return item


def fill_table(widget, rows, last=(), bold=()):
    """Show `rows` [(ident, values)]; rows whose ident is in `last` go to the bottom and stay there when sorted,
    rows whose ident is in `bold` are written in bold."""
    last,bold=set(last),set(bold)
    rows=[r for r in rows if r[0] not in last]+[r for r in rows if r[0] in last]
    sorting=widget.isSortingEnabled()
    widget.setSortingEnabled(False)   # otherwise rows move while they are being filled
    if isinstance(widget,ContentTable): widget.rows,widget.last,widget.bold=list(rows),last,bold
    widget.setRowCount(len(rows))
    for row,(ident,values) in enumerate(rows):
        for col,value in enumerate(values):
            item=SortItem(str(value if value is not None else ''))
            item.setData(Qt.ItemDataRole.UserRole,ident)
            item.setData(SORT_ROLE,sort_key(value,item.text()))
            if ident in last: item.setData(LAST_ROLE,True)
            if ident in bold:
                font=item.font(); font.setBold(True); item.setFont(font)
            item.setToolTip(item.text())
            if item.text()==tr('Gecikti'):
                item.setForeground(QColor('#c12d3e'))
            if item.text()==tr('Tamamlandı'):
                item.setForeground(QColor('#008b80'))
            widget.setItem(row,col,item)
    widget.setSortingEnabled(sorting)  # re-applies the chosen sort, if any
    widget.fit_contents()


def mark_bold(widget, bold):
    """Write the rows whose ident is in `bold` in bold and the others normally, keeping the rows, selection and sort."""
    bold=set(bold); changed=False
    if isinstance(widget,ContentTable): widget.bold=bold
    for row in range(widget.rowCount()):
        for col in range(widget.columnCount()):
            item=widget.item(row,col)
            if item is not None and item.font().bold()!=(item.data(Qt.ItemDataRole.UserRole) in bold):
                font=item.font(); font.setBold(not font.bold()); item.setFont(font); changed=True
    if changed: widget.fit_contents()


def selected_rows(widget):
    """The selected rows, top to bottom as shown."""
    return sorted({index.row() for index in widget.selectionModel().selectedIndexes()})


def selected(widget):
    """The ident of the row clicked last; when Ctrl+click has just unselected it, the first selected row."""
    rows=selected_rows(widget)
    row=widget.currentRow() if widget.currentRow() in rows else (rows[0] if rows else -1)
    if row<0 or widget.item(row,0) is None:
        return None
    return widget.item(row,0).data(Qt.ItemDataRole.UserRole)


def selected_all(widget):
    """The idents of every selected row (Ctrl or Shift + click), top to bottom, each once."""
    return list(dict.fromkeys(widget.item(row,0).data(Qt.ItemDataRole.UserRole) for row in selected_rows(widget) if widget.item(row,0) is not None))


def pick_row(widget,row,alone=False):
    """Before a right-click menu: a row outside the selection (or any row, `alone`) becomes the only selected one; on a
    selected row the whole selection stays, so the menu acts on all of it."""
    rows=QItemSelectionModel.SelectionFlag.Rows
    if alone or row not in selected_rows(widget):
        widget.setCurrentCell(row,0,QItemSelectionModel.SelectionFlag.ClearAndSelect|rows)
    else:
        widget.setCurrentCell(row,0,QItemSelectionModel.SelectionFlag.NoUpdate)


def first_line(text):
    """A task title made from a note: its first non-empty line, at most 150 characters."""
    return next((line.strip() for line in str(text or '').splitlines() if line.strip()),'')[:150]


def date_text(value):
    if not value:
        return '—'
    try:
        return datetime.fromisoformat(value).strftime('%d.%m.%Y %H:%M')
    except ValueError:
        return value


class CheckCombo(QComboBox):
    """Dropdown with a check box per item, so several can be selected. Clicking an item ticks it and keeps
    the list open; the field shows the ticked names (or `placeholder`). value() returns the ticked data."""

    def __init__(self,items,selected=(),placeholder='',parent=None):
        super().__init__(parent)
        self.placeholder=placeholder
        self.setModel(QStandardItemModel(self))
        for text,data in items:
            item=QStandardItem(text)
            item.setData(data,Qt.ItemDataRole.UserRole)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled|Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if data in selected else Qt.CheckState.Unchecked)
            self.model().appendRow(item)
        self.setEditable(True)   # only to show the joined names; typing is not allowed
        self.lineEdit().setReadOnly(True)
        self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.lineEdit().installEventFilter(self)
        self.view().viewport().installEventFilter(self)
        self.view().installEventFilter(self)   # installed last, so it sees keys before the popup closes on Enter
        self.model().itemChanged.connect(lambda *_:self.update_text())
        # an editable combo writes the current item's name into the field; show the ticked names again
        self.currentIndexChanged.connect(lambda *_:QTimer.singleShot(0,self,self.update_text))
        self.update_text()

    def eventFilter(self,watched,event):
        if watched is self.lineEdit() and event.type()==QEvent.Type.MouseButtonRelease:
            self.showPopup()
            return True
        if watched is self.view().viewport() and event.type()==QEvent.Type.MouseButtonRelease:
            item=self.model().itemFromIndex(self.view().indexAt(event.position().toPoint()))
            if item is not None:
                self.toggle(item)
            return True   # keep the list open for more ticks
        if watched is self.view() and event.type() in (QEvent.Type.ShortcutOverride,QEvent.Type.KeyPress) and event.key() in (Qt.Key.Key_Space,Qt.Key.Key_Return,Qt.Key.Key_Enter):
            # Enter ticks the item instead of choosing it and closing the list (Qt closes it on ShortcutOverride)
            if event.type()==QEvent.Type.KeyPress:
                item=self.model().itemFromIndex(self.view().currentIndex())
                if item is not None: self.toggle(item)
            else:
                event.accept()
            return True
        return super().eventFilter(watched,event)

    def toggle(self,item):
        item.setCheckState(Qt.CheckState.Unchecked if item.checkState()==Qt.CheckState.Checked else Qt.CheckState.Checked)

    def keyPressEvent(self,event):
        if self.view().isVisible() and event.key() in (Qt.Key.Key_Space,Qt.Key.Key_Return,Qt.Key.Key_Enter):
            item=self.model().itemFromIndex(self.view().currentIndex())
            if item is not None: self.toggle(item)
            return
        if event.key() in (Qt.Key.Key_Up,Qt.Key.Key_Down,Qt.Key.Key_PageUp,Qt.Key.Key_PageDown,Qt.Key.Key_Home,Qt.Key.Key_End,Qt.Key.Key_Space):
            self.showPopup()   # the arrow keys would otherwise pick a single item
            return
        super().keyPressEvent(event)

    def wheelEvent(self,event):
        event.ignore()   # scrolling over the closed box must not change anything; the page scrolls instead

    def hidePopup(self):
        super().hidePopup()
        self.update_text()   # an editable combo would otherwise show the last highlighted item

    def checked_items(self):
        return [self.model().item(row) for row in range(self.model().rowCount()) if self.model().item(row).checkState()==Qt.CheckState.Checked]

    def value(self):
        return [item.data(Qt.ItemDataRole.UserRole) for item in self.checked_items()]

    def set_value(self,values):
        for row in range(self.model().rowCount()):
            item=self.model().item(row)
            item.setCheckState(Qt.CheckState.Checked if item.data(Qt.ItemDataRole.UserRole) in values else Qt.CheckState.Unchecked)

    def update_text(self):
        names=[item.text() for item in self.checked_items()]
        self.lineEdit().setText(', '.join(names) or self.placeholder)
        self.lineEdit().setCursorPosition(0)
        self.setToolTip('\n'.join(names))


class ProjectPicker(QWidget):
    def __init__(self,service,project_ids=(),parent=None):
        super().__init__(parent)
        self.service=service
        self.selected_ids=set(project_ids)
        layout=QVBoxLayout(self)
        layout.setContentsMargins(0,0,0,0)
        self.summary=QTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setMinimumHeight(48)
        self.summary.setMaximumHeight(72)
        self.summary.setObjectName('selected_projects')
        layout.addWidget(self.summary)
        layout.addWidget(button(tr('Projeleri Seç'),self.choose))
        self.update_summary()

    def value(self):
        return sorted(self.selected_ids)

    def update_summary(self):
        names=[p['name'] for p in self.service.rows('SELECT id,name FROM projects ORDER BY name') if p['id'] in self.selected_ids]
        self.summary.setPlainText('\n'.join(names) if names else tr('Genel / Projesiz'))

    def choose(self):
        picker=QDialog(self)
        picker.setWindowTitle(tr('Projeleri Seç'))
        picker.resize(540,480)
        layout=QVBoxLayout(picker)
        layout.addWidget(label(tr('İşin ilgili olduğu projeleri işaretleyin. Seçim yapmazsanız iş projesiz kaydedilir.'),'muted'))
        search=QLineEdit(); search.setPlaceholderText(tr('Proje ara')); layout.addWidget(search)
        choices=QListWidget(); choices.setObjectName('project_choices')
        for project in self.service.rows('SELECT * FROM projects ORDER BY name'):
            item=QListWidgetItem(project['name']+(' ('+tr('Pasif')+')' if not project['active'] else ''))
            item.setData(Qt.ItemDataRole.UserRole,project['id'])
            item.setFlags(item.flags()|Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if project['id'] in self.selected_ids else Qt.CheckState.Unchecked)
            choices.addItem(item)
        layout.addWidget(choices,1)
        search.textChanged.connect(lambda text:[choices.item(i).setHidden(folded(text) not in folded(choices.item(i).text())) for i in range(choices.count())])
        actions=QHBoxLayout()
        actions.addWidget(button(tr('Seçimleri Temizle'),lambda:[choices.item(i).setCheckState(Qt.CheckState.Unchecked) for i in range(choices.count())]))
        actions.addStretch()
        actions.addWidget(button(tr('Vazgeç'),picker.reject))
        actions.addWidget(button(tr('Seçimi Uygula'),picker.accept,True))
        layout.addLayout(actions)
        if picker.exec():
            self.selected_ids={choices.item(i).data(Qt.ItemDataRole.UserRole) for i in range(choices.count()) if choices.item(i).checkState()==Qt.CheckState.Checked}
            self.update_summary()


def format_size(size):
    return QLocale().formattedDataSize(int(size or 0),1,QLocale.DataSizeFormat.DataSizeTraditionalFormat)


def busy(action):
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        return action()
    finally:
        QApplication.restoreOverrideCursor()


TYPE_COLORS={'PDF':'#c62828','Word':'#1e5bb8','Excel':'#1d7a45','PowerPoint':'#d24726','Metin':'#5b6b7f','Resim':'#008b80','CAD':'#6a4c9c','KiCad':'#314cb6','Arşiv':'#8a5a2b'}


def file_icon(name,missing=False,small=False):
    """A coloured badge with the file's extension. `small` is drawn for the attachment list's 48×36 icons, at twice that
    size so it stays sharp on high-DPI screens, with larger letters than a scaled-down large badge would have."""
    ext=extension(name); ext=ext[6:] if ext.startswith('kicad_') else ext   # KiCad files read SCH, PCB, MOD, PRO, SYM
    text='YOK' if missing else (ext.upper()[:4] or '?')
    size,box,radius=((96,72),QRect(22,2,52,68),8) if small else ((120,85),QRect(30,4,60,77),6)
    pixmap=QPixmap(*size); pixmap.fill(Qt.GlobalColor.transparent)
    painter=QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor('#9aa7b5' if missing else TYPE_COLORS.get(type_label(name),'#5b6b7f')))
    painter.drawRoundedRect(box,radius,radius)
    painter.setPen(QColor('white'))
    if small: font=QFont('Segoe UI'); font.setPixelSize(20 if len(text)<=3 else 16)
    else: font=QFont('Segoe UI',11)
    font.setBold(True); painter.setFont(font)
    painter.drawText(box,Qt.AlignmentFlag.AlignCenter,text)
    painter.end()
    return QIcon(pixmap)


def load_pixmap(data):
    buffer=QBuffer(); buffer.setData(QByteArray(data)); buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader=QImageReader(buffer); reader.setAutoTransform(True)
    if bytes(reader.format()).lower()==b'svg':
        reader.setScaledSize(svg_size(reader.size(),SVG_RENDER_SIDE))   # drawn large, so fitting the window stays sharp
    image=reader.read()
    if image.isNull():
        raise ValueError(tr('Resim görüntülenemedi; dosya bozuk olabilir.'))
    return QPixmap.fromImage(image)


LOG_LABELS = {   # change log fields as shown (translated when shown); a (record type, field) key wins over the field
    'title': 'Başlık', 'status': 'Durum', 'progress': '% İlerleme', 'priority': 'Öncelik', 'kind': 'İş türü', 'area': 'Disiplin', 'person_id': 'Sorumlu personel',
    'due_at': 'Son tamamlanma', 'planned_at': 'Çalışma planı', 'followup_at': 'Takip zamanı', 'pinned': 'Sabitlendi',
    'meeting_id': 'Kaynak toplantı', 'project_ids': 'Projeler', 'description': 'Açıklama', 'resolution': 'Çözüm', 'attachments': 'Ekler',
    'meeting_date': 'Tarih', 'meeting_time': 'Saat', 'end_at': 'Bitiş', 'all_day': 'Tüm gün', 'location': 'Konum',
    'calendar_cancelled': 'Google Takvim’de iptal edildi', 'participants': 'Katılımcılar', 'agenda': 'Gündem',
    'meeting_notes': 'Toplantı notları', 'todos': 'Yapılacaklar', 'body': 'Not', 'name': 'Ad Soyad', ('Proje', 'name'): 'Proje adı',
    'active': 'Aktif', 'folder': 'Proje klasörü', 'start_date': 'Başlangıç tarihi', 'end_date': 'Bitiş tarihi', 'email': 'E-posta', 'company': 'Firma / Bölüm', 'role': 'Görev',
    'startup_alert': 'Açılışta geciken işleri göster', 'deadline_alert': 'Uygulama açıkken son tarih ve takip uyarıları',
    'user_person': 'Adı Soyadı', 'google_sync_enabled': 'Takvim eşitlemesi', 'google_calendar': 'Bağlı takvim', 'password': 'Parola',
    'program_version': 'Sürüm', 'mail_address': 'Bağlı hesap',
}


def percent(value):
    """A percentage as written in the interface language: %40 in Turkish, 40% in English."""
    return ('%{}' if language()=='tr' else '{}%').format(int(value or 0))


def log_value(value,kind):
    """One value of a change log entry as shown."""
    if kind=='flag': return tr('Evet') if int(value or 0) else tr('Hayır')
    if kind=='percent': return percent(value)
    if value in ('',None): return '—'
    if kind=='choice': return tr(str(value))
    if kind=='date': return shown_date(value)
    return str(value)


def change_lines(kind,changes):
    """The lines of a change log entry's `changes` (Service._changes), in the interface language."""
    lines=[]
    for change in changes:
        field=change.get('f','')
        name=tr(LOG_LABELS.get((kind,field)) or LOG_LABELS.get(field) or field)
        type_=LOG_TYPES.get(field,'text')
        if any(key in change for key in ('add','del','chg')):
            parts=['+ '+str(x) for x in change.get('add',[])]+['− '+str(x) for x in change.get('del',[])]+[f'{o} → {n}' for o,n in change.get('chg',[])]
            lines.append(name+': '+', '.join(parts))
        elif 'o' in change:
            lines.append(f"{name}: {log_value(change['o'],type_)} → {log_value(change.get('n'),type_)}")
        else:
            lines.append(f"{name}: {log_value(change.get('n'),type_)}")
    return lines


def log_time(value):
    """When a change log entry was written: dd.mm.yyyy HH:MM[:SS]."""
    value=str(value or '')
    return shown_date(value[:16])+value[16:19]


def allow_maximize(dialog):
    """Give a dialog the maximize button of normal windows (double-clicking the title bar maximizes too)."""
    dialog.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint,True)
    return dialog


def viewer_dialog(parent,title):
    dialog=allow_maximize(QDialog(parent)); dialog.setWindowTitle(title)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)   # exec() then frees it: the decrypted picture or PDF does not stay in memory
    available=parent.screen().availableGeometry()
    dialog.resize(min(1000,available.width()-60),min(780,available.height()-80))
    return dialog,QVBoxLayout(dialog)


def viewer_buttons(layout,dialog,actions,status=None):
    """The viewer's buttons, `(text, callback)` or `(text, callback, tooltip)` each, then `status` (e.g. the zoom
    level) and Close at the far end."""
    row=QHBoxLayout()
    for text,callback,*tip in actions:
        item=button(text,callback)
        if tip: item.setToolTip(tip[0])
        row.addWidget(item)
    row.addStretch()
    if status is not None: row.addWidget(status)
    row.addWidget(button(tr('Kapat'),dialog.accept))
    layout.addLayout(row)


def zoom_level():
    """The label that shows a viewer's zoom level next to Close."""
    level=label('','muted'); level.setObjectName('zoom_level')
    return level


def zoom_keys(dialog,zoom_in,zoom_out,fit,actual=None,width=None):
    """The zoom keys of Windows viewers, for the whole viewer window: Ctrl++ (also Ctrl+= and the keypad's +) and
    Ctrl+- zoom, Ctrl+0 fits, and where the viewer has them Ctrl+1 shows the actual size and Ctrl+2 fits the width."""
    for keys,action in [('Ctrl++',zoom_in),('Ctrl+=',zoom_in),('Ctrl+-',zoom_out),('Ctrl+0',fit),('Ctrl+1',actual),('Ctrl+2',width)]:
        if action: shortcut(dialog,keys,action)


class PanZoom(QObject):
    """The usual Windows mouse controls for what a scroll area shows. Ctrl+wheel zooms around the mouse (so does a
    touchpad's pinch, which Windows sends as Ctrl+wheel), and so does the wheel alone when `wheel_zooms`, as in
    picture and drawing viewers; otherwise the wheel scrolls. Shift+wheel and a touchpad's sideways swipe scroll
    sideways. Dragging with the middle button, or also the left one when `hand`, moves the content, and a left double
    click runs `double(position)`. `zoom(steps, position)` gets wheel notches (fractions from touchpads and fine
    wheels); `moved()` is told whenever the user moves the content. `line()` gives the pixels of one step of the
    vertical scroll bar where that is not a pixel (a QPlainTextEdit scrolls by lines)."""
    def __init__(self,area,zoom,wheel_zooms=False,hand=True,double=None,moved=None,line=None):
        super().__init__(area)
        self.area,self.zoom,self.wheel_zooms,self.hand,self.double,self.moved,self.line=area,zoom,wheel_zooms,hand,double,moved,line
        self.start=None; self.button=None; self.cursor=None
        self.rest=[0.0,0.0]   # parts of a scroll step not made yet, so slow drags still add up
        area.viewport().installEventFilter(self)
        if hand: area.viewport().setCursor(Qt.CursorShape.OpenHandCursor)

    def scroll(self,dx,dy):
        """Move the content by pixels."""
        dy/=self.line() if self.line else 1
        for axis,(bar,delta) in enumerate(((self.area.horizontalScrollBar(),dx),(self.area.verticalScrollBar(),dy))):
            self.rest[axis]+=delta; whole=int(self.rest[axis]); self.rest[axis]-=whole
            if whole: bar.setValue(bar.value()+whole)
        if self.moved: self.moved()

    def eventFilter(self,watched,event):
        kind=event.type()
        if kind==QEvent.Type.Wheel:
            delta=event.angleDelta(); keys=event.modifiers()
            shift=bool(keys&Qt.KeyboardModifier.ShiftModifier)
            if keys&Qt.KeyboardModifier.ControlModifier or (self.wheel_zooms and delta.y() and not shift):
                if delta.y(): self.zoom(delta.y()/120,event.position())
                return True
            sideways=(delta.y() or delta.x()) if shift else delta.x()
            if sideways:   # as many pixels per notch as Windows scrolls lines
                self.scroll(-sideways/120*QApplication.wheelScrollLines()*20,0)
                return True
            return False
        buttons=(Qt.MouseButton.MiddleButton,Qt.MouseButton.LeftButton) if self.hand else (Qt.MouseButton.MiddleButton,)
        if kind==QEvent.Type.MouseButtonPress and self.start is None and event.button() in buttons:
            self.start=event.position(); self.button=event.button(); self.cursor=watched.cursor()
            watched.setCursor(Qt.CursorShape.ClosedHandCursor)
            return True
        if kind==QEvent.Type.MouseMove and self.start is not None:
            delta=event.position()-self.start; self.start=event.position()
            self.scroll(-delta.x(),-delta.y())   # the content follows the mouse
            return True
        if kind==QEvent.Type.MouseButtonRelease and self.start is not None and event.button()==self.button:
            self.start=None; watched.setCursor(self.cursor)
            return True
        if kind==QEvent.Type.MouseButtonDblClick and self.double and event.button()==Qt.MouseButton.LeftButton:
            self.double(event.position())
            return True
        return False


class PictureItem(QGraphicsPixmapItem):
    """A picture in a ZoomView that stays smooth when shown much smaller than it is: below half size it is drawn
    from a copy scaled down by halves (made once per step), because drawing it straight would skip most pixels."""
    def __init__(self,pixmap=None):
        super().__init__(pixmap or QPixmap())
        self.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.copies={}

    def setPixmap(self,pixmap):
        self.copies={}
        super().setPixmap(pixmap)

    def paint(self,painter,option,widget=None):
        world=painter.worldTransform(); device=painter.device()
        shown=math.hypot(world.m11(),world.m12())*(device.devicePixelRatioF() if device else 1)   # device pixels per picture pixel
        original=self.pixmap()
        if shown<=0 or shown>=0.5 or original.isNull():
            return super().paint(painter,option,widget)
        level=min(8,math.ceil(math.log2(0.5/shown)))
        if level not in self.copies:
            self.copies[level]=original.scaled(max(1,round(original.width()/2**level)),max(1,round(original.height()/2**level)),
                                               Qt.AspectRatioMode.IgnoreAspectRatio,Qt.TransformationMode.SmoothTransformation)
        copy=self.copies[level]
        painter.save(); painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.scale(original.width()/copy.width(),original.height()/copy.height())
        painter.drawPixmap(0,0,copy)
        painter.restore()


class ClickCard(QFrame):
    """A card that runs `action` when clicked."""
    def __init__(self,action,parent=None):
        super().__init__(parent)
        self.action=action
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self,event):
        if event.button()==Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            QTimer.singleShot(0,self.action)   # the action rebuilds the page this card is on
        super().mouseReleaseEvent(event)


class OnResize(QObject):
    """Calls `callback` whenever `widget` is resized."""
    def __init__(self,widget,callback):
        super().__init__(widget)
        self.callback=callback
        widget.installEventFilter(self)

    def eventFilter(self,watched,event):
        if event.type()==QEvent.Type.Resize: self.callback()
        return False


def calendar_day(cal,index):
    """The date in a cell of a QCalendarWidget's day grid; None for the weekday and week-number headers."""
    if not index.isValid(): return None
    if cal.verticalHeaderFormat()!=QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader and index.column()==0: return None
    try: day=int(index.data())
    except (TypeError,ValueError): return None
    row=index.row()-(cal.horizontalHeaderFormat()!=QCalendarWidget.HorizontalHeaderFormat.NoHorizontalHeader)
    year,month=cal.yearShown(),cal.monthShown()
    if row==0 and day>7: month-=1      # the first row starts with the end of the previous month
    elif row>=4 and day<15: month+=1   # the last rows end with the start of the next month
    if month<1: year,month=year-1,12
    elif month>12: year,month=year+1,1
    return QDate(year,month,day)


class MonthOnly(QObject):
    """Keeps a QCalendarWidget on its month: the previous and next month's days in the grid's corners are drawn grey
    and ignore the mouse, so clicking them neither selects them nor turns the page (the arrows do that)."""
    MOUSE={QEvent.Type.MouseButtonPress,QEvent.Type.MouseButtonRelease,QEvent.Type.MouseButtonDblClick,QEvent.Type.MouseMove}

    def __init__(self,cal):
        super().__init__(cal)
        self.cal=cal
        self.view=cal.findChild(QTableView,'qt_calendar_calendarview')
        self.view.viewport().installEventFilter(self)
        self.view.installEventFilter(self)
        self.grey()

    def grey(self):
        """Qt draws other months' days in the disabled text colour, which the style sheet's `color` makes normal; the
        style sheet sets the palette again when the grid is polished, so this runs again when it is shown."""
        palette=self.view.palette()
        if palette.color(QPalette.ColorGroup.Disabled,QPalette.ColorRole.Text)!=QColor('#b3bcc8'):
            palette.setColor(QPalette.ColorGroup.Disabled,QPalette.ColorRole.Text,QColor('#b3bcc8'))
            self.view.setPalette(palette)

    def outside(self,date):
        return date is not None and (date.year(),date.month())!=(self.cal.yearShown(),self.cal.monthShown())

    def eventFilter(self,watched,event):
        if watched is self.view:
            if event.type() in (QEvent.Type.Polish,QEvent.Type.Show): self.grey()
            return False
        if event.type() in self.MOUSE:
            return self.outside(calendar_day(self.cal,self.view.indexAt(event.position().toPoint())))
        return False


def show_image(parent,name,data,actions=()):
    """Images are decoded in memory only; no plaintext copy is written to disk. They open fitted to the window (small
    ones at their actual size) with the usual viewer controls (ZoomView)."""
    pixmap=load_pixmap(data)
    dialog,layout=viewer_dialog(parent,name)
    dialog.setObjectName('image_viewer')
    scene=QGraphicsScene(dialog); picture=PictureItem(pixmap); scene.addItem(picture)
    view=ZoomView(scene,picture.boundingRect(),limits=(0.01,32),actual=1.0,largest=1.0,room=False)
    view.setObjectName('image_view'); view.setBackgroundBrush(QColor('#eef2f6'))
    layout.addWidget(view,1)
    level=zoom_level(); view.scaled.connect(lambda scale:level.setText(percent(round(scale*100))))
    zoom_keys(dialog,lambda:view.zoom(1.25),lambda:view.zoom(0.8),view.fit,view.actual_size)
    viewer_buttons(layout,dialog,[(tr('Pencereye Sığdır'),view.fit,'Ctrl+0'),(tr('Gerçek Boyut'),view.actual_size,'Ctrl+1'),
                                  (tr('Yakınlaştır'),lambda:view.zoom(1.25),'Ctrl++'),(tr('Uzaklaştır'),lambda:view.zoom(0.8),'Ctrl+-'),*actions],level)
    QTimer.singleShot(0,view.fit)
    view.setFocus()
    dialog.exec()


def pdf_scale(view):
    """How large a QPdfView draws its pages, 1 being the actual size. Its zoomFactor() stays as last set while the
    pages are fitted, so then the scale is worked out the way QPdfView lays the current page out."""
    from PySide6.QtPdfWidgets import QPdfView
    mode=view.zoomMode()
    if mode==QPdfView.ZoomMode.Custom: return view.zoomFactor()
    page=view.document().pagePointSize(view.pageNavigator().currentPage())*(view.logicalDpiX()/72)
    margins=view.documentMargins(); room=view.viewport().size()
    width=(room.width()-margins.left()-margins.right())/max(page.width(),1)
    if mode==QPdfView.ZoomMode.FitToWidth: return width
    return min(width,(room.height()-view.pageSpacing())/max(page.height(),1))


def show_pdf(parent,name,data,actions=()):
    """PDF pages are rendered from memory with QtPdf; no plaintext copy is written to disk. The wheel scrolls,
    Ctrl+wheel zooms around the mouse and dragging moves the pages (PanZoom), with the zoom keys of PDF readers."""
    from PySide6.QtPdf import QPdfDocument
    from PySide6.QtPdfWidgets import QPdfView
    dialog,layout=viewer_dialog(parent,name)
    source=QBuffer(dialog); source.setData(QByteArray(data)); source.open(QIODevice.OpenModeFlag.ReadOnly)
    document=QPdfDocument(dialog); document.load(source)
    if document.status()!=QPdfDocument.Status.Ready or document.pageCount()<1:
        dialog.deleteLater()
        raise ValueError(tr('PDF uygulama içinde görüntülenemedi; dosya bozuk veya parola korumalı olabilir.'))
    view=QPdfView(dialog); view.setObjectName('pdf_view')
    view.setDocument(document)
    view.setPageMode(QPdfView.PageMode.MultiPage)
    # A scroll bar that comes and goes changes the room a fitted page gets, so its height, so whether the bar is needed:
    # at some window sizes Qt showed and hid it forever and the window froze. The vertical one always stays, and the
    # horizontal one, which fitted pages never need, only appears when zoomed by hand.
    view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
    level=zoom_level()
    def show_level():
        level.setText(percent(round(pdf_scale(view)*100)))
    def fit(mode):
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if mode==QPdfView.ZoomMode.Custom else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        view.setZoomMode(mode)
        show_level()
    fit(QPdfView.ZoomMode.FitToWidth)
    layout.addWidget(label(tr('{count} sayfa',count=document.pageCount()),'muted'))
    layout.addWidget(view,1)
    def zoom(factor,at=None):
        """Zoom by `factor` (10%–800%), keeping the spot under `at` (a viewport position; the middle when None) in place."""
        current=pdf_scale(view)
        scale=max(min(0.1,current),min(max(8.0,current),current*factor))
        at=QPointF(view.viewport().rect().center()) if at is None else QPointF(at)
        across,down=view.horizontalScrollBar(),view.verticalScrollBar()
        spot=(across.value()+at.x(),down.value()+at.y())
        view.setZoomFactor(scale); fit(QPdfView.ZoomMode.Custom)
        across.setValue(round(spot[0]*scale/current-at.x())); down.setValue(round(spot[1]*scale/current-at.y()))
        show_level()
    PanZoom(view,lambda steps,at:zoom(1.2**steps,at))
    OnResize(view.viewport(),show_level)
    view.pageNavigator().currentPageChanged.connect(lambda page:show_level())
    zoom_keys(dialog,lambda:zoom(1.25),lambda:zoom(0.8),lambda:fit(QPdfView.ZoomMode.FitInView),
              lambda:zoom(1/pdf_scale(view)),lambda:fit(QPdfView.ZoomMode.FitToWidth))
    for keys,end in [('Home',False),('Ctrl+Home',False),('End',True),('Ctrl+End',True)]:   # the first or last page
        shortcut(dialog,keys,lambda end=end:view.verticalScrollBar().setValue(view.verticalScrollBar().maximum() if end else 0))
    viewer_buttons(layout,dialog,[(tr('Genişliğe Sığdır'),lambda:fit(QPdfView.ZoomMode.FitToWidth),'Ctrl+2'),
                                  (tr('Sayfaya Sığdır'),lambda:fit(QPdfView.ZoomMode.FitInView),'Ctrl+0'),
                                  (tr('Yakınlaştır'),lambda:zoom(1.25),'Ctrl++'),(tr('Uzaklaştır'),lambda:zoom(0.8),'Ctrl+-'),*actions],level)
    view.setFocus()
    dialog.exec()


def make_cad_views(parent,name,data,fallback=None):
    """Draw the views of a STEP model in a separate process while a small window waits.
    None when it fails (then `fallback`, e.g. opening the CAD program, is offered) or is cancelled."""
    box=QDialog(parent); box.setWindowTitle(name); box.setObjectName('cad_progress')
    lay=QVBoxLayout(box)
    lay.addWidget(label(tr('3B görünümler hazırlanıyor…'),'subheading'))
    lay.addWidget(label(tr('Büyük modellerde bu birkaç dakika sürebilir. Görünümler bir kez hazırlanır ve şifreli saklanır.'),'muted'))
    bar=QProgressBar(); bar.setRange(0,0); lay.addWidget(bar)
    lay.addWidget(button(tr('Vazgeç'),box.reject),0,Qt.AlignmentFlag.AlignRight)
    cancelled=[False]; result={}
    def work():
        try: result['bundle']=make_views(data,cancelled=lambda:cancelled[0])
        except Exception as exc: result['error']=exc
    thread=threading.Thread(target=work,daemon=True); thread.start()
    poll=QTimer(box); poll.setInterval(150); poll.timeout.connect(lambda:thread.is_alive() or box.accept()); poll.start()
    if not box.exec() and thread.is_alive():   # Vazgeç / Esc: stop the conversion
        cancelled[0]=True; thread.join(5)
        return None
    thread.join()
    if 'bundle' in result:
        return result['bundle']
    error=result.get('error')
    if isinstance(error,InterruptedError):
        return None
    reason=tr('Görünümleri hazırlamak çok uzun sürdü.') if isinstance(error,TimeoutError) else tr('Bu STEP dosyasından görünüm çizilemedi; dosya bozuk olabilir veya desteklenmeyen bir içerik taşıyor olabilir.')
    if fallback is None:
        QMessageBox.warning(parent,tr('3B görünümler oluşturulamadı'),reason)
    elif QMessageBox.question(parent,tr('3B görünümler oluşturulamadı'),reason+'\n\n'+tr('Dosya bilgisayardaki CAD programıyla açılsın mı?'))==QMessageBox.StandardButton.Yes:
        fallback()
    return None


class CadTile(QToolButton):
    """One of the small STEP views: the picture fills the whole tile (its white background up to the edges) and the
    view's name is written over its top. Clicking it brings the view to the large area."""
    def __init__(self):
        super().__init__()
        self.setObjectName('cad_tile'); self.key=None; self.picture=QPixmap(); self.cache=None
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Expanding); self.setMinimumSize(120,90)
        self.setCursor(Qt.CursorShape.PointingHandCursor); self.setAttribute(Qt.WidgetAttribute.WA_Hover)   # repainted on hover

    def show_view(self,key,picture):
        self.key=key; self.picture=picture; self.cache=None
        self.setText(tr(CAD_CAPTIONS[key])); self.update()

    def scaled(self,size):
        """The picture scaled to fit `size` at the screen's pixel ratio, kept until the size or the view changes."""
        ratio=self.devicePixelRatioF()
        if self.cache is None or self.cache[0]!=(size,ratio):
            picture=self.picture.scaled(size*ratio,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)
            picture.setDevicePixelRatio(ratio); self.cache=((size,ratio),picture)
        return self.cache[1]

    def paintEvent(self,event):
        painter=QPainter(self); painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        frame=QRectF(self.rect()).adjusted(0.5,0.5,-0.5,-0.5)
        outline=QPainterPath(); outline.addRoundedRect(frame,6,6)
        painter.fillPath(outline,QColor('white')); painter.setClipPath(outline)
        if not self.picture.isNull():
            picture=self.scaled(self.size()-QSize(4,4))
            shown=picture.deviceIndependentSize()
            painter.drawPixmap(QPointF((self.width()-shown.width())/2,(self.height()-shown.height())/2),picture)
        font=QFont(self.font()); font.setWeight(QFont.Weight.DemiBold); painter.setFont(font)
        band=QRectF(0,6,self.width(),painter.fontMetrics().height()+4)
        width=painter.fontMetrics().horizontalAdvance(self.text())+16
        pill=QRectF((self.width()-width)/2,band.top(),width,band.height())
        painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QColor(255,255,255,215)); painter.drawRoundedRect(pill,4,4)
        painter.setPen(QColor('#1d2b3a')); painter.drawText(band,Qt.AlignmentFlag.AlignHCenter|Qt.AlignmentFlag.AlignVCenter,self.text())
        painter.setClipping(False); painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor('#0f8b7d' if self.isDown() else '#79bfb6' if self.underMouse() else '#dce4ee'),1))
        painter.drawPath(outline)


def show_cad(parent,service,item,data,actions=(),fallback=None):
    """A STEP model as pictures from every axis: a large view on the left (isometric at first) and the other six,
    in pairs of opposite sides, on the right; clicking one of them brings it to the large view. The pictures are
    made once (or taken from the vault) and shown from memory."""
    bundle=service.cad_views(item['id']) if item.get('id') else None
    if bundle is None:
        bundle=make_cad_views(parent,item['name'],data,fallback)
        if bundle is None: return
        if item.get('id'):
            try: service.save_cad_views(item['id'],bundle)
            except Exception: pass   # shown anyway; made again next time
    info,images=read_bundle(bundle)
    if outdated(info) and item.get('id'):   # drawn by an earlier version (smaller, or all steel blue): shown now, drawn again in the background
        window=parent   # the main window the viewer was opened from, maybe through an edit dialog
        while window is not None and not isinstance(window,MainWindow): window=window.parentWidget()
        if window is not None: window.redraw_cad_views(item['id'])
    dialog,layout=viewer_dialog(parent,item['name'])
    dialog.setObjectName('cad_viewer')
    size=' × '.join(f'{value:g}' for value in info.get('size_mm',[]))
    layout.addWidget(label(tr('{size} mm • Bir görünüme tıklayınca büyük alanda gösterilir. Büyük görünümü tekerlekle yakınlaştırın, sürükleyerek kaydırın.',size=size),'muted'))
    body=QHBoxLayout(); layout.addLayout(body,1)
    main_box=QVBoxLayout(); caption=label('','subheading'); caption.setObjectName('cad_main_caption')
    # the large view: wheel zoom around the mouse, drag to move; zooming stops at 4 screen pixels per picture pixel
    scene=QGraphicsScene(dialog); picture=PictureItem(); scene.addItem(picture)
    main=ZoomView(scene,QRectF(0,0,1,1),limits=(0.05,4),actual=1.0); main.setObjectName('cad_main_view')
    main.setMinimumSize(320,240); main.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Expanding)
    main.setBackgroundBrush(QColor('white'))
    main.setStyleSheet('QGraphicsView#cad_main_view { background: white; border: 1px solid #dce4ee; border-radius: 6px; }')
    main_box.addWidget(caption); main_box.addWidget(main,1); body.addLayout(main_box,3)
    grid=QGridLayout(); grid.setSpacing(8); body.addLayout(grid,2)
    pixmaps={key:QPixmap.fromImage(QImage.fromData(png)) for key,png in images.items()}
    order=[key for key in ('iso','front','back','top','bottom','left','right') if key in pixmaps]
    shown=[order[0]]
    def show_main():   # a view brought to the large area starts fitted to it
        caption.setText(tr(CAD_CAPTIONS[shown[0]]))
        picture.setPixmap(pixmaps[shown[0]])
        main.set_home(picture.boundingRect()); main.fit()
    def bring(tile):
        key=tile.key; tile.show_view(shown[0],pixmaps[shown[0]]); shown[0]=key; show_main()
    for index,key in enumerate(order[1:]):
        tile=CadTile(); tile.show_view(key,pixmaps[key])
        tile.clicked.connect(lambda checked=False,tile=tile:bring(tile))
        grid.addWidget(tile,index//2,index%2)
    zoom_keys(dialog,lambda:main.zoom(1.25),lambda:main.zoom(0.8),main.fit,main.actual_size)
    viewer_buttons(layout,dialog,[(tr('Pencereye Sığdır'),main.fit,'Ctrl+0'),(tr('Yakınlaştır'),lambda:main.zoom(1.25),'Ctrl++'),
                                  (tr('Uzaklaştır'),lambda:main.zoom(0.8),'Ctrl+-'),*actions])
    dialog.resize(max(dialog.width(),1100),max(dialog.height(),720))
    show_main()
    QTimer.singleShot(0,main.fit)
    main.setFocus()
    dialog.exec()


class CadViewMaker(QObject):
    """Makes the 3D view pictures of saved STEP attachments in the background, one file at a time, and stores
    them (vault access stays in the main thread), so opening a STEP file later is instant."""
    def __init__(self,window):
        super().__init__(window)
        self.window=window; self.pending=[]; self.failed=set(); self.current=None; self.stopped=False
        self.timer=QTimer(self); self.timer.setInterval(500); self.timer.timeout.connect(self.tick)

    def add(self,ident):
        if ident in self.failed or ident in self.pending or (self.current and self.current['id']==ident): return
        self.pending.append(ident)
        if not self.stopped: self.timer.start()

    def tick(self):
        job=self.current
        if job and job['thread'].is_alive(): return
        if job:
            self.current=None
            try:
                if 'bundle' in job and needs_drawing(self.window.s.cad_views(job['id'])):   # missing or outdated
                    self.window.s.save_cad_views(job['id'],job['bundle'])
                elif 'error' in job:
                    self.failed.add(job['id'])   # not tried again in this session; opening it still offers the CAD program
            except Exception:
                self.failed.add(job['id'])
        if self.stopped or not self.pending:
            self.timer.stop(); return
        ident=self.pending.pop(0)
        try:
            if not needs_drawing(self.window.s.cad_views(ident)): return   # already drawn by this version (one check per tick)
            data=self.window.s.attachment_data(ident)
        except Exception: self.failed.add(ident); return
        job={'id':ident}
        def work():
            try: job['bundle']=make_views(data,cancelled=lambda:self.stopped)
            except Exception as exc: job['error']=exc
        job['thread']=threading.Thread(target=work,daemon=True); job['thread'].start()
        self.current=job

    def stop(self):
        """Stop at lock or exit: the running conversion process is killed."""
        self.stopped=True; self.timer.stop()
        if self.current: self.current['thread'].join(2)


class ZoomView(QGraphicsView):
    """A picture or drawing with the usual Windows viewer controls (PanZoom): the wheel or Ctrl+wheel zooms around
    the mouse, dragging with the left or middle button moves it, Shift+wheel moves it sideways, the arrow and page keys
    scroll, and a double click zooms in on that spot (to the actual size when that is larger) or, once zoomed or moved,
    fits it again. It is fitted to the window (also after a resize) until the user zooms or moves it. `limits` bound
    the scale (view pixels per scene unit), `actual` is the scale of the actual size (None: it has none), `largest`
    the most fitting enlarges it (None: no limit) and `room` leaves space around it to move it."""
    scaled=Signal(float)   # the scale after every zoom or fit

    def __init__(self,scene,home,limits=(0.05,5000),actual=None,largest=None,room=True):
        super().__init__(scene)
        self.limits,self.actual,self.largest,self.room=limits,actual,largest,room
        self.setRenderHints(QPainter.RenderHint.Antialiasing|QPainter.RenderHint.TextAntialiasing)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)   # zoom_to() keeps the spot under the mouse itself
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)   # dragging moves the drawing
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.mouse=PanZoom(self,lambda steps,at:self.zoom(1.2**steps,at),wheel_zooms=True,double=self.toggle,moved=self.moved)
        self.set_home(home)

    def set_home(self,home):
        """The area `fit()` shows (scene units), with room around it to move the drawing."""
        self.home=home
        room=max(home.width(),home.height(),10) if self.room else 0
        self.scene().setSceneRect(home.adjusted(-room,-room,room,room))   # space to move the drawing around
        self.fitted=True   # follows the window size until the user zooms or moves the drawing

    def moved(self):
        self.fitted=False

    def fit(self):
        margin=max(self.home.width(),self.home.height())*0.03
        self.fitInView(self.home.adjusted(-margin,-margin,margin,margin),Qt.AspectRatioMode.KeepAspectRatio)
        if self.largest and self.transform().m11()>self.largest:   # a small picture is not enlarged
            self.setTransform(QTransform.fromScale(self.largest,self.largest)); self.centerOn(self.home.center())
        self.fitted=True
        self.scaled.emit(self.transform().m11())

    def zoom(self,factor,at=None):
        """Zoom by `factor`, keeping the spot under `at` (a viewport position; the middle when None) in place."""
        self.zoom_to(self.transform().m11()*factor,at)

    def zoom_to(self,scale,at=None):
        current=self.transform().m11()
        scale=max(min(self.limits[0],current),min(max(self.limits[1],current),scale))   # never past the limits (or further past them)
        self.fitted=False
        if abs(scale-current)>current*1e-9:
            at=QPointF(self.viewport().rect().center()) if at is None else QPointF(at)
            spot=self.mapToScene(at.toPoint())
            self.scale(scale/current,scale/current)
            shift=self.mapFromScene(spot)-at.toPoint()   # where that spot went
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value()+shift.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value()+shift.y())
        self.scaled.emit(self.transform().m11())

    def actual_size(self):
        if self.actual: self.zoom_to(self.actual)

    def toggle(self,at):
        """Double click: zoom in on that spot, or fit again when already zoomed or moved."""
        if not self.fitted: return self.fit()
        scale=self.transform().m11()
        self.zoom_to(self.actual if self.actual and self.actual>scale*1.2 else scale*2,at)

    def keyPressEvent(self,event):
        if event.key() in (Qt.Key.Key_Left,Qt.Key.Key_Right,Qt.Key.Key_Up,Qt.Key.Key_Down,Qt.Key.Key_PageUp,Qt.Key.Key_PageDown):
            self.fitted=False   # the scroll keys move the drawing (Qt scrolls the hidden scroll bars)
        super().keyPressEvent(event)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if self.fitted: self.fit()


class KiCadView(ZoomView):
    """A KiCad drawing in millimetres."""
    def __init__(self,scene,home):
        super().__init__(scene,home)
        self.setObjectName('kicad_view')


def kicad_summary(info):
    """One line about a drawn KiCad file (kicad_view.build's info)."""
    if info['kind']=='board':
        parts=[tr('Baskı devre kartı')]
        if info['width'] and info['height']: parts.append(f"{info['width']:g} × {info['height']:g} mm")
        parts+=[tr('{count} bakır katman',count=info['copper']),tr('{count} footprint',count=info['footprints']),
                tr('{count} iz',count=info['tracks']),tr('{count} via',count=info['vias'])]
    elif info['kind']=='footprint':
        parts=[tr('Footprint')+(' '+info['name'] if info['name'] else ''),tr('{count} pad',count=info['pads'])]
    else:
        parts=[info['title']] if info['title'] else []
        parts+=[tr('Şema'),tr('{count} sembol',count=info['symbols'])]
        if info['sheets']: parts.append(tr('{count} alt sayfa ayrı dosyada; burada yalnızca çerçevesi görünür',count=info['sheets']))
    return ' • '.join(parts)


def show_kicad(parent,name,data,actions=(),fallback=None):
    """A KiCad schematic, board or footprint drawn by the app itself (KiCad is not needed), from memory.
    Boards and footprints get a check box per layer group. When the file cannot be drawn, `fallback`
    (opening it in KiCad) is offered."""
    try:
        scene,info,layers,home=busy(lambda:kicad_build(name,data))
    except Exception:
        reason=tr('Bu KiCad dosyası uygulama içinde gösterilemedi; dosya bozuk olabilir veya desteklenmeyen bir içerik taşıyor olabilir.')
        if fallback is None: QMessageBox.warning(parent,tr('KiCad dosyası açılamadı'),reason)
        elif QMessageBox.question(parent,tr('KiCad dosyası açılamadı'),reason+'\n\n'+tr('Dosya KiCad ile açılsın mı?'))==QMessageBox.StandardButton.Yes:
            fallback()
        return
    dialog,layout=viewer_dialog(parent,name)
    dialog.setObjectName('kicad_viewer')
    scene.setParent(dialog)   # the scene goes with the window
    view=KiCadView(scene,home)
    layout.addWidget(label(kicad_summary(info)+' • '+tr('Tekerlekle yakınlaştırın, sürükleyerek kaydırın.'),'muted'))
    groups={}
    for layer,items in layers.items():   # inner copper layers share one check box
        groups.setdefault(tr('İç Katmanlar') if re.fullmatch(r'In\d+\.Cu',layer) else tr('Vialar') if layer==VIAS else layer,[]).extend(items)
    if info['kind']!='schematic' and groups:
        order=['F.Cu',tr('İç Katmanlar'),'B.Cu',tr('Vialar'),'F.SilkS','B.SilkS','F.Fab','B.Fab','Edge.Cuts']
        row=QHBoxLayout(); row.addWidget(label(tr('Katmanlar:'),'muted'))
        for group in sorted(groups,key=lambda g:(order.index(g) if g in order else len(order),g)):
            box=QCheckBox(group); box.setObjectName('kicad_layer')
            box.setChecked(any(item.isVisible() for item in groups[group]))
            box.toggled.connect(lambda on,items=groups[group]:[item.setVisible(on) for item in items])
            row.addWidget(box)
        row.addStretch(); layout.addLayout(row)
    layout.addWidget(view,1)
    zoom_keys(dialog,lambda:view.zoom(1.25),lambda:view.zoom(0.8),view.fit)
    viewer_buttons(layout,dialog,[(tr('Pencereye Sığdır'),view.fit,'Ctrl+0'),(tr('Yakınlaştır'),lambda:view.zoom(1.25),'Ctrl++'),
                                  (tr('Uzaklaştır'),lambda:view.zoom(0.8),'Ctrl+-'),*actions])
    dialog.resize(max(dialog.width(),1100),max(dialog.height(),760))
    QTimer.singleShot(0,view.fit)
    view.setFocus()
    dialog.exec()


def show_text(parent,name,data,actions=()):
    limit=5*1024*1024
    dialog,layout=viewer_dialog(parent,name)
    editor=QPlainTextEdit(); editor.setObjectName('text_view'); editor.setReadOnly(True)
    if extension(name)=='csv':
        editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
    editor.setPlainText(decode_text(data[:limit]))
    if len(data)>limit:
        layout.addWidget(label(tr('Dosyanın yalnızca ilk 5 MB’ı gösteriliyor.'),'muted'))
    layout.addWidget(editor,1)
    # The app's style sheet sets every widget's font, which setFont() cannot change, so the fixed-width font and its
    # size go in the editor's own style sheet (in points: Qt takes only whole pixels there).
    fixed=QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont).family()
    editor.ensurePolished(); normal=editor.font()
    points=normal.pointSizeF() if normal.pointSizeF()>0 else normal.pixelSize()*72/editor.logicalDpiY()
    steps=[0]; level=zoom_level()
    def zoom(change):
        """Larger or smaller text, 10% per step; `zoom(-steps[0])` is the normal size."""
        steps[0]=max(-6,min(20,steps[0]+change)); factor=1.1**steps[0]
        editor.setStyleSheet(f"QPlainTextEdit {{ font-family: '{fixed}'; font-size: {points*factor:.2f}pt; }}")
        level.setText(percent(round(factor*100)))
    zoom(0)
    PanZoom(editor,lambda change,at:zoom(change),hand=False,line=lambda:editor.fontMetrics().lineSpacing())   # the left button selects text
    zoom_keys(dialog,lambda:zoom(1),lambda:zoom(-1),lambda:zoom(-steps[0]))
    viewer_buttons(layout,dialog,[(tr('Yakınlaştır'),lambda:zoom(1),'Ctrl++'),(tr('Uzaklaştır'),lambda:zoom(-1),'Ctrl+-'),*actions],level)
    editor.setFocus()
    dialog.exec()


def manual_browser():
    """The illustrated user manual (manual/<language>.html) in a read-only browser."""
    browser=QTextBrowser(); browser.setObjectName('user_manual')
    browser.setOpenExternalLinks(True)
    browser.setSearchPaths([str(MANUAL_DIR)])
    browser.setSource(QUrl.fromLocalFile(str(MANUAL_DIR/f'{language()}.html')))
    return browser


def guarded(parent,title,action):
    try:
        return action()
    except Exception as exc:
        QMessageBox.warning(parent,title,str(exc))
        return None


def attachment_bytes(service,item):
    """Plaintext of a staged ({'data':…}) or saved ({'id':…}) attachment, decrypted in memory."""
    if item.get('missing'):
        raise ValueError(tr('Ekin verisi ek dosyasında bulunamadı. Yedekten geri yükleyebilirsiniz.'))
    return item['data'] if 'data' in item else service.attachment_data(item['id'])


def open_attachment(parent,service,item):
    data=busy(lambda:attachment_bytes(service,item))
    name=item['name']; ext=extension(name)
    save=(tr('Farklı Kaydet'),lambda:guarded(parent,tr('Kaydedilemedi'),lambda:save_attachment_copy(parent,service,name,data)))
    external=(tr('Harici Programla Aç'),lambda:guarded(parent,tr('Açılamadı'),lambda:open_external(parent,service,name,data)))
    if item['kind']=='Resim':
        show_image(parent,name,data,[save])
    elif ext=='pdf':
        try:
            show_pdf(parent,name,data,[external,save])
        except ValueError as exc:
            if QMessageBox.question(parent,tr('PDF açılamadı'),str(exc)+'\n\n'+tr('Dosya bilgisayardaki PDF programıyla açılsın mı?'))==QMessageBox.StandardButton.Yes:
                open_external(parent,service,name,data)
    elif ext in ('txt','csv','kicad_pro','kicad_sym'):   # a KiCad project or symbol library is shown as text
        show_text(parent,name,data,[external,save])
    elif ext in ('step','stp'):
        show_cad(parent,service,item,data,[external,save],fallback=external[1])
    elif ext in ('kicad_sch','kicad_pcb','kicad_mod'):
        show_kicad(parent,name,data,[external,save],fallback=external[1])
    else:
        open_external(parent,service,name,data)


def open_external(parent,service,name,data):
    if service.setting('attachment_open_warned','0')!='1':
        QMessageBox.information(parent,tr('Dosya harici programda açılıyor'),tr('Word ve Excel gibi programlar şifreli dosyayı okuyamaz. Bu yüzden ekin geçici, salt okunur ve şifresiz bir kopyası oluşturulur; kopya uygulama kilitlenince veya kapanınca silinir.\n\nKopyada yaptığınız değişiklikler eke kaydedilmez. Değiştirmek için dosyayı Farklı Kaydet ile saklayıp yeniden ekleyin.'))
        service.set_setting('attachment_open_warned','1')
    path=service.open_copy(name,data)
    program=kicad_program(extension(name))   # schematics, boards and projects open in KiCad itself when it is installed
    if program:
        subprocess.Popen([program,str(path)])
        return
    if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
        raise ValueError(tr('Bu dosya türünü açacak bir program bulunamadı. Farklı Kaydet ile dışarı aktarabilirsiniz.'))


def ask_attachment_name(parent,name):
    """Ask for a new attachment name, with the part before the extension preselected. None when cancelled."""
    dialog=QInputDialog(parent)
    dialog.setWindowTitle(tr('Eki Yeniden Adlandır'))
    dialog.setLabelText(tr('Yeni ad (uzantı korunur):'))
    dialog.setTextValue(name)
    dialog.resize(max(460,dialog.sizeHint().width()),dialog.sizeHint().height())
    ext=extension(name)
    stem=len(name)-len(ext)-1 if ext and name.lower().endswith('.'+ext) else len(name)
    def select_stem():
        edit=dialog.findChild(QLineEdit)
        if edit: edit.setSelection(0,stem)
    QTimer.singleShot(0,select_stem)
    if not dialog.exec():
        return None
    return renamed(name,dialog.textValue())


def save_attachment_copy(parent,service,name,data):
    path,_=QFileDialog.getSaveFileName(parent,tr('Eki Farklı Kaydet (şifresiz kopya)'),safe_filename(name))
    if path:
        service.save_copy(data,path)
        QMessageBox.information(parent,tr('Kaydedildi'),tr('Dosya kaydedildi. Bu kopya şifreli değildir.'))


def save_attachment_copies(parent,service,items):
    """Farklı Kaydet for several attachments: plaintext copies in a chosen folder; a name already there gets (2), (3)…"""
    folder=QFileDialog.getExistingDirectory(parent,tr('Eklerin kaydedileceği klasörü seçin (şifresiz kopyalar)'))
    if not folder: return
    for item in items:
        name=Path(safe_filename(item['name'])); target=Path(folder)/name; number=2
        while target.exists():
            target=Path(folder)/f'{name.stem} ({number}){name.suffix}'; number+=1
        service.save_copy(busy(lambda:attachment_bytes(service,item)),target)
    QMessageBox.information(parent,tr('Kaydedildi'),tr('{count} dosya kaydedildi. Bu kopyalar şifreli değildir.',count=len(items)))


class AttachmentPanel(QWidget):
    """Staged attachments of one record, listed with a small thumbnail, name, description and size; changes (adding,
    removing, renaming, describing) are applied only when the record is saved."""
    THUMB,NAME,NOTE,SIZE=range(4)   # columns

    def __init__(self,service,items=(),parent=None):
        super().__init__(parent)
        self.s=service
        self.items=[dict(item) for item in items]
        self.on_change=None   # called after every refresh, e.g. to update a tab title with the count
        self.setAcceptDrops(True)
        layout=QVBoxLayout(self); layout.setContentsMargins(0,0,0,0)
        actions=QHBoxLayout()
        actions.addWidget(button(tr('+ Dosya / Resim Ekle'),self.add_files))
        actions.addWidget(button(tr('Aç'),self.open_selected))
        actions.addWidget(button(tr('Farklı Kaydet'),self.save_selected))
        actions.addWidget(button(tr('Seçileni Kaldır'),self.remove_selected))
        layout.addLayout(actions)
        self.gallery=QTableWidget(0,4)
        self.gallery.setObjectName('attachment_gallery')
        self.gallery.setHorizontalHeaderLabels(['',tr('Dosya adı'),tr('Açıklama'),tr('Boyut')])
        self.gallery.verticalHeader().setVisible(False)
        self.gallery.verticalHeader().setDefaultSectionSize(44)
        self.gallery.setIconSize(QSize(48,36))
        self.gallery.setShowGrid(False)
        self.gallery.setWordWrap(False)
        self.gallery.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.gallery.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)   # Ctrl/Shift + click: several files to save or remove
        self.gallery.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked)   # only the description cells are editable
        self.gallery.setDragDropMode(QAbstractItemView.DragDropMode.NoDragDrop)
        self.gallery.setAcceptDrops(False); self.gallery.viewport().setAcceptDrops(False)
        header=self.gallery.horizontalHeader(); header.setHighlightSections(False)
        header.setSectionResizeMode(self.THUMB,QHeaderView.ResizeMode.Fixed); self.gallery.setColumnWidth(self.THUMB,62)
        header.setSectionResizeMode(self.NAME,QHeaderView.ResizeMode.Interactive); self.gallery.setColumnWidth(self.NAME,280)
        header.setSectionResizeMode(self.NOTE,QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(self.SIZE,QHeaderView.ResizeMode.ResizeToContents)
        self.gallery.setMinimumHeight(150)
        # a double click writes the description in its own column and opens the file anywhere else
        self.gallery.cellDoubleClicked.connect(lambda row,column:column!=self.NOTE and (self.select(row),self.open_selected()))
        self.gallery.itemChanged.connect(self._described)
        self.gallery.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.gallery.customContextMenuRequested.connect(self._menu)
        self.shortcuts=[]
        for keys,callback in [(QKeySequence.StandardKey.Paste,self.paste),(QKeySequence.StandardKey.Delete,self.remove_selected),('Return',self.open_selected),('Enter',self.open_selected),('F2',self.rename_selected)]:
            action=QShortcut(QKeySequence(keys),self.gallery)
            action.setContext(Qt.ShortcutContext.WidgetShortcut)
            action.activated.connect(callback)
            self.shortcuts.append(action)
        layout.addWidget(self.gallery)
        self.info=label('','muted'); layout.addWidget(self.info)
        self.refresh(0)

    def value(self):
        return self.items

    def refresh(self,current=None):
        """Rebuild the list; select `current` (default: the newest item)."""
        self.gallery.blockSignals(True)   # filling the description cells is not an edit
        self.gallery.setRowCount(len(self.items))
        for row,item in enumerate(self.items):
            if item.get('missing'):
                icon=file_icon(item['name'],True,small=True)
            elif item.get('thumbnail'):
                pixmap=QPixmap(); pixmap.loadFromData(item['thumbnail']); icon=QIcon(pixmap)
            else:
                icon=file_icon(item['name'],small=True)
            note=item.get('description') or ''
            tip=[item['name'],f"{tr(type_label(item['name']))} • {format_size(item['size'])}"]
            if item.get('width'):
                tip.append(tr('{width}×{height} piksel',width=item['width'],height=item['height']))
            pending='data' in item or item.get('renamed') or item.get('described')
            if pending:
                tip.append(tr('Henüz kaydedilmedi'))
            if item.get('missing'):
                tip.append(tr('Dosya bulunamadı; yedekten geri yükleyin.'))
            tip.append(tr('Açmak için çift tıklayın.'))
            cells=[QTableWidgetItem(icon,''),QTableWidgetItem(item['name']),QTableWidgetItem(note),QTableWidgetItem(format_size(item['size']))]
            cells[self.SIZE].setTextAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter)
            for column,cell in enumerate(cells):
                flags=Qt.ItemFlag.ItemIsSelectable|Qt.ItemFlag.ItemIsEnabled
                cell.setFlags(flags|Qt.ItemFlag.ItemIsEditable if column==self.NOTE else flags)
                cell.setToolTip((note+'\n\n' if note else '')+tr('Açıklama yazmak için çift tıklayın.') if column==self.NOTE else '\n'.join(tip))
                if pending:
                    font=cell.font(); font.setItalic(True); cell.setFont(font)
                self.gallery.setItem(row,column,cell)
        self.gallery.blockSignals(False)
        total=sum(item['size'] for item in self.items)
        self.info.setText(tr('{count} ek • Toplam {size} • Değişiklikler Kaydet ile uygulanır.\nResim, SVG, PDF, Word, Excel, PowerPoint, TXT, STEP, KiCad, ZIP, 7Z, RAR • En fazla {limit} MB / dosya • Sürükle-bırak veya Ctrl+V ile de eklenebilir',count=len(self.items),size=format_size(total),limit=MAX_ATTACHMENT_MB))
        if self.items:
            self.select(len(self.items)-1 if current is None else max(0,min(current,len(self.items)-1)))
        if self.on_change:
            self.on_change()

    def select(self,row):
        if 0<=row<self.gallery.rowCount(): self.gallery.setCurrentCell(row,self.NAME)

    def _described(self,cell):
        """A description typed into the list; like a new name, it is applied when the record is saved."""
        row=cell.row()
        if cell.column()!=self.NOTE or not 0<=row<len(self.items): return
        item=self.items[row]
        note=' '.join(cell.text().split())[:ATTACHMENT_NOTE_MAX]
        if note!=(item.get('description') or ''):
            item['description']=note
            if 'data' not in item: item['described']=True
        QTimer.singleShot(0,self,lambda:self.refresh(row))   # after the editor has closed

    def describe_selected(self):
        row=self.gallery.currentRow()
        if 0<=row<len(self.items): self.gallery.editItem(self.gallery.item(row,self.NOTE))

    def _stage(self,name,data):
        pending=sum(item['size'] for item in self.items if 'data' in item)
        if pending+len(data)>MAX_STAGED_BYTES:
            raise ValueError(tr('Tek seferde en fazla 200 MB yeni ek eklenebilir; önce Kaydet ile kaydedin.'))
        self.items.append(self.s.prepare_attachment(name,data))

    def add_files(self):
        paths,_=QFileDialog.getOpenFileNames(self,tr('Dosya veya Resim Seç'),'',dialog_filter())
        self.add_paths(paths)

    def add_paths(self,paths):
        added,errors=0,[]
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for path in paths:
                try:
                    with Path(path).open('rb') as stream:
                        data=stream.read(MAX_ATTACHMENT_BYTES+1)
                    self._stage(Path(path).name,data)
                    added+=1
                except Exception as exc:
                    errors.append(f'{Path(path).name}: {exc}')
        finally:
            QApplication.restoreOverrideCursor()
        if added: self.refresh()
        if errors: QMessageBox.warning(self,tr('Bazı dosyalar eklenemedi'),'\n\n'.join(errors[:10]))

    def paste(self):
        mime=QApplication.clipboard().mimeData()
        local=[url.toLocalFile() for url in mime.urls() if url.isLocalFile()] if mime.hasUrls() else []
        if local:
            self.add_paths(local)
        elif mime.hasImage():
            image=mime.imageData()
            if isinstance(image,QPixmap): image=image.toImage()
            buffer=QBuffer(); buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            if not isinstance(image,QImage) or not image.save(buffer,'PNG'):
                QMessageBox.warning(self,tr('Yapıştırılamadı'),tr('Panodaki resim okunamadı.')); return
            guarded(self,tr('Yapıştırılamadı'),lambda:self._stage(f"{tr('Ekran görüntüsü')} {now():%Y-%m-%d %H-%M-%S}.png",bytes(buffer.data())))
            self.refresh()

    def dragEnterEvent(self,event):
        if event.mimeData().hasUrls() and any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self,event):
        self.add_paths([url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()])
        event.acceptProposedAction()

    def selected_item(self):
        """The item clicked last (Open, Rename and Describe act on one file)."""
        rows=self.selected_rows()
        row=self.gallery.currentRow() if self.gallery.currentRow() in rows else (rows[0] if rows else -1)
        return self.items[row] if 0<=row<len(self.items) else None

    def selected_rows(self):
        return [row for row in selected_rows(self.gallery) if row<len(self.items)]

    def remove_selected(self):
        """Remove every selected file (applied when the record is saved)."""
        rows=self.selected_rows()
        if rows:
            for row in reversed(rows): self.items.pop(row)
            self.refresh(rows[0])

    def open_selected(self):
        item=self.selected_item()
        if item: guarded(self,tr('Ek açılamadı'),lambda:open_attachment(self,self.s,item))

    def save_selected(self):
        """One selected file: saved under a chosen name; several: into a chosen folder."""
        rows=self.selected_rows()
        if len(rows)>1:
            guarded(self,tr('Kaydedilemedi'),lambda:save_attachment_copies(self,self.s,[self.items[row] for row in rows]))
            return
        item=self.selected_item()
        if item: guarded(self,tr('Kaydedilemedi'),lambda:save_attachment_copy(self,self.s,item['name'],busy(lambda:attachment_bytes(self.s,item))))

    def rename_selected(self):
        """Rename the selected attachment; like adding and removing, it is applied when the record is saved."""
        row=self.gallery.currentRow()
        if not 0<=row<len(self.items): return
        item=self.items[row]
        name=guarded(self,tr('Ek yeniden adlandırılamadı'),lambda:ask_attachment_name(self,item['name']))
        if name and name!=item['name']:
            item['name']=name
            if 'data' not in item: item['renamed']=True
            self.refresh(row)

    def _menu(self,point):
        menu=QMenu(self)
        under=self.gallery.itemAt(point)
        if under:
            pick_row(self.gallery,under.row())   # on a selected row the menu acts on every selected file
        if under and len(self.selected_rows())>1:
            menu.addAction(tr('{count} dosya seçili',count=len(self.selected_rows()))).setEnabled(False)
            menu.addSeparator()
            menu.addAction(tr('Farklı Kaydet'),self.save_selected)
            menu.addAction(tr('Kaldır'),self.remove_selected)
            menu.addSeparator()
        elif under:
            menu.addAction(tr('Aç'),self.open_selected)
            menu.addAction(tr('Yeniden Adlandır… (F2)'),self.rename_selected)
            menu.addAction(tr('Açıklama Yaz…'),self.describe_selected)
            menu.addAction(tr('Farklı Kaydet'),self.save_selected)
            menu.addAction(tr('Kaldır'),self.remove_selected)
            menu.addSeparator()
        menu.addAction(tr('Dosya / Resim Ekle'),self.add_files)
        menu.addAction(tr('Yapıştır (Ctrl+V)'),self.paste)
        menu.exec(self.gallery.viewport().mapToGlobal(point))


class OptionalDate(QWidget):
    """A date and time ('YYYY-MM-DDTHH:MM'), or only a date ('YYYY-MM-DD') when `day`, that the check box sets or
    leaves unset (None); it starts from now when unset."""
    def __init__(self,value=None,parent=None,day=False):
        super().__init__(parent)
        layout=QHBoxLayout(self)
        layout.setContentsMargins(0,0,0,0)
        self.setSizePolicy(QSizePolicy.Policy.Preferred,QSizePolicy.Policy.Fixed)   # one line high, even in a maximized window
        self.day=day
        self.enabled=QCheckBox(tr('Belirle'))
        self.edit=QDateEdit() if day else QDateTimeEdit()
        self.edit.setCalendarPopup(True)
        if day:
            self.edit.setDisplayFormat('dd.MM.yyyy')
            self.edit.setDate(QDate.fromString(value or stamp()[:10],'yyyy-MM-dd'))
        else:
            self.edit.setDisplayFormat('dd.MM.yyyy HH:mm')
            self.edit.setDateTime(QDateTime.fromString(value or stamp(),'yyyy-MM-ddTHH:mm'))
        self.enabled.setChecked(bool(value))
        self.edit.setEnabled(bool(value))
        self.enabled.toggled.connect(self.edit.setEnabled)
        layout.addWidget(self.enabled)
        layout.addWidget(self.edit,1)

    def value(self):
        if not self.enabled.isChecked(): return None
        return self.edit.date().toString('yyyy-MM-dd') if self.day else self.edit.dateTime().toString('yyyy-MM-ddTHH:mm')


TASK_FIELDS_WIDTH=570   # the task window's fields column at its normal size (1180 px): never wider


def form_state(root):
    """What a window's fields hold (texts, choices, ticks, dates, numbers, picked projects, staged attachments), to tell
    whether closing it would lose changes. Fields of other windows opened from it (pickers) are left out."""
    values=[]
    for widget in root.findChildren(QWidget):
        if widget.window() is not root: continue
        if isinstance(widget,(CheckCombo,ProjectPicker)): values.append(widget.value())
        elif isinstance(widget,AttachmentPanel): values.append([dict(item) for item in widget.value()])
        elif isinstance(widget,QLineEdit):
            if not isinstance(widget.parentWidget(),(QAbstractSpinBox,QComboBox)): values.append(widget.text())   # theirs come below
        elif isinstance(widget,(QTextEdit,QPlainTextEdit)): values.append(widget.toPlainText())
        elif isinstance(widget,QComboBox): values.append(widget.currentIndex())
        elif isinstance(widget,QAbstractSpinBox): values.append(widget.text())
        elif isinstance(widget,QAbstractButton) and widget.isCheckable(): values.append(widget.isChecked())
        elif isinstance(widget,QListWidget): values.append([widget.item(i).checkState()==Qt.CheckState.Checked for i in range(widget.count())])
    return values


class Form(QDialog):
    """An edit window: fields over Kaydet / Kapat. Kaydet (Ctrl+S) saves and leaves the window open ("✓ Kaydedildi: HH:MM"
    at the bottom left); Kapat, Esc and the title-bar X close it, asking first when something changed since the last save.
    exec() is true when anything was saved (or the record deleted), so the caller refreshes its page."""
    def __init__(self,title,parent=None,width=640,scroll=True):
        super().__init__(parent)
        allow_maximize(self)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)   # exec() then frees it with its staged attachments; nothing reads it afterwards
        self.setWindowTitle(title)
        self.resize(width,650)
        self.layout=QVBoxLayout(self)
        self.layout.addWidget(label(title,'subheading'))
        body=QWidget()
        self.form=QFormLayout(body)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        if scroll:
            area=QScrollArea()
            area.setWidgetResizable(True)
            area.setWidget(body)
            self.layout.addWidget(area,1)
        else:
            self.form.setContentsMargins(0,0,0,0)
            self.layout.addWidget(body,1)
        self.buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setText(tr('Kaydet'))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr('Kapat'))
        self.buttons.accepted.connect(self.submit)
        self.buttons.rejected.connect(self.reject)
        # footer: a record's Sil (add_delete) and the time of the last save on the left, the buttons on the right
        self.saved_at=label('','muted'); self.saved_at.setObjectName('saved_at')
        self.footer=QHBoxLayout(); self.footer.addWidget(self.saved_at); self.footer.addStretch(); self.footer.addWidget(self.buttons)
        self.layout.addLayout(self.footer)
        self.on_save=lambda:None
        self.keep_open=True        # False: Save also closes the window
        self.state=lambda:form_state(self)   # what Save writes; compared with `saved` on closing
        self.saved=None            # the state when the window opened or was last saved
        self.saves=[0]             # how many times it was saved (a list, still readable after exec() has deleted the window)
        self.close_question=tr('Kaydedilmemiş değişiklikler var. Kapatmadan önce kaydedilsin mi?')
        self.confirm_close=self.ask_to_save   # callable; returning False keeps the window open on Close, Esc or the title-bar X
        self.save_shortcut=shortcut(self,'Ctrl+S',self.submit)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setToolTip(tr('Kaydet (Ctrl+S)'))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setToolTip(tr('Kapat (Esc)'))

    def exec(self):
        self.saved=self.state()
        saves=self.saves
        result=super().exec()
        return result or saves[0]>0

    def mark_saved(self):
        """After a save: closing now loses nothing, and the footer shows when it was saved."""
        self.saves[0]+=1
        self.saved=self.state()
        self.saved_at.setText('✓ '+tr('Kaydedildi: {time}',time=now().strftime('%H:%M')))

    def save(self):
        """Save what the window shows; False (after telling the user why) when it cannot be saved."""
        for view in self.findChildren(QAbstractItemView):   # a cell still being edited (an attachment's description, saved
            if view.state()==QAbstractItemView.State.EditingState:   # with Ctrl+S) reaches its item only when the editor closes
                for editor in view.viewport().findChildren(QWidget): view.itemDelegate().commitData.emit(editor)   # others are ignored
        try:
            self.on_save()
        except Exception as exc:
            QMessageBox.warning(self,tr('Kayıt yapılamadı'),str(exc))
            return False
        self.mark_saved()
        return True

    def submit(self):
        if self.save() and not self.keep_open:
            self.accept()

    def ask_to_save(self):
        """Closing with changes made since the last save: save them, drop them, or stay (False)."""
        if self.state()==self.saved:
            return True
        box=QMessageBox(QMessageBox.Icon.Question,tr('Kaydedilmemiş değişiklikler'),self.close_question,parent=self)
        keep=box.addButton(tr('Kaydet'),QMessageBox.ButtonRole.AcceptRole)
        drop=box.addButton(tr('Kaydetme'),QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(tr('Vazgeç'),QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.exec()
        if box.clickedButton() is drop:
            return True
        return box.clickedButton() is keep and self.save()

    def reject(self):
        if self.confirm_close is None or self.confirm_close():
            super().reject()


class Login(QDialog):
    def __init__(self,path,parent=None):
        super().__init__(parent)
        self.path=Path(path)
        self.vault=None
        self.create=not self.path.exists()
        self.setWindowTitle(tr('SyncWork — Güvenli Giriş'))
        self.setFixedWidth(470)
        layout=QVBoxLayout(self)
        layout.setContentsMargins(32,32,32,32)
        layout.setSpacing(18)
        layout.addWidget(logo_label('syncwork-logo.svg',190,'login_logo'))
        layout.addWidget(label(tr('İlk kullanım: parolanızı oluşturun.') if self.create else tr('Kayıtlarınızı açmak için parolanızı girin.'),'subheading'))
        self.password=QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText(tr('Parola • en az 6 karakter') if self.create else tr('Parola'))
        layout.addWidget(self.password)
        self.repeat=QLineEdit()
        self.repeat.setEchoMode(QLineEdit.EchoMode.Password)
        self.repeat.setPlaceholderText(tr('Parolayı tekrar girin'))
        if self.create:
            layout.addWidget(self.repeat)
            layout.addWidget(label(tr('Parolanızı güvenli bir yerde saklayın. Unutulan parola sıfırlanarak şifreli veriler açılamaz.'),'muted'))
        self.error=label('')
        layout.addWidget(self.error)
        self.go=button(tr('Oluştur ve Başla') if self.create else tr('Giriş Yap'),self.unlock,True)
        layout.addWidget(self.go)
        self.password.returnPressed.connect(self.unlock)
        self.repeat.returnPressed.connect(self.unlock)
        layout.addWidget(label(tr('Yerel kayıt • Şifreli SQLite • İnternet gerekmez'),'muted'))

    def unlock(self):
        try:
            if self.create and self.password.text()!=self.repeat.text():
                raise ValueError(tr('Parolalar eşleşmiyor.'))
            self.vault=Vault(self.path,self.password.text(),create=self.create)
            self.password.clear()
            self.repeat.clear()
            self.accept()
        except Exception as exc:
            self.error.setText(str(exc))
            self.go.setEnabled(False)
            QTimer.singleShot(1500,lambda:self.go.setEnabled(True))


class UpdateChecker(QObject):
    """Looks in the update folder for a newer SyncWork, in a thread because a network share can take seconds to answer:
    soon after sign-in, every CHECK_MINUTES and on demand (Settings). `changed` fires when a check ends: `version` is the
    newer version ('' when there is none), `remote` the folder's version, `error` why the folder could not be read."""
    changed=Signal()

    def __init__(self,parent,folder,automatic=True):
        super().__init__(parent)
        self.folder=folder   # the data folder, whose preferences.json holds the update folder
        self.version=self.remote=self.error=''
        self.job=None
        self.waiting=QTimer(self); self.waiting.setInterval(200); self.waiting.timeout.connect(self.finish)
        self.timer=QTimer(self); self.timer.setInterval(updater.CHECK_MINUTES*60000); self.timer.timeout.connect(self.check)
        if automatic and updater.supported():
            self.timer.start()
            QTimer.singleShot(5000,self,self.check)

    def check(self):
        if self.job: return
        folder=updater.source(self.folder)
        result={}
        def work():
            try:
                result['remote']=updater.read_version(folder) if folder else ''
            except Exception as exc:   # UpdateError's text is meant for the user
                result['error']=str(exc) if isinstance(exc,updater.UpdateError) else tr('Güncelleme kaynağı okunamadı.')
        self.job=(threading.Thread(target=work,daemon=True),result)
        self.job[0].start()
        self.waiting.start()
        self.changed.emit()

    def finish(self):
        thread,result=self.job
        if thread.is_alive(): return
        self.waiting.stop()
        self.job=None
        self.remote,self.error=result.get('remote',''),result.get('error','')
        self.version=self.remote if updater.supported() and updater.is_newer(self.remote) else ''
        self.changed.emit()

    def clear(self):
        """No update folder any more: forget the last result."""
        self.version=self.remote=self.error=''
        self.changed.emit()

    def stop(self):
        self.timer.stop()
        self.waiting.stop()


class MainWindow(QMainWindow):
    def __init__(self,service:Service,notifications=True):
        super().__init__()
        self.s=service
        self.notifications=notifications
        self.notified=set()
        self.page_index=0
        self.page_state={}       # (page, name) -> value of a filter, kept while the same page is rebuilt
        self.open_records=set()  # ('tasks'|'meetings', id) of records whose edit dialogs are open
        self.copied_tasks=[]    # ids of the tasks Kopyala / Ctrl+C put on the in-app clipboard
        self.show_active_projects=True   # the Projects page's "Show Active Projects" box: ticked at sign-in, kept across pages
        self.show_done_tasks=True        # its "Show Completed Tasks" box (the Tasks tab): ticked at sign-in, kept across pages
        self.view_maker=CadViewMaker(self)
        self.background_views=notifications   # make STEP view pictures in the background (not in tests)
        self.views_checked=False   # after sign-in every STEP file is checked once, so views of an earlier version are drawn again
        from .calendar_ui import CalendarController
        self.calendar_sync=CalendarController(self,automatic=notifications)
        self.global_search_text=''
        TABLE_SORT.clear()
        self.setWindowTitle('SyncWork')
        self.resize(1440,900)
        self.setMinimumSize(1080,720)
        root=QWidget()
        self.setCentralWidget(root)
        row=QHBoxLayout(root)
        row.setContentsMargins(0,0,0,0)
        row.setSpacing(0)
        sidebar=QFrame()
        sidebar.setObjectName('sidebar')
        sidebar.setFixedWidth(220)
        nav=QVBoxLayout(sidebar)
        nav.setContentsMargins(14,14,14,20)
        nav.addWidget(logo_label('syncwork-logo-dark.svg',150,'brand'))
        self.nav=[]
        for i,name in enumerate(PAGES):   # Settings comes right after People; Ctrl+L locks (no button)
            b=button(tr(name),lambda n=i:self.show_page(n))
            b.setObjectName('nav')
            b.setCheckable(True)
            nav.addWidget(b)
            self.nav.append(b)
        nav.addStretch()
        self.update_button=button('',self.update_program)   # "Update to <version>" above the calendar sync line, while the update source has a newer one
        self.update_button.setObjectName('update_button'); self.update_button.setCursor(Qt.CursorShape.PointingHandCursor); self.update_button.hide()
        nav.addWidget(self.update_button)
        from .calendar_ui import SyncStatus
        self.sync_status=SyncStatus(self.calendar_sync)   # calendar sync runs in the background and shows here
        nav.addWidget(self.sync_status)
        self.updates=UpdateChecker(self,self.s.vault.path.parent,automatic=notifications)
        self.updates.changed.connect(self.show_update)
        row.addWidget(sidebar)
        self.content=QVBoxLayout()
        self.content.setContentsMargins(28,24,28,20)
        self.content.setSpacing(16)
        row.addLayout(self.content,1)
        self.statusBar().showMessage(tr('Yerel şifreli kayıt  •  Saat dilimi: İstanbul'))
        self.show_page(0)
        self.shortcuts=[shortcut(self,'Ctrl+F',self.focus_search),shortcut(self,'Ctrl+N',self.new_record),shortcut(self,'F5',lambda:self.show_page(self.page_index)),shortcut(self,'Ctrl+L',self.lock),shortcut(self,'F1',self.show_manual)]
        self.timer=QTimer(self)
        self.timer.timeout.connect(self.check_deadlines)
        self.timer.start(30000)
        if notifications:
            QTimer.singleShot(800,self.startup)

    def run(self,action):
        try:
            return action()
        except Exception as exc:
            QMessageBox.warning(self,tr('İşlem tamamlanamadı'),str(exc))
            return None

    def focus_search(self):
        self.global_search.setFocus()
        self.global_search.selectAll()

    def new_record(self):
        actions={3:self.edit_project,4:self.edit_meeting,5:self.edit_person}
        actions.get(self.page_index,self.edit_task)()

    def global_search_popup(self):
        query=self.global_search.text().strip()
        if not query:
            self.focus_search()
            return
        popup=allow_maximize(QDialog(self))
        popup.setWindowTitle(tr('Genel Arama Sonuçları'))
        available=self.screen().availableGeometry()
        popup.resize(min(1150,available.width()-40),min(700,available.height()-60))
        layout=QVBoxLayout(popup)
        controls=QHBoxLayout()
        search=QLineEdit(query); search.setObjectName('global_search_query'); search.setClearButtonEnabled(True)
        search.setPlaceholderText(tr('Kelime veya cümle ara'))
        controls.addWidget(search,1)
        layout.addLayout(controls)
        summary=label('','muted'); layout.addWidget(summary)
        grid=table([tr('Kayıt türü'),tr('Başlık / Ad'),tr('Proje'),tr('Eşleşen alan'),tr('Eşleşen içerik')])
        grid.setObjectName('global_search_results')
        layout.addWidget(grid,1)
        def refresh():
            self.global_search_text=search.text()
            self.global_search.setText(search.text())
            results=self.s.search_all(search.text())
            fill_table(grid,[((r['kind'],r['id'],r.get('task_id'),r.get('meeting_id'),r.get('project_id'),r.get('note_id')),[tr(r['kind']),r['title'],r['project'],tr(r['field']),r['snippet']]) for r in results])
            summary.setText(tr('{count} kayıt bulundu. Açmak için satıra tıklayın veya yön tuşlarıyla seçip Enter’a basın.',count=len(results)) if results else tr('Eşleşen kayıt bulunamadı.'))
        def open_selected():
            target=selected(grid)
            if not target: return
            kind,ident,task_id,meeting_id,project_id,note_id=target
            if kind=='Ek dosya':
                action,ident=next((pair for pair in [(self.edit_task,task_id),(self.edit_meeting,meeting_id),(self.edit_project,project_id),(self.edit_note,note_id)] if pair[1]),(None,None))
                if action: self.run(lambda:action(ident))
            else:
                actions={'İş':self.edit_task,'Proje':self.edit_project,'Personel':self.edit_person,'Toplantı':self.edit_meeting,'Bilgi notu':self.edit_note}
                self.run(lambda:actions[kind](ident))
            refresh()
        controls.addWidget(button(tr('Ara'),refresh,True))
        search.returnPressed.connect(refresh)
        def clicked(*_):
            if not QApplication.keyboardModifiers()&(Qt.KeyboardModifier.ControlModifier|Qt.KeyboardModifier.ShiftModifier): open_selected()   # Ctrl/Shift + click only selects
        grid.cellClicked.connect(clicked)
        self.list_menu(grid,lambda target:[(tr('Aç'),open_selected)])
        enter=QShortcut(QKeySequence('Return'),grid)
        enter.setContext(Qt.ShortcutContext.WidgetShortcut)
        enter.activated.connect(open_selected)
        keypad=QShortcut(QKeySequence('Enter'),grid)
        keypad.setContext(Qt.ShortcutContext.WidgetShortcut)
        keypad.activated.connect(open_selected)
        popup.find_shortcut=shortcut(popup,'Ctrl+F',lambda:(search.setFocus(),search.selectAll()))
        popup.refresh_shortcut=shortcut(popup,'F5',refresh)
        layout.addWidget(button(tr('Kapat (Esc)'),popup.reject))
        refresh()
        popup.exec()

    def startup(self):
        if self.s.setting('legacy_checked','0')=='0':
            if LEGACY_PATH.exists():
                result=self.run(lambda:self.s.import_legacy(LEGACY_PATH))
                if result is not None:
                    self.s.set_setting('legacy_checked','1')
                    self.statusBar().showMessage(tr('Mevcut uygulamadan {meetings} toplantı ve {people} personel aktarıldı. Kaynak dosya korundu.',meetings=result['meetings'],people=result['people']))
                    self.show_page(self.page_index)
            else:
                self.s.set_setting('legacy_checked','1')
        if self.s.setting('startup_alert')=='1':
            self.check_deadlines(force=True)
        self.record_version()

    def record_version(self):
        """Keep the program version in the vault: a change (an update) is logged in the LOG and announced once."""
        previous=self.s.setting('program_version','')
        if previous==__version__: return
        if self.run(lambda:self.s.set_setting('program_version',__version__) or True) and previous and updater.is_newer(__version__,previous):
            self.notify(tr('SyncWork {version} sürümüne güncellendi.',version=__version__))

    def show_update(self):
        """The sidebar's update button and the Settings line after an update check."""
        version=self.updates.version
        self.update_button.setVisible(bool(version))
        if version:
            self.update_button.setText(tr('{version} Sürümüne Güncelle',version=version))
            self.update_button.setToolTip(tr('Güncelleme kaynağında SyncWork {version} var (yüklü sürüm {current}). Tıklayınca uygulama kapanır, güncellenir ve yeniden açılır.',version=version,current=__version__))
        status=self.findChild(QLabel,'update_status')
        if status: status.setText(self.update_text())

    def update_text(self):
        checker=self.updates
        if not updater.supported(): return tr('Bu kurulum kendini güncelleyemez; yeni sürümü elle kurun.')
        if not updater.source(checker.folder): return tr('Güncelleme klasörü veya linki girilmedi; güncellemeler denetlenmiyor.')
        if checker.job: return tr('Denetleniyor…')
        if checker.error: return checker.error
        if checker.version: return tr('Güncelleme var: {version}. Sol menünün altındaki düğmeyle güncelleyin.',version=checker.version)
        if checker.remote: return tr('SyncWork güncel (güncelleme kaynağındaki sürüm: {version}).',version=checker.remote)
        return ''

    def update_program(self):
        """Update to the newer version. The source install starts the update process, which waits for SyncWork to exit,
        copies the files and starts it again; the exe first gets the new exe (fetch_exe, with a progress window), then a
        hidden batch file swaps the files once SyncWork has exited (swap_exe)."""
        version=self.updates.version
        if not version: return
        answer=QMessageBox.question(self,tr('Programı Güncelle'),tr('SyncWork {version} sürümüne güncellenecek. Uygulama kapanır, güncelleme bitince yeniden açılır; verileriniz değişmez. Devam edilsin mi?',version=version))
        if answer!=QMessageBox.StandardButton.Yes: return
        source=updater.source(self.updates.folder)
        if updater.frozen():
            if not self.fetch_exe(source) or not self.run(lambda:updater.swap_exe() or True): return
        elif not self.run(lambda:updater.launch(source) or True): return
        self.stop_background()
        self.hide()
        QApplication.instance().exit(0)

    def fetch_exe(self,source):
        """The exe build: get the new SyncWork.exe next to the running one in a thread, with a progress window whose
        Vazgeç stops it. True when it is in place; a problem is shown, a cancel is quiet."""
        class Progress(QDialog):   # Esc and the title bar stop the copy; the window closes when the thread has ended
            def reject(self): stop()
            def closeEvent(self,event): event.ignore()
        dialog=Progress(self); dialog.setObjectName('update_download'); dialog.setWindowTitle(tr('Programı Güncelle'))
        dialog.setWindowFlag(Qt.WindowType.WindowCloseButtonHint,False)
        layout=QVBoxLayout(dialog)
        text=label(tr('Yeni sürüm alınıyor…')); text.setMinimumWidth(420); layout.addWidget(text)
        bar=QProgressBar(); bar.setRange(0,0); bar.setTextVisible(False); layout.addWidget(bar)
        state={'done':0,'total':0,'stop':False}
        result={}
        def stop():
            state['stop']=True
            text.setText(tr('Vazgeçiliyor…')); cancel.setEnabled(False)
        cancel=button(tr('Vazgeç'),stop)
        row=QHBoxLayout(); row.addStretch(); row.addWidget(cancel); layout.addLayout(row)
        def work():
            try:
                result['version']=updater.fetch_exe(source,progress=lambda done,total:state.update(done=done,total=total),cancelled=lambda:state['stop'])
            except updater.Cancelled:
                pass
            except updater.UpdateError as exc:
                result['error']=str(exc)
            except Exception as exc:
                result['error']=tr('Güncelleme tamamlanamadı: {error}',error=exc)
        thread=threading.Thread(target=work,daemon=True)
        def tick():
            if state['total'] and not state['stop']:
                bar.setRange(0,1000); bar.setValue(int(state['done']*1000/state['total']))
                text.setText(tr('Yeni sürüm alınıyor… {done} / {total}',done=format_size(state['done']),total=format_size(state['total'])))
            if not thread.is_alive(): dialog.done(QDialog.DialogCode.Accepted)
        poll=QTimer(dialog); poll.setInterval(100); poll.timeout.connect(tick)
        thread.start(); poll.start()
        dialog.exec()
        thread.join()
        if result.get('error'): QMessageBox.warning(self,tr('İşlem tamamlanamadı'),result['error'])
        return bool(result.get('version'))

    def stop_background(self):
        self.calendar_sync.stop()
        self.timer.stop()
        self.view_maker.stop()
        self.updates.stop()

    def lock(self):
        self.stop_background()
        self.hide()
        QApplication.instance().exit(42)

    def change_language(self,code):
        if code==language(): return
        self.run(lambda:save_language(self.s.vault.path.parent,code))
        apply_language(code)
        self.retranslate()

    def retranslate(self):
        for name,item in zip(PAGES,self.nav):
            item.setText(tr(name))
        self.statusBar().showMessage(tr('Yerel şifreli kayıt  •  Saat dilimi: İstanbul'))
        self.show_page(self.page_index)
        self.show_update()

    def closeEvent(self,event):
        self.stop_background()
        event.accept()
        QApplication.instance().exit(0)

    def clear(self):
        while self.content.count():
            item=self.content.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()

    def show_page(self,index):
        if index!=self.page_index:
            self.page_state.clear()   # filters are kept across refreshes of a page, not when going elsewhere
        self.page_index=index
        self.clear()
        for i,b in enumerate(self.nav):
            b.setChecked(i==index)
        self.sync_status.refresh()   # e.g. after the switch, a restore or a language change
        header=QWidget()
        line=QHBoxLayout(header)
        line.setContentsMargins(0,0,0,0)
        line.addWidget(label(tr(PAGES[index]),'heading'))
        line.addStretch()
        date_label=label(now().strftime('%d.%m.%Y')+tr('  •  Kişisel çalışma alanı'),'muted')
        date_label.setWordWrap(False)
        line.addWidget(date_label)
        self.content.addWidget(header)
        search_bar=QWidget()
        search_bar.setMaximumWidth(380)   # on wide screens the Search button must not stretch
        self.search_bar=search_bar
        search_layout=QHBoxLayout(search_bar); search_layout.setContentsMargins(0,0,0,0)
        self.global_search=QLineEdit(self.global_search_text)
        self.global_search.setObjectName('global_search')
        self.global_search.setPlaceholderText(tr('Genel arama… (Ctrl+F)'))
        self.global_search.setMinimumWidth(210)   # wide enough for the whole placeholder next to the clear button
        self.global_search.setMaximumWidth(260)
        self.global_search.setToolTip(tr('Tüm kayıtlarda kelime veya cümle ara (Ctrl+F)'))
        self.global_search.setClearButtonEnabled(True)
        self.global_search.textChanged.connect(lambda text:setattr(self,'global_search_text',text))
        self.global_search.returnPressed.connect(self.global_search_popup)
        search_layout.addWidget(self.global_search,1)
        search_layout.addWidget(button(tr('Ara'),self.global_search_popup,True))
        self.body=QWidget()
        self.body_layout=QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0,0,0,0)
        self.body_layout.setSpacing(14)
        self.content.addWidget(self.body,1)
        # each page puts the search bar in its button row (tools()), the Overview toolbar or the Settings tab row
        [self.dashboard,self.tasks_page,self.calendar_page,self.projects_page,self.meetings_page,self.people_page,self.settings_page][index]()
        self.prepare_cad_views()   # every save ends in a page rebuild, so newly added STEP files are picked up here
        if search_bar.parent() is None:
            self.content.insertWidget(1,search_bar,0,Qt.AlignmentFlag.AlignLeft)

    def prepare_cad_views(self):
        """Queue the STEP attachments whose view pictures have not been made yet; the first time after sign-in every
        STEP attachment, so the maker also draws again the views an earlier version drew (smaller or all steel blue)."""
        if not self.background_views: return
        rows=self.s.missing_cad_views() if self.views_checked else self.s.cad_attachments()
        self.views_checked=True
        for row in rows: self.view_maker.add(row['id'])

    def redraw_cad_views(self,ident):
        """Draw a STEP file's outdated views (smaller, or without the model's colours) again in the background; they replace the old ones."""
        if self.background_views: self.view_maker.add(ident)

    def keep(self,widget,name):
        """Keep a filter's value (search text, combo choice, calendar day) when the page is rebuilt after a save or F5."""
        key=(self.page_index,name)
        if isinstance(widget,QLineEdit):
            if key in self.page_state: widget.setText(self.page_state[key])
            widget.textChanged.connect(lambda text:self.page_state.__setitem__(key,text))
        elif isinstance(widget,QComboBox):
            if key in self.page_state and (index:=widget.findData(self.page_state[key]))>=0: widget.setCurrentIndex(index)
            widget.currentIndexChanged.connect(lambda *_:self.page_state.__setitem__(key,widget.currentData()))
        elif isinstance(widget,QCheckBox):
            if key in self.page_state: widget.setChecked(self.page_state[key])
            widget.toggled.connect(lambda value:self.page_state.__setitem__(key,value))
        elif isinstance(widget,QCalendarWidget):
            if key in self.page_state: widget.setSelectedDate(self.page_state[key])
            widget.selectionChanged.connect(lambda:self.page_state.__setitem__(key,widget.selectedDate()))
        return widget

    def already_open(self,key):
        """True, after telling the user, when a dialog further back is editing this record: saving that dialog
        later would write its older copy over the changes made here."""
        if key[1] is None or key not in self.open_records:
            return False
        QMessageBox.information(QApplication.activeModalWidget() or self,tr('Kayıt zaten açık'),tr('Bu kayıt arkadaki bir pencerede zaten açık. Değişiklikleri o pencerede yapın.'))
        return True

    def missing(self,data):
        """True, after telling the user, when the record to open no longer exists (deleted meanwhile)."""
        if data is not None:
            return False
        QMessageBox.information(QApplication.activeModalWidget() or self,tr('Kayıt bulunamadı'),tr('Bu kayıt silinmiş.'))
        self.show_page(self.page_index)
        return True

    @staticmethod
    def confirm_delete(parent,question):
        """Ask before deleting a record; No is the default answer."""
        answer=QMessageBox.question(parent,tr('Kaydı Sil'),question+'\n\n'+tr('Bu işlem geri alınamaz; kayıt yalnızca daha önce alınmış bir yedekten geri yüklenebilir.'),
                                    QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)
        return answer==QMessageBox.StandardButton.Yes

    def add_delete(self,dialog,question,action):
        """A Sil button in an edit dialog's footer (far left, away from Save and Close): asks first (`question` may be a
        callable), deletes, and closes the dialog."""
        def confirm():
            if not self.confirm_delete(dialog,question() if callable(question) else question): return
            try: action()
            except Exception as exc:
                QMessageBox.warning(dialog,tr('Silinemedi'),str(exc)); return
            dialog.accept()
        delete=button(tr('Sil'),confirm); delete.setObjectName('delete_record')
        delete.setStyleSheet('color: #c12d3e;')
        dialog.footer.insertWidget(0,delete)
        return delete

    def tools(self,layout,buttons,right=()):
        """The page's action buttons with the global search beside them, in one row; `right` widgets go at its far end."""
        row=QHBoxLayout()
        for text,callback in buttons:
            row.addWidget(button(text,callback,text.startswith('+')))
        row.addSpacing(12)
        row.addWidget(self.search_bar)
        row.addStretch()
        for widget in right: row.addWidget(widget)
        layout.addLayout(row)

    def task_scope(self,default=None):
        """Whose tasks a task list shows: all (None), the user's own ('mine'), or the ones the user follows up on
        ('others': someone else is responsible); starts at `default`, kept while the page is rebuilt. `scoped(combo)`
        turns its choice into `Service.tasks()` arguments."""
        scope=combo([(tr('Tüm İşler'),None),(tr('Benim İşlerimi Göster'),'mine'),(tr('Takip Ettiğim İşler'),'others')],default); scope.setObjectName('task_scope')
        scope.setToolTip(tr('Benim İşlerimi Göster: sorumlusu olmayan işler ile Ayarlar → Kullanıcı’da kendiniz olarak seçtiğiniz kişinin işleri\nTakip Ettiğim İşler: sorumlusu başka biri olan işler'))
        return self.keep(scope,'scope')

    def project_combo(self,value=None,all_label=None):
        return combo([(all_label or tr('Genel / Projesiz'),None)]+[(r['name']+(' ('+tr('Pasif')+')' if not r['active'] else ''),r['id']) for r in self.s.rows('SELECT * FROM projects ORDER BY name')],value)

    def project_checks(self,values=()):
        """Dropdown with a check box per project, for records that can belong to several projects."""
        return CheckCombo([(r['name']+(' ('+tr('Pasif')+')' if not r['active'] else ''),r['id']) for r in self.s.rows('SELECT * FROM projects ORDER BY name')],
                          list(values or []),tr('Genel / Projesiz'))

    def person_combo(self,value=None):
        return combo([(tr('Personel seçin'),None)]+[(r['name']+(' ('+tr('Pasif')+')' if not r['active'] else ''),r['id']) for r in self.s.rows('SELECT * FROM people WHERE active=1 OR id=? ORDER BY name',(value,))],value)

    def task_headers(self):
        """Columns of the task lists (the Tasks page, a project's tasks); task_rows() fills them in this order."""
        return [tr('Durum'),tr('% İlerleme'),tr('Öncelik'),tr('Proje'),tr('İş'),tr('Disiplin'),tr('Sorumlu'),tr('Son Tarih'),tr('Açılış'),tr('Kapanış')]

    @staticmethod
    def progress_cell(task):
        """How far a task is done, as listed: a done task is at 100 %, the others show the value typed (— when none)."""
        value=100 if task['status']=='Tamamlandı' else int(task.get('progress') or 0)
        return Cell(percent(value),value) if value else '—'

    def task_rows(self,items):
        moment=stamp(); me=self.s.me()   # the user's name (Settings) on their own tasks
        return [(t['id'],[tr('Gecikti') if t['status']!='Tamamlandı' and t['due_at'] and t['due_at']<=moment else tr(t['status']),self.progress_cell(t),tr(t['priority']),
                          t['project_name'] or tr('Genel'),t['title'],tr(t['area']) if t['area'] else '—',t['person_name'] or me,
                          date_text(t['due_at']),date_text(t['created_at']),date_text(t['completed_at'])]) for t in items]

    def open_tasks(self,**filters):
        """Show the Tasks page with filters set (search, project, person, mode, scope), e.g. from an Overview card. It
        shows everyone's tasks unless `scope` says otherwise: the cards count them all, and a person's tasks are not the
        user's own."""
        filters.setdefault('scope',None)
        self.show_page(1)   # clears the filters of the page we come from
        self.page_state.update({(1,name):value for name,value in filters.items()})
        self.show_page(1)

    def open_event(self,item):
        """Open a calendar or agenda row: ('task'|'meeting', id)."""
        if item: self.edit_task(item[1]) if item[0]=='task' else self.edit_meeting(item[1])

    def dashboard(self):
        tasks=self.s.tasks()
        moment=stamp(); today=now().date()
        open_tasks=[t for t in tasks if t['status']!='Tamamlandı']
        overdue=[t for t in open_tasks if t['due_at'] and t['due_at']<=moment]
        # top: the counters open the Tasks page filtered
        summary=QHBoxLayout()
        for title,value,color,action,tip in [
                (tr('Açık İşler'),len(open_tasks),'#008b80',lambda:self.open_tasks(mode='Açık'),tr('İşlerim ekranında göster')),
                (tr('Bugün Son Gün'),sum((t['due_at'] or '')[:10]==moment[:10] for t in open_tasks),'#bd7800',lambda:self.open_tasks(mode='Bugün Son Gün'),tr('İşlerim ekranında göster')),
                (tr('Geciken'),len(overdue),'#bf2b3c',lambda:self.open_tasks(mode='Geciken'),tr('İşlerim ekranında göster'))]:
            card=ClickCard(action); card.setObjectName('card'); card.setToolTip(tip)
            box=QVBoxLayout(card)
            box.addWidget(label(title,'muted'))
            number=label(str(value)); number.setStyleSheet(f'font-size:34px;font-weight:700;color:{color}')
            box.addWidget(number)
            summary.addWidget(card)
        self.body_layout.addLayout(summary)
        if overdue:
            self.body_layout.addWidget(label(tr('{count} açık işin son tarihi geçti. İşlerim ekranından durumunu güncelleyebilirsiniz.',count=len(overdue)),'alert'))
        new_records=[(tr('+ Yeni İş'),lambda:self.edit_task()),(tr('+ Toplantı'),lambda:self.edit_meeting())]
        def panel(title,grid,rows,empty,opener,count=True):
            """A titled list (with the number of rows unless `count` is False); a short note instead of an empty table."""
            widget=QWidget(); layout=QVBoxLayout(widget); layout.setContentsMargins(0,4,0,0)
            layout.addWidget(label(title+(f' ({len(rows)})' if rows and count else ''),'subheading'))
            if rows:
                fill_table(grid,rows)
                grid.cellDoubleClicked.connect(lambda *_:opener(selected(grid)))
                self.list_menu(grid,self.event_menu,new_records,self.events_menu)
                layout.addWidget(grid,1)
            else:
                grid.deleteLater()
                layout.addWidget(label(empty,'muted')); layout.addStretch()
            return widget
        # left: what happens today and in the rest of this week
        left=QWidget(); box=QVBoxLayout(left); box.setContentsMargins(0,0,0,0)
        toolbar=QHBoxLayout()
        toolbar.addWidget(button(tr('+ Yeni İş'),lambda:self.edit_task(),True))
        toolbar.addWidget(button(tr('Tüm İşler'),lambda:self.show_page(1)))
        toolbar.addWidget(self.search_bar)
        toolbar.addStretch()
        box.addLayout(toolbar)
        panels=QSplitter(Qt.Orientation.Vertical); panels.setChildrenCollapsible(False)
        today_rows=[((kind,ident),[time or '—',tr(typ),text]) for _,time,typ,text,kind,ident in self.s.agenda(today)]
        week_rows=[((kind,ident),[Cell(QLocale().toString(QDate.fromString(day,'yyyy-MM-dd'),'ddd dd.MM.yyyy'),day),time or '—',tr(typ),text])
                   for day,time,typ,text,kind,ident in self.s.agenda(today+timedelta(days=1),6-today.weekday())]   # tomorrow to Sunday
        panels.addWidget(panel(tr('Bugünün Akışı'),table([tr('Saat'),tr('Tür'),tr('İş / Toplantı')]),today_rows,
                               tr('Bugün için planlanmış iş, son tarih, takip veya toplantı yok.'),self.open_event))
        panels.addWidget(panel(tr('Bu Hafta'),table([tr('Gün'),tr('Saat'),tr('Tür'),tr('İş / Toplantı')]),week_rows,
                               tr('Bu haftanın kalan günlerinde kayıt yok.'),self.open_event,count=False))   # the title alone
        panels.setSizes([110+42*min(len(rows),8) for rows in (today_rows,week_rows)])   # room in proportion to the rows
        box.addWidget(panels,1)
        # right: today's focus suggestions and what others owe you
        right=QFrame(); right.setObjectName('card'); rec=QVBoxLayout(right)
        rec.addWidget(label(tr('Bugün Odaklan'),'subheading'))
        recommendations=self.s.recommendations()
        if not recommendations:
            rec.addWidget(label(tr('Henüz açık iş yok. Yeni bir iş ekleyerek başlayın.'),'muted'))
        for task in recommendations:
            reason=tr('Sabitlediğiniz iş') if task['pinned'] else tr('Son tarih geçti') if task['due_at'] and task['due_at']<=moment else tr('Takip zamanı') if task['followup_at'] and task['followup_at']<=moment else tr('Yüksek öncelik') if task['priority']=='Yüksek' else tr('Yaklaşan iş')
            title=task['title'] if len(task['title'])<=35 else task['title'][:32]+'…'
            project_name=task['project_name'] or tr('Genel / Projesiz')
            project_line='\n'.join(fill('('+name+')',width=36) for name in project_name.splitlines())
            action=button(title+'\n'+project_line+'\n'+reason,lambda ident=task['id']:self.edit_task(ident))
            action.setToolTip(task['title']+'\n('+project_name+')')
            rec.addWidget(action)
        rec.addSpacing(10)
        waiting=self.s.waiting_on_others()
        rec.addWidget(label(tr('Başkalarından Beklediklerim'),'subheading'))
        if waiting:
            people=table([tr('Sorumlu'),tr('Açık'),tr('Geciken')]); people.setObjectName('waiting_on_others')
            fill_table(people,[(w['person_id'],[w['name'],w['count'],w['overdue']]) for w in waiting])
            titles={w['person_id']:w['titles'] for w in waiting}
            for row in range(people.rowCount()):   # the person's tasks, whatever the sort order
                item=people.item(row,0); item.setToolTip('\n'.join(titles.get(item.data(Qt.ItemDataRole.UserRole),[])))
            people.setMinimumHeight(140)
            people.cellDoubleClicked.connect(lambda *_:selected(people) and self.open_tasks(person=selected(people),mode=KINDS[1]))
            self.list_menu(people,lambda pid:[(tr('İşlerini Göster'),lambda:self.open_tasks(person=pid,mode=KINDS[1])),(tr('Kişiyi Düzenle'),lambda:self.edit_person(pid)),
                                              (tr('E-posta Gönder…'),lambda:self.mail('people',[pid]))])
            rec.addWidget(people,1)
        else:
            rec.addWidget(label(tr('Takip ettiğiniz açık iş yok.'),'muted'))
        rec.addStretch()
        side=QScrollArea(); side.setWidgetResizable(True); side.setWidget(right); side.setFrameShape(QFrame.Shape.NoFrame)
        side.setMinimumWidth(300); side.setMaximumWidth(400)
        split=QSplitter(); split.addWidget(left); split.addWidget(side); split.setSizes([820,360])
        self.body_layout.addWidget(split,1)

    def tasks_page(self):
        filters=QHBoxLayout()
        search=QLineEdit(); search.setPlaceholderText(tr('İş, proje, sorumlu veya açıklama ara'))
        project=self.project_combo(all_label=tr('Tüm projeler'))
        person=combo([(tr('Tüm sorumlular'),None)]+[(p['name'],p['id']) for p in self.s.rows('SELECT * FROM people ORDER BY name')])
        mode=choice(['Tümü','Açık','Bugün Son Gün','Geciken',*KINDS,'Tamamlanan'],'Açık')   # open tasks by default
        area=combo([(tr('Tüm disiplinler'),None)]+[(tr(a),a) for a in AREAS])
        scope=self.task_scope('mine')   # the user's own tasks by default
        for widget,name in [(search,'search'),(project,'project'),(person,'person'),(area,'area'),(mode,'mode')]:
            filters.addWidget(self.keep(widget,name))
        self.body_layout.addLayout(filters)
        grid=table(self.task_headers())
        def refresh():
            fill_table(grid,self.task_rows(self.s.tasks(search.text(),project.currentData(),person.currentData(),mode.currentData(),area.currentData(),**scoped(scope))))
        for widget in [project,person,area,mode,scope]: widget.currentIndexChanged.connect(refresh)
        search.textChanged.connect(refresh)
        self.tools(self.body_layout,[(tr('+ Yeni İş'),lambda:self.edit_task()),(tr('Düzenle'),lambda:self.edit_selected_task(grid)),(tr('Tamamlandı'),lambda:self.complete_task(grid)),(tr('Sabitle / Kaldır'),lambda:self.pin_task(grid))],right=[scope])
        self.body_layout.addWidget(grid,1)
        grid.cellDoubleClicked.connect(lambda *_:self.edit_selected_task(grid))
        self.task_menu(grid)
        refresh()

    def task_menu(self,grid):
        """Right-click menu on a task list (open, status, priority, pin, copy, paste, delete), plus Ctrl+C / Ctrl+V; with
        several rows selected (Ctrl or Shift + click) it acts on all of them."""
        def show(point):
            menu=self.build_task_menu(grid,point)
            if menu is not None:
                menu.exec(grid.viewport().mapToGlobal(point))
                menu.deleteLater()
        grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        grid.customContextMenuRequested.connect(show)
        for keys,action in [(QKeySequence.StandardKey.Copy,lambda:self.copy_tasks(selected_all(grid))),(QKeySequence.StandardKey.Paste,self.paste_tasks)]:
            key=QShortcut(QKeySequence(keys),grid); key.setContext(Qt.ShortcutContext.WidgetShortcut); key.activated.connect(action)

    def build_task_menu(self,grid,point):
        """The menu for the task row at `point` (viewport coordinates), or for every selected row when it is one of
        them; outside the rows only Paste, if a task was copied."""
        cell=grid.itemAt(point)
        if cell is not None: pick_row(grid,cell.row())
        tasks=[t for t in (self.s.get('tasks',ident) for ident in (selected_all(grid) if cell is not None else [])) if t]
        if not tasks and not self.copied_tasks: return None
        idents=[t['id'] for t in tasks]
        menu=QMenu(self)   # not the table: the chosen action rebuilds the page, table included
        later=lambda action:(lambda:QTimer.singleShot(0,self,action))   # run once the menu has closed
        if len(tasks)>1:
            menu.addAction(tr('{count} iş seçili',count=len(tasks))).setEnabled(False)
            menu.addSeparator()
        elif tasks:
            menu.addAction(tr('Aç / Düzenle'),later(lambda:self.edit_task(idents[0])))
        if tasks:
            for caption,field,values in [(tr('Durum'),'status',STATUSES),(tr('Öncelik'),'priority',list(reversed(PRIORITIES))),(tr('Disiplin'),'area',AREAS)]:
                submenu=menu.addMenu(caption)
                for value in values:
                    action=submenu.addAction(tr(value),later(lambda field=field,value=value:self.update_tasks(idents,**{field:value})))
                    action.setCheckable(True); action.setChecked(all(t[field]==value for t in tasks))
            pinned=all(t['pinned'] for t in tasks)
            pin=menu.addAction(tr('Bugün Odaklan bölümüne sabitle'),later(lambda:self.update_tasks(idents,pinned=not pinned)))
            pin.setCheckable(True); pin.setChecked(pinned)
            menu.addAction(tr('E-posta ile Gönder…'),later(lambda:self.mail('tasks',idents)))
            menu.addSeparator()
            copy=menu.addAction(tr('Kopyala'),later(lambda:self.copy_tasks(idents)))
            copy.setShortcut(QKeySequence(QKeySequence.StandardKey.Copy))   # shown in the menu; the list's own shortcut does the work
        paste=menu.addAction(tr('Yapıştır'),later(self.paste_tasks))
        paste.setShortcut(QKeySequence(QKeySequence.StandardKey.Paste))
        paste.setEnabled(bool(self.copied_tasks))
        if tasks:
            menu.addSeparator()
            menu.addAction(tr('Sil…'),later(lambda:self.delete_tasks(idents)))
        return menu

    def notify(self,text):
        """A short message in the status bar; the usual one comes back afterwards."""
        self.statusBar().showMessage(text,6000)
        QTimer.singleShot(6100,self,lambda:self.statusBar().currentMessage() or self.statusBar().showMessage(tr('Yerel şifreli kayıt  •  Saat dilimi: İstanbul')))

    def copy_tasks(self,idents):
        tasks=[t for t in (self.s.get('tasks',ident) for ident in idents) if t]
        if not tasks: return
        self.copied_tasks=[t['id'] for t in tasks]
        self.notify(tr('“{title}” kopyalandı. Yapıştırmak için listede sağ tıklayıp Yapıştır’ı seçin veya Ctrl+V’ye basın.',title=tasks[0]['title']) if len(tasks)==1 else
                    tr('{count} iş kopyalandı. Yapıştırmak için listede sağ tıklayıp Yapıştır’ı seçin veya Ctrl+V’ye basın.',count=len(tasks)))

    def paste_tasks(self):
        """A fresh copy of every copied task that still exists, all in one save."""
        idents=[ident for ident in self.copied_tasks if self.s.get('tasks',ident)]
        if not idents: return
        made=self.run(lambda:busy(lambda:self.s.each(self.s.copy_task,idents)))
        if made:
            self.show_page(self.page_index)
            self.notify(tr('Kopya oluşturuldu: “{title}”',title=self.s.get('tasks',made[0])['title']) if len(made)==1 else tr('{count} işin kopyası oluşturuldu.',count=len(made)))

    def list_menu(self,grid,entries,blank=(),many=None):
        """Right-click menu for a list: `entries(ident)` gives [(text, action) or None for a line] for the row under the
        mouse; `blank` (a list or a function giving one) is for the empty space below the rows. With several rows
        selected (Ctrl or Shift + click) and the mouse on one of them, `many(idents)` gives the entries for all of them;
        without `many`, or when it gives none, the row under the mouse is selected alone and gets its own menu. Actions
        run once the menu has closed, because most of them rebuild the page and the list with it."""
        def build(point):
            cell=grid.itemAt(point); items=None; count=0
            if cell is not None:
                pick_row(grid,cell.row())
                idents=selected_all(grid)
                if len(idents)>1 and many:
                    items=many(idents); count=len(idents)
                if not items:
                    pick_row(grid,cell.row(),alone=True); count=0
                    ident=selected(grid)
                    items=entries(ident) if ident is not None else []
            else:
                items=blank() if callable(blank) else list(blank)
            if not items: return None
            menu=QMenu(grid.window())
            if count:
                menu.addAction(tr('{count} kayıt seçili',count=count)).setEnabled(False)
                menu.addSeparator()
            for item in items:
                if item is None: menu.addSeparator()
                else: menu.addAction(item[0],lambda action=item[1]:QTimer.singleShot(0,self,action))
            return menu
        def show(point):
            menu=build(point)
            if menu is not None:
                menu.exec(grid.viewport().mapToGlobal(point))
                menu.deleteLater()
        grid.build_menu=build   # tests trigger the built menu's actions instead of showing it
        grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        grid.customContextMenuRequested.connect(show)

    def event_menu(self,item):
        """A calendar or agenda row: ('task'|'meeting', id)."""
        kind,ident=item
        if kind=='task':
            return [(tr('Aç / Düzenle'),lambda:self.edit_task(ident)),(tr('Tamamlandı olarak işaretle'),lambda:self.update_task(ident,status='Tamamlandı')),
                    (tr('E-posta ile Gönder…'),lambda:self.mail('tasks',[ident]))]
        return [(tr('Aç / Düzenle'),lambda:self.edit_meeting(ident)),(tr('E-posta ile Gönder…'),lambda:self.mail('meetings',[ident]))]

    def events_menu(self,items,after=None):
        """Several selected calendar or agenda rows (or tasks, as ('task', id)): the tasks among them can be marked done together."""
        tasks=list(dict.fromkeys(ident for kind,ident in items if kind=='task'))
        return [(tr('Seçilen işleri tamamlandı olarak işaretle'),lambda:(self.update_tasks(tasks,status='Tamamlandı'),after and after()))] if tasks else []

    def delete_entries(self,table,idents,after=None):
        """Several selected meetings or info notes: delete them all, after asking once."""
        return [(tr('Seçilenleri Sil…'),lambda:(self.ask_delete(table,idents),after and after()))]

    def active_entries(self,table,idents):
        """Several selected projects or people: make them all inactive, or active again."""
        return [(tr('Seçilenleri Pasife Al'),lambda:self.set_active(table,idents,False)),(tr('Seçilenleri Aktif Yap'),lambda:self.set_active(table,idents,True))]

    def meeting_menu(self,ident):
        return [(tr('Aç / Düzenle'),lambda:self.edit_meeting(ident)),(tr('E-posta ile Gönder…'),lambda:self.mail('meetings',[ident])),
                None,(tr('Sil…'),lambda:self.ask_delete('meetings',ident))]

    def note_menu(self,ident,after=None):
        """An info note; `after` refreshes a list outside the page (the meeting window's)."""
        done=lambda action:(lambda:(action(),after and after()))
        return [(tr('Aç / Düzenle'),done(lambda:self.edit_note(ident))),
                (tr('Bana İş Oluştur'),done(lambda:self.note_to_task(ident,KINDS[0]))),
                (tr('Takip İşi Oluştur'),done(lambda:self.note_to_task(ident,KINDS[1]))),
                (tr('E-posta ile Gönder…'),lambda:self.mail('notes',[ident])),
                None,(tr('Sil…'),done(lambda:self.ask_delete('notes',ident)))]

    def ask_delete(self,table,idents):
        """Delete one meeting or info note (an id) or several (a list) from a list, after asking once."""
        rows=[r for r in (self.s.get(table,ident) for ident in (idents if isinstance(idents,(list,tuple)) else [idents])) if r]
        if not rows: return
        if len(rows)>1:
            question=tr('Seçilen {count} toplantı ve ekleri silinsin mi? Bilgi notları ve bağlantılı işler silinmez; yalnızca toplantılarla bağlantıları kaldırılır.',count=len(rows)) \
                if table=='meetings' else tr('Seçilen {count} bilgi notu ve ekleri silinsin mi? Notlardan oluşturulan işler silinmez.',count=len(rows))
        else:
            question=tr('“{title}” toplantısı ve ekleri silinsin mi? Bilgi notları ve bağlantılı işler silinmez; yalnızca toplantıyla bağlantıları kaldırılır.',title=rows[0]['title']) \
                if table=='meetings' else tr('Bu bilgi notu ve ekleri silinsin mi? Nottan oluşturulan iş silinmez.')
        action=self.s.delete_meeting if table=='meetings' else self.s.delete_note
        if self.confirm_delete(QApplication.activeModalWidget() or self,question) and self.run(lambda:self.s.each(action,[r['id'] for r in rows])) is not None:
            self.show_page(self.page_index)

    def toggle_active(self,table,ident):
        """Make a project or person inactive (or active again); they are never deleted."""
        data=self.s.get(table,ident)
        if not data: return
        data['active']=not data['active']
        save=self.s.save_project if table=='projects' else self.s.save_person
        if self.run(lambda:save(data,ident) or True):
            self.show_page(self.page_index)

    def set_active(self,table,idents,active):
        """Make several projects or people inactive (or active again) at once."""
        save=self.s.save_project if table=='projects' else self.s.save_person
        def change(ident):
            data=self.s.get(table,ident)
            if data and bool(data['active'])!=active:
                data['active']=active; save(data,ident)
        if self.run(lambda:self.s.each(change,idents)) is not None:
            self.show_page(self.page_index)

    def active_label(self,table,ident):
        data=self.s.get(table,ident)
        return tr('Pasife Al') if data and data['active'] else tr('Aktif Yap')

    def update_task(self,ident,**changes):
        self.update_tasks([ident],**changes)

    def update_tasks(self,idents,**changes):
        """The same change on one or more tasks, all in one save."""
        if any(self.already_open(('tasks',ident)) for ident in idents): return   # its open window would save its older copy over this
        if self.run(lambda:self.s.each(lambda ident:self.s.save_task(dict(changes),ident),idents)) is not None:
            self.show_page(self.page_index)

    def delete_tasks(self,idents):
        tasks=[t for t in (self.s.get('tasks',ident) for ident in idents) if t]
        if not tasks: return
        question=tr('“{title}” işi ve ekleri silinsin mi?',title=tasks[0]['title']) if len(tasks)==1 else tr('Seçilen {count} iş ve ekleri silinsin mi?',count=len(tasks))
        if self.confirm_delete(self,question) and self.run(lambda:self.s.each(self.s.delete_task,[t['id'] for t in tasks])) is not None:
            self.show_page(self.page_index)

    def edit_selected_task(self,grid):
        if selected(grid): self.edit_task(selected(grid))

    def complete_task(self,grid):
        """The Tamamlandı button: every selected task is done."""
        idents=selected_all(grid)
        if idents: self.update_tasks(idents,status='Tamamlandı')

    def pin_task(self,grid):
        """The Sabitle / Kaldır button: the selected tasks are unpinned when all of them are pinned, else all pinned."""
        tasks=[t for t in (self.s.get('tasks',ident) for ident in selected_all(grid)) if t]
        if tasks: self.update_tasks([t['id'] for t in tasks],pinned=not all(t['pinned'] for t in tasks))

    def edit_task(self,ident=None,defaults=None):
        if self.already_open(('tasks',ident)): return
        task=self.s.get('tasks',ident) if ident else (defaults or {})
        if self.missing(task): return
        dialog=Form(tr('İşi Düzenle') if ident else tr('Yeni İş'),self,1180,scroll=False)
        available=self.screen().availableGeometry()
        if available.width()<1050 or available.height()<750:
            dialog.setStyleSheet('QWidget { font-size: 11px; } QPushButton, QLineEdit, QComboBox, QDateTimeEdit { padding: 5px; }')
        dialog.resize(min(1180,available.width()-40),min(760,available.height()-60))
        title=QLineEdit(task.get('title',''))
        title.setObjectName('task_title')
        project=ProjectPicker(self.s,task.get('project_ids') or ([task['project_id']] if task.get('project_id') else []))
        project.setMaximumHeight(120)
        kind=choice(KINDS,task.get('kind',KINDS[0]))
        area=combo([(tr('Seçilmedi'),'')]+[(tr(a),a) for a in AREAS],task.get('area') or '')
        area.setObjectName('task_area')
        person=self.person_combo(task.get('person_id'))
        person.setEnabled(kind.currentData()==KINDS[1])
        kind.currentIndexChanged.connect(lambda:person.setEnabled(kind.currentData()==KINDS[1]))
        status=choice(STATUSES,task.get('status',STATUSES[0]))
        # how far the task is done; typed while it is In progress, kept (greyed out) for the other statuses
        progress=QSpinBox(); progress.setObjectName('task_progress'); progress.setRange(0,100); progress.setSingleStep(5)
        progress.setPrefix('%') if language()=='tr' else progress.setSuffix('%')
        progress.setValue(int(task.get('progress') or 0))
        progress.setMinimumHeight(status.sizeHint().height())   # as tall as the other fields; the style sheet would break its arrows
        def progress_state():
            active=status.currentData()=='Devam ediyor'
            progress.setEnabled(active)
            progress.setToolTip(tr('İşin yüzde kaçının tamamlandığı (0–100).') if active else tr('Durum “Devam ediyor” olduğunda girilebilir.'))
        status.currentIndexChanged.connect(progress_state)
        progress_state()
        priority=choice(PRIORITIES,task.get('priority','Normal'))
        due=OptionalDate(task.get('due_at'))
        planned=OptionalDate(task.get('planned_at'))
        follow=OptionalDate(task.get('followup_at'))
        description=textedit(task.get('description',''))
        resolution=textedit(task.get('resolution',''))
        resolution.setObjectName('task_resolution')
        pinned=QCheckBox(tr('Bugün Odaklan bölümüne sabitle')); pinned.setChecked(bool(task.get('pinned')))
        dialog.form.addRow(tr('İş başlığı'),title)
        columns=QWidget(); columns_layout=QHBoxLayout(columns)
        columns_layout.setContentsMargins(0,0,0,0)
        columns_layout.setSpacing(18)
        left=QWidget(); left_layout=QFormLayout(left)
        left_layout.setFormAlignment(Qt.AlignmentFlag.AlignTop)   # spare height stays below the fields
        left_layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft|Qt.AlignmentFlag.AlignVCenter)
        left_layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
        left_layout.setContentsMargins(0,0,0,0)
        left_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        for name,widget in [(tr('Projeler'),project),(tr('Disiplin'),area),(tr('İş türü'),kind),(tr('Sorumlu personel'),person),(tr('Durum'),status),(tr('% İlerleme'),progress),(tr('Öncelik'),priority),(tr('Son tamamlanma'),due),(tr('Çalışma planı'),planned),(tr('Takip zamanı'),follow),('',pinned)]:
            left_layout.addRow(name,widget)
        right=QWidget(); right_layout=QVBoxLayout(right)
        right_layout.setContentsMargins(0,0,0,0)
        right_layout.addWidget(label(tr('Açıklama'),'subheading'))
        description.setMinimumHeight(90)
        right_layout.addWidget(description,1)
        right_layout.addWidget(label(tr('Çözüm'),'subheading'))
        resolution.setMinimumHeight(70)
        right_layout.addWidget(resolution,1)
        def resolution_state():
            active=status.currentData() in ('Devam ediyor','Tamamlandı')
            resolution.setEnabled(active)   # for other statuses the text is kept, only greyed out
            resolution.setPlaceholderText(tr('İşin nasıl ilerlediğini, tamamlandığını veya çözüldüğünü yazın.') if active else tr('Durum “Devam ediyor” veya “Tamamlandı” olduğunda yazılabilir.'))
        status.currentIndexChanged.connect(resolution_state)
        resolution_state()
        files=AttachmentPanel(self.s,self.s.attachments(task=ident) if ident else [])
        files.gallery.setMinimumHeight(110)
        right_layout.addWidget(label(tr('Ekler'),'subheading'))
        right_layout.addWidget(files,2)
        left_column=QWidget(); left_stack=QVBoxLayout(left_column); left_stack.setContentsMargins(0,0,0,0)
        left_stack.addWidget(left); left_stack.addStretch(1)   # the fields stay together at the top; spare height goes below
        left_column.setObjectName('task_fields')
        left_column.setMaximumWidth(TASK_FIELDS_WIDTH)   # a larger (maximized) window gives the extra width to the right side
        columns_layout.addWidget(left_column,1)
        columns_layout.addWidget(right,1)
        dialog.form.addRow(columns)
        if task.get('meeting_id'):
            meeting=self.s.get('meetings',task['meeting_id'])
            if meeting:
                source=button(tr('Kaynak Toplantıyı Aç'),lambda:self.edit_meeting(meeting['id']))
                source.setToolTip(meeting['title'])
                left_layout.addRow(tr('Kaynak toplantı'),source)
        task_id=[ident]   # a new task has one once it is first saved; the window stays open
        def save():
            data=dict(title=title.text(),project_ids=project.value(),kind=kind.currentData(),area=area.currentData(),person_id=person.currentData(),status=status.currentData(),progress=progress.value(),priority=priority.currentData(),due_at=due.value(),planned_at=planned.value(),followup_at=follow.value(),description=description.toPlainText(),resolution=resolution.toPlainText(),pinned=pinned.isChecked())
            if not task_id[0]:   # a saved task keeps its current links (the meeting may have been deleted meanwhile)
                for field in ['meeting_id','note_id']:
                    if field in task: data[field]=task[field]
            task_id[0]=self.s.save_task(data,task_id[0],attachments=files.value())
            self.open_records.add(('tasks',task_id[0]))
            files.items=self.s.attachments(task=task_id[0]); files.refresh(0)   # saved now; the next Save must not add them again
            delete.show()
        dialog.on_save=save
        self.mail_button(dialog,'tasks',task_id)
        delete=self.add_delete(dialog,lambda:tr('“{title}” işi ve ekleri silinsin mi?',title=title.text()),lambda:self.s.delete_task(task_id[0]))
        delete.setVisible(bool(ident))   # a new task gets it once it is saved
        if ident: self.open_records.add(('tasks',ident))
        try: changed=dialog.exec()
        finally: self.open_records.discard(('tasks',task_id[0]))
        if changed: self.show_page(self.page_index)

    def calendar_page(self):
        # new records start on the selected day: a task planned for 09:00, a meeting on that date
        self.tools(self.body_layout,[(tr('+ Yeni İş'),lambda:self.edit_task(defaults={'planned_at':cal.selectedDate().toString('yyyy-MM-dd')+'T09:00'})),
                                     (tr('+ Toplantı'),lambda:self.edit_meeting(date=cal.selectedDate().toString('yyyy-MM-dd')))])
        split=QSplitter()
        cal=QCalendarWidget(); cal.setGridVisible(True); cal.setFirstDayOfWeek(Qt.DayOfWeek.Monday)
        cal.setSelectedDate(QDate(now().year,now().month,now().day))
        self.keep(cal,'day')
        cal.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        MonthOnly(cal)   # the other months' days in the corners: grey, and clicking them does nothing
        right=QWidget(); layout=QVBoxLayout(right)
        title=label('','subheading'); layout.addWidget(title)
        events=table([tr('Saat'),tr('Tür'),tr('İş / Toplantı')])
        layout.addWidget(events)
        layout.addWidget(label(tr('Takvimde renkli günlerde kayıt vardır. Bir günü seçerek çalışma planlarını, son tarihleri, takipleri ve toplantıları görebilirsiniz.'),'muted'))
        def refresh():
            day=cal.selectedDate().toString('yyyy-MM-dd')
            title.setText(QLocale().toString(cal.selectedDate(),'dd MMMM yyyy'))
            fill_table(events,[((kind,ident),[time,tr(typ),text]) for time,typ,text,kind,ident in self.s.calendar_items(day)])
        def open_event(*_):
            item=selected(events)
            if item:
                self.edit_task(item[1]) if item[0]=='task' else self.edit_meeting(item[1])
        def mark_days():
            cal.setDateTextFormat(QDate(),QTextCharFormat())
            fmt=QTextCharFormat(); fmt.setBackground(QColor('#cceee8')); fmt.setForeground(QColor('#005c54'))
            days=set()
            for task in self.s.tasks(mode='Açık'):
                for key in ['due_at','planned_at','followup_at']:
                    if task[key]: days.add(task[key][:10])
            days.update(r['meeting_date'] for r in self.s.rows('SELECT meeting_date FROM meetings WHERE calendar_cancelled=0'))
            for day in days: cal.setDateTextFormat(QDate.fromString(day,'yyyy-MM-dd'),fmt)
        events.cellDoubleClicked.connect(open_event)
        on_day=lambda:cal.selectedDate().toString('yyyy-MM-dd')
        self.list_menu(events,self.event_menu,lambda:[(tr('+ Yeni İş'),lambda:self.edit_task(defaults={'planned_at':on_day()+'T09:00'})),
                                                      (tr('+ Toplantı'),lambda:self.edit_meeting(date=on_day()))],self.events_menu)
        cal.selectionChanged.connect(refresh)
        split.addWidget(cal); split.addWidget(right); split.setSizes([650,450])
        self.body_layout.addWidget(split,1)
        mark_days(); refresh()

    def projects_page(self):
        search=self.keep(QLineEdit(),'search'); search.setPlaceholderText(tr('Proje ara'))
        self.body_layout.addWidget(search)
        active_only=QCheckBox(tr('Aktif Projeleri Göster')); active_only.setObjectName('show_active')
        active_only.setChecked(self.show_active_projects); active_only.toggled.connect(lambda value:setattr(self,'show_active_projects',value))
        active_only.setToolTip(tr('Yalnızca aktif projeleri listeler; işaretli değilken pasif projeler de görünür'))
        scope=self.task_scope()   # filters the Tasks tab
        projects=table([tr('Proje'),tr('Açık İş'),tr('Tamamlanan'),tr('Durum')])
        projects.setMinimumHeight(100)
        tabs=QTabWidget()
        tabs.setMinimumHeight(160)
        tasks=table(self.task_headers())
        meetings=table([tr('Toplantı'),tr('Tarih'),tr('Konum')])
        notes=table([tr('Bilgi notu'),tr('Kaynak toplantı')])
        files=table([tr('Dosya'),tr('Açıklama'),tr('Tür'),tr('Boyut'),tr('Kaynak'),tr('Eklenme')])
        files.setObjectName('project_attachments')
        file_rows={}
        tabs.addTab(tasks,tr('İşler')); tabs.addTab(meetings,tr('Toplantılar')); tabs.addTab(notes,tr('Bilgi Notları')); tabs.addTab(files,tr('Ekler'))
        # at the right end of the tab row, shown with the Tasks tab: unticked, its list leaves out the completed tasks
        show_done=QCheckBox(tr('Tamamlanan İşleri Göster')); show_done.setObjectName('show_done_tasks')
        show_done.setChecked(self.show_done_tasks); show_done.toggled.connect(lambda value:setattr(self,'show_done_tasks',value))
        show_done.setToolTip(tr('İşaretliyken tamamlanan işler de listenin sonunda görünür; işaretli değilken yalnızca devam eden işler listelenir'))
        corner=QWidget(); corner_layout=QHBoxLayout(corner); corner_layout.setContentsMargins(0,0,6,0); corner_layout.addWidget(show_done)
        tabs.setCornerWidget(corner,Qt.Corner.TopRightCorner)
        tabs.currentChanged.connect(lambda index:corner.setVisible(index==0))
        def refresh():
            all_tasks=self.s.tasks()
            fill_table(projects,[(p['id'],[p['name'],sum(p['id'] in t['project_ids'] and t['status']!='Tamamlandı' for t in all_tasks),sum(p['id'] in t['project_ids'] and t['status']=='Tamamlandı' for t in all_tasks),tr('Aktif') if p['active'] else tr('Pasif')]) for p in self.s.rows('SELECT * FROM projects ORDER BY name')
                                if folded(search.text()) in folded(p['name']+' '+p['description']) and (p['active'] or not active_only.isChecked())])
            # select the remembered project (else the first one) and show its details, even if the selection did not change
            wanted=self.page_state.get((self.page_index,'project'))
            rows=[r for r in range(projects.rowCount()) if projects.item(r,0).data(Qt.ItemDataRole.UserRole)==wanted]
            projects.blockSignals(True)
            if projects.rowCount(): projects.selectRow((rows or [0])[0])
            projects.blockSignals(False)
            details()
        def chosen():
            if selected(projects) is not None: self.page_state[(self.page_index,'project')]=selected(projects)
            details()
        def details():
            ident=selected(projects)
            project_tasks=[t for t in self.s.tasks(project=ident,**scoped(scope)) if show_done.isChecked() or t['status']!='Tamamlandı'] if ident else []
            # completed tasks always at the bottom, also when a column is sorted
            fill_table(tasks,self.task_rows(project_tasks),last={t['id'] for t in project_tasks if t['status']=='Tamamlandı'})
            fill_table(meetings,[(m['id'],[m['title'],Cell(shown_date(m['meeting_date']),m['meeting_date']),m['location']]) for m in self.s.meetings(project=ident)] if ident else [])
            fill_table(notes,[(n['id'],[n['body'],n['meeting_title'] or tr('Bağımsız not')]) for n in self.s.notes(project=ident)] if ident else [])
            attached=self.s.project_attachments(ident) if ident else []
            file_rows.clear(); file_rows.update({a['id']:a for a in attached})
            def source(a):
                if a['task_id']: return tr('İş: ')+(a['task_title'] or '')
                if a['meeting_id']: return tr('Toplantı: ')+(a['meeting_title'] or '')
                if a['note_id']: return tr('Bilgi notu: ')+first_line(a['note_body'] or '')
                return tr('Proje')
            fill_table(files,[(a['id'],[a['name']+(' — '+tr('dosya bulunamadı') if a['missing'] else ''),a['description'],tr(type_label(a['name'])),Cell(format_size(a['size']),a['size']),source(a),date_text(a['created_at'])]) for a in attached])
            tabs.setTabText(3,tr('Ekler')+f' ({len(attached)})')
        self.tools(self.body_layout,[(tr('+ Proje'),lambda:self.edit_project()),(tr('Projeyi Düzenle'),lambda:self.edit_project(selected(projects)) if selected(projects) else None),(tr('+ Projeye İş'),lambda:self.edit_task(defaults={'project_id':selected(projects)})),(tr('+ Bilgi Notu'),lambda:self.edit_note(projects=[selected(projects)] if selected(projects) else []))],right=[scope,active_only])
        split=QSplitter(Qt.Orientation.Vertical)
        split.setObjectName('projects_splitter')
        split.setChildrenCollapsible(False)
        split.setHandleWidth(12)
        split.setStyleSheet('QSplitter#projects_splitter::handle { background: #dce7ed; border-radius: 4px; } QSplitter#projects_splitter::handle:hover { background: #79bfb6; }')
        split.addWidget(projects)
        split.addWidget(tabs)
        split.setStretchFactor(0,1)
        split.setStretchFactor(1,2)
        split.setSizes(getattr(self,'_project_panel_sizes',[230,460]))
        split.handle(1).setToolTip(tr('Listelerin yüksekliğini ayarlamak için yukarı veya aşağı sürükleyin'))
        split.handle(1).setCursor(Qt.CursorShape.SplitVCursor)
        split.splitterMoved.connect(lambda *_:setattr(self,'_project_panel_sizes',split.sizes()))
        self.body_layout.addWidget(split,1)
        search.textChanged.connect(refresh)
        active_only.toggled.connect(refresh)
        scope.currentIndexChanged.connect(lambda *_:details())
        show_done.toggled.connect(lambda *_:details())
        projects.itemSelectionChanged.connect(chosen)
        projects.cellDoubleClicked.connect(lambda *_:selected(projects) and self.edit_project(selected(projects)))   # the project's window
        tasks.cellDoubleClicked.connect(lambda *_:self.edit_selected_task(tasks))
        self.task_menu(tasks)
        meetings.cellDoubleClicked.connect(lambda *_:self.edit_meeting(selected(meetings)))
        notes.cellDoubleClicked.connect(lambda *_:self.edit_note(selected(notes)))
        self.list_menu(projects,lambda pid:[(tr('Projeyi Düzenle'),lambda:self.edit_project(pid)),
                                            (tr('Proje Klasörünü Aç'),lambda:self.open_folder((self.s.get('projects',pid) or {}).get('folder',''))),
                                            (tr('E-posta ile Gönder…'),lambda:self.mail('projects',[pid])),
                                            (tr('+ Projeye İş'),lambda:self.edit_task(defaults={'project_id':pid})),
                                            (tr('+ Bilgi Notu'),lambda:self.edit_note(projects=[pid])),None,(self.active_label('projects',pid),lambda:self.toggle_active('projects',pid))],
                       [(tr('+ Proje'),lambda:self.edit_project())],lambda ids:self.active_entries('projects',ids))
        self.list_menu(meetings,self.meeting_menu,many=lambda ids:self.delete_entries('meetings',ids))
        self.list_menu(notes,self.note_menu,lambda:[(tr('+ Bilgi Notu'),lambda:self.edit_note(projects=[selected(projects)] if selected(projects) else []))],
                       lambda ids:self.delete_entries('notes',ids))
        files.cellDoubleClicked.connect(lambda *_:guarded(self,tr('Ek açılamadı'),lambda:open_attachment(self,self.s,file_rows[selected(files)])) if selected(files) in file_rows else None)
        def file_menu(point):
            cell=files.itemAt(point)
            if cell is None: return
            pick_row(files,cell.row(),alone=True)   # its entries act on one file
            ident=selected(files)
            if ident not in file_rows: return
            menu=QMenu(files)
            menu.addAction(tr('Aç'),lambda:guarded(self,tr('Ek açılamadı'),lambda:open_attachment(self,self.s,file_rows[ident])))
            menu.addAction(tr('Yeniden Adlandır…'),lambda:self.rename_attachment(ident,file_rows[ident]['name'],details))
            menu.addAction(tr('Açıklama Yaz…'),lambda:self.describe_attachment(ident,file_rows[ident]['description'],details))
            menu.exec(files.viewport().mapToGlobal(point))
        files.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        files.customContextMenuRequested.connect(file_menu)
        refresh()

    def rename_attachment(self,ident,name,refresh):
        """Rename a saved attachment from a list; saved at once because lists have no Save button."""
        new=guarded(self,tr('Ek yeniden adlandırılamadı'),lambda:ask_attachment_name(self,name))
        if new and new!=name and self.run(lambda:self.s.rename_attachment(ident,new)) is not None:
            refresh()

    def describe_attachment(self,ident,note,refresh):
        """Write a saved attachment's description from a list; saved at once because lists have no Save button."""
        text,accepted=QInputDialog.getText(self,tr('Ek Açıklaması'),tr('Açıklama:'),QLineEdit.EchoMode.Normal,note)
        if accepted and ' '.join(text.split())!=note and self.run(lambda:self.s.describe_attachment(ident,text)) is not None:
            refresh()

    def open_folder(self,path):
        """Open a project's folder in Windows Explorer; say so when none is saved or it cannot be reached."""
        path=str(path or '').strip().strip('"').strip()
        if not path:
            QMessageBox.information(self,tr('Proje klasörü'),tr('Bu proje için klasör kaydedilmemiş. Projeyi Düzenle ile ekleyebilirsiniz.'))
        elif not busy(lambda:Path(path).is_dir()):   # a network drive can take a moment to answer
            QMessageBox.warning(self,tr('Klasör bulunamadı'),tr('Klasör bulunamadı veya şu an erişilemiyor:\n{path}',path=path))
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def edit_project(self,ident=None):
        data=self.s.get('projects',ident) if ident else {}
        dialog=Form(tr('Proje'),self,760)
        dialog.resize(760,min(900,self.screen().availableGeometry().height()-60))   # room for the dates, the folder and the attachments
        name=QLineEdit(data.get('name','')); name.setObjectName('project_name')
        desc=textedit(data.get('description',''),140); desc.setObjectName('project_description')
        start=OptionalDate(data.get('start_date') or None,day=True); start.setObjectName('project_start')
        end=OptionalDate(data.get('end_date') or None,day=True); end.setObjectName('project_end')
        active=QCheckBox(tr('Aktif proje')); active.setChecked(bool(data.get('active',1)))
        # the folder where the project's files live: typed, pasted or chosen, opened from here or the Projects list
        folder=QLineEdit(data.get('folder','')); folder.setObjectName('project_folder')
        folder.setPlaceholderText(tr('Ör. C:\\Projeler\\BRA-13000 veya \\\\sunucu\\paylaşım\\proje'))
        def browse():
            path=QFileDialog.getExistingDirectory(dialog,tr('Proje klasörünü seçin'),folder.text().strip().strip('"'))
            if path: folder.setText(str(Path(path)))   # with Windows' backslashes
        open_button=button(tr('Aç'),lambda:self.open_folder(folder.text())); open_button.setObjectName('project_folder_open')
        folder.textChanged.connect(lambda text:open_button.setEnabled(bool(text.strip()))); open_button.setEnabled(bool(folder.text().strip()))
        folder_row=QWidget(); row=QHBoxLayout(folder_row); row.setContentsMargins(0,0,0,0)
        row.addWidget(folder,1); row.addWidget(button(tr('Gözat…'),browse)); row.addWidget(open_button)
        dialog.form.addRow(tr('Proje adı'),name); dialog.form.addRow(tr('Açıklama'),desc)
        dialog.form.addRow(tr('Başlangıç tarihi'),start); dialog.form.addRow(tr('Bitiş tarihi'),end)
        dialog.form.addRow(tr('Proje klasörü'),folder_row); dialog.form.addRow('',active)
        files=AttachmentPanel(self.s,self.s.attachments(project=ident) if ident else [])
        dialog.form.addRow(label(tr('Proje ekleri'),'subheading'))
        dialog.form.addRow(files)
        project_id=[ident]   # a new project has one once it is first saved; the window stays open
        def save():
            project_id[0]=self.s.save_project(dict(name=name.text(),description=desc.toPlainText(),active=active.isChecked(),folder=folder.text(),
                                                   start_date=start.value(),end_date=end.value()),project_id[0],attachments=files.value())
            files.items=self.s.attachments(project=project_id[0]); files.refresh(0)   # saved now; the next Save must not add them again
        dialog.on_save=save
        self.mail_button(dialog,'projects',project_id)
        if dialog.exec(): self.show_page(self.page_index)

    def people_page(self):
        search=self.keep(QLineEdit(),'search'); search.setPlaceholderText(tr('Ad soyad, firma veya bölüm ara'))
        self.body_layout.addWidget(search)
        grid=table([tr('Ad Soyad'),tr('E-posta'),tr('Firma / Bölüm'),tr('Görev'),tr('Açık İş'),tr('Durum')])
        def refresh():
            tasks=self.s.tasks(mode='Açık'); me=self.s.user_person()
            owner=lambda t:t['person_id'] if t['person_id'] is not None else me   # own tasks count for the user's person
            fill_table(grid,[(p['id'],[p['name'],p['email'],p['company'],p['role'],sum(owner(t)==p['id'] for t in tasks),tr('Aktif') if p['active'] else tr('Pasif')]) for p in self.s.rows('SELECT * FROM people ORDER BY name') if folded(search.text()) in folded(p['name']+' '+p['company']+' '+p['role'])])
        self.tools(self.body_layout,[(tr('+ Personel'),lambda:self.edit_person()),(tr('Düzenle'),lambda:self.edit_person(selected(grid)) if selected(grid) else None),(tr('Excel’den Aktar'),self.import_excel)])
        self.body_layout.addWidget(grid,1)
        self.body_layout.addWidget(label(tr('Ayrılan kişiyi pasife alın; geçmiş işlerdeki sorumlu bilgisi korunur. Personellerin hesap açması gerekmez.'),'muted'))
        search.textChanged.connect(refresh)
        grid.cellDoubleClicked.connect(lambda *_:self.edit_person(selected(grid)))
        self.list_menu(grid,lambda pid:[(tr('Düzenle'),lambda:self.edit_person(pid)),(tr('İşlerini Göster'),lambda:self.open_tasks(person=pid,mode='Açık')),
                                        (tr('E-posta Gönder…'),lambda:self.mail('people',[pid])),None,(self.active_label('people',pid),lambda:self.toggle_active('people',pid))],
                       [(tr('+ Personel'),lambda:self.edit_person()),(tr('Excel’den Aktar'),self.import_excel)],lambda ids:self.active_entries('people',ids))
        refresh()

    def edit_person(self,ident=None):
        data=self.s.get('people',ident) if ident else {}
        dialog=Form(tr('Personel'),self)
        fields={}
        for title,key in [(tr('Ad Soyad'),'name'),(tr('E-posta'),'email'),(tr('Firma / Bölüm'),'company'),(tr('Görev'),'role')]:
            fields[key]=QLineEdit(data.get(key,'')); dialog.form.addRow(title,fields[key])
        active=QCheckBox(tr('Aktif personel')); active.setChecked(bool(data.get('active',1))); dialog.form.addRow('',active)
        person_id=[ident]   # a new person has one once first saved; the window stays open
        def save():
            person_id[0]=self.s.save_person({**{k:w.text() for k,w in fields.items()},'active':active.isChecked()},person_id[0])
        dialog.on_save=save
        if dialog.exec(): self.show_page(self.page_index)

    def import_excel(self):
        path,_=QFileDialog.getOpenFileName(self,tr('Personel Listesi'),'','Excel (*.xlsx)')
        if path:
            result=self.run(lambda:self.s.import_excel(path))
            if result is not None:
                QMessageBox.information(self,tr('Aktarım tamamlandı'),tr('Yeni: {inserted}\nGüncellenen: {updated}\nAtlanan: {skipped}',**result))
                self.show_page(self.page_index)

    def meetings_page(self):
        self.body_layout.addWidget(label(tr('Bu haftanın toplantıları ve geçmişte kaydı tutulan toplantılar. Sonraki haftalar ve Google Takvim’den gelen boş geçmiş etkinlikler Takvim ekranındadır.'),'muted'))
        row=QHBoxLayout()
        search=self.keep(QLineEdit(),'search'); search.setPlaceholderText(tr('Toplantı başlığı, gündem veya not ara'))
        project=self.keep(self.project_combo(all_label=tr('Tüm projeler')),'project')
        row.addWidget(search,1); row.addWidget(project)
        self.body_layout.addLayout(row)
        grid=table([tr('Toplantı'),tr('Proje'),tr('Tarih'),tr('Saat'),tr('Konum')])
        listed=[[]]   # the meetings the table shows
        todays=lambda:{m['id'] for m in listed[0] if held_on(m,now().date().isoformat())}   # today's meetings are bold
        def refresh():
            # this week's meetings (Monday to Sunday), and earlier ones with something recorded in SyncWork; later
            # weeks and empty past Google Calendar events stay in the Calendar page
            today=now().date(); start=(today-timedelta(days=today.weekday())).isoformat(); end=(today+timedelta(days=7-today.weekday())).isoformat()
            recorded=self.s.recorded_meetings()
            shown=lambda m:start<=m['meeting_date']<end or (m['meeting_date']<start and m['id'] in recorded)
            meetings=listed[0]=[m for m in self.s.meetings(search.text(),project.currentData()) if shown(m)]
            fill_table(grid,[(m['id'],[m['title']+(' — '+tr('İptal edildi') if m['calendar_cancelled'] else ''),m['project_name'] or tr('Genel'),Cell(shown_date(m['meeting_date']),m['meeting_date']),m['meeting_time'],m['location']]) for m in meetings],
                       bold=todays())
        ticker=QTimer(grid,objectName='meeting_day'); ticker.timeout.connect(lambda:mark_bold(grid,todays())); ticker.start(60000)   # the day changes while the page is open
        self.tools(self.body_layout,[(tr('+ Toplantı'),lambda:self.edit_meeting()),(tr('Aç / Düzenle'),lambda:self.edit_meeting(selected(grid)) if selected(grid) else None),(tr('Eski Verileri Aktar'),self.import_legacy)])
        self.body_layout.addWidget(grid,1)
        self.body_layout.addWidget(label(tr('Toplantıyı açıp notları bilgi notuna veya bağlantılı işe dönüştürebilirsiniz.'),'muted'))
        search.textChanged.connect(refresh); project.currentIndexChanged.connect(refresh)
        grid.cellDoubleClicked.connect(lambda *_:self.edit_meeting(selected(grid)))
        self.list_menu(grid,self.meeting_menu,[(tr('+ Toplantı'),lambda:self.edit_meeting()),(tr('Eski Verileri Aktar'),self.import_legacy)],
                       lambda ids:self.delete_entries('meetings',ids))
        refresh()

    def edit_meeting(self,ident=None,date=None):
        if self.already_open(('meetings',ident)): return
        data=self.s.get('meetings',ident) if ident else {}
        if self.missing(data): return
        dialog=Form(tr('Toplantı Notları'),self,1040,scroll=False)
        available=self.screen().availableGeometry()
        dialog.resize(min(1040,available.width()-40),min(740,available.height()-60))
        title=QLineEdit(data.get('title',''))
        title.setObjectName('meeting_title')
        project=self.project_checks(data.get('project_ids'))
        project.setObjectName('meeting_projects')
        day=QDateEdit(); day.setCalendarPopup(True); day.setDisplayFormat('dd.MM.yyyy')
        day.setDate(QDate.fromString(data.get('meeting_date') or date or now().date().isoformat(),'yyyy-MM-dd'))
        time=QLineEdit(data.get('meeting_time','09:00')); time.setPlaceholderText(tr('SS:DD'))
        location=QLineEdit(data.get('location',DEFAULT_MEETING_LOCATION))   # new meetings start with the usual room; editable
        location.setObjectName('meeting_location')
        metadata=QWidget(); meta=QGridLayout(metadata); meta.setContentsMargins(0,0,0,0)
        meta.addWidget(label(tr('Başlık')),0,0); meta.addWidget(title,0,1,1,3)
        meta.addWidget(label(tr('Projeler')),0,4); meta.addWidget(project,0,5)
        for col,name,widget in [(0,tr('Tarih'),day),(2,tr('Saat'),time),(4,tr('Konum'),location)]:
            meta.addWidget(label(name),1,col); meta.addWidget(widget,1,col+1)
        for col in [1,3,5]: meta.setColumnStretch(col,1)
        dialog.form.addRow(metadata)
        end=QDateTimeEdit(); end.setObjectName('meeting_end'); end.setCalendarPopup(True); end.setDisplayFormat('dd.MM.yyyy HH:mm')
        try: initial_time=clock(data.get('meeting_time')) or '09:00'
        except ValueError: initial_time='09:00'   # an imported time such as '14:00 - 15:00'; the dialog asks for a valid one on save
        initial_start=datetime.fromisoformat(day.date().toString('yyyy-MM-dd')+'T'+initial_time)
        initial_end=data.get('end_at') or (initial_start+timedelta(hours=1)).isoformat(timespec='minutes')
        end.setDateTime(QDateTime.fromString(initial_end+'T00:00' if len(initial_end)==10 else initial_end,'yyyy-MM-ddTHH:mm'))
        all_day=QCheckBox(tr('Tüm gün')); all_day.setObjectName('meeting_all_day'); all_day.setChecked(bool(data.get('all_day')))
        def day_mode():
            time.setEnabled(not all_day.isChecked())
            end.setDisplayFormat('dd.MM.yyyy' if all_day.isChecked() else 'dd.MM.yyyy HH:mm')
            if all_day.isChecked() and end.date()<=day.date(): end.setDate(day.date().addDays(1))
        all_day.toggled.connect(day_mode); day_mode()
        def start_value():
            """The start the date and time fields show; None while the time is not a valid HH:MM yet."""
            try: hours='00:00' if all_day.isChecked() else (clock(time.text()) or '09:00')
            except ValueError: return None
            return datetime.fromisoformat(day.date().toString('yyyy-MM-dd')+'T'+hours)
        def end_value():
            return datetime.fromisoformat(end.dateTime().toString('yyyy-MM-ddTHH:mm'))
        length=[end_value()-(start_value() or end_value())]   # the meeting's length; an hour when the end is not after the start
        if length[0]<=timedelta(0): length[0]=timedelta(hours=1)
        def start_moved(*_):
            """A new date or time moves the end with it, so the meeting keeps its length."""
            start=start_value()
            if start is None: return
            moved=start+length[0]
            if all_day.isChecked() and moved.date()<=start.date(): moved=start+timedelta(days=1)   # the end date is exclusive
            end.blockSignals(True)
            end.setDateTime(QDateTime.fromString(moved.isoformat(timespec='minutes'),'yyyy-MM-ddTHH:mm'))
            end.blockSignals(False)
        def end_moved(*_):
            """An end the user sets becomes the meeting's new length."""
            start=start_value()
            if start is not None and end_value()>start: length[0]=end_value()-start
        day.dateChanged.connect(start_moved); time.textChanged.connect(start_moved)
        end.dateTimeChanged.connect(end_moved); all_day.toggled.connect(end_moved)
        dialog.form.addRow(tr('Bitiş (tüm günde hariç tarih)'),end); dialog.form.addRow('',all_day)
        if data.get('calendar_cancelled'): dialog.form.addRow(label(tr('Google takviminde iptal edildi; notlarınız korunuyor.'),'alert'))
        people=QListWidget(dialog); people.hide()
        members={r['person_id'] for r in self.s.rows('SELECT person_id FROM meeting_people WHERE meeting_id=?',(ident,))}
        for p in self.s.rows('SELECT * FROM people ORDER BY name'):
            if p['active'] or p['id'] in members:
                item=QListWidgetItem(p['name']); item.setData(Qt.ItemDataRole.UserRole,p['id']); item.setFlags(item.flags()|Qt.ItemFlag.ItemIsUserCheckable); item.setCheckState(Qt.CheckState.Checked if p['id'] in members else Qt.CheckState.Unchecked); people.addItem(item)
        participant_button=QPushButton()
        def update_participants():
            names=[people.item(i).text() for i in range(people.count()) if people.item(i).checkState()==Qt.CheckState.Checked]
            summary=', '.join(names)
            participant_button.setText(tr('Katılımcılar ({count})',count=len(names))+'  •  '+(summary[:80]+('…' if len(summary)>80 else '') if names else tr('Seçmek için tıklayın')))
            participant_button.setToolTip(summary)
        def choose_participants():
            picker=QDialog(dialog); picker.setWindowTitle(tr('Katılımcıları Seç')); picker.resize(460,420)
            layout=QVBoxLayout(picker); search=QLineEdit(); search.setPlaceholderText(tr('Personel ara')); layout.addWidget(search)
            choices=QListWidget()
            for i in range(people.count()): choices.addItem(people.item(i).clone())
            layout.addWidget(choices)
            search.textChanged.connect(lambda text:[choices.item(i).setHidden(folded(text) not in folded(choices.item(i).text())) for i in range(choices.count())])
            layout.addWidget(button(tr('Seçimi Uygula'),picker.accept,True))
            if picker.exec():
                for i in range(people.count()): people.item(i).setCheckState(choices.item(i).checkState())
                update_participants()
        participant_button.clicked.connect(choose_participants)
        update_participants()
        dialog.form.addRow(participant_button)
        agenda=QLineEdit(data.get('agenda','').replace('\n',' '))
        agenda.setObjectName('meeting_agenda')
        dialog.form.addRow(tr('Gündem'),agenda)
        notes_text=data.get('meeting_notes','')
        if (data.get('todos') or '').strip():
            # Yapılacaklar has no editor of its own any more: older meetings show, and save, it at the end of the notes
            notes_text='\n\n'.join(t for t in [notes_text.rstrip(),tr('Yapılacaklar')+':\n'+data['todos'].strip()] if t)
        notes=textedit(notes_text,100); notes.setObjectName('meeting_notes')
        meeting_id=[ident]
        files=AttachmentPanel(self.s,self.s.attachments(meeting=ident) if ident else [])
        files.gallery.setMinimumHeight(100)
        def save():
            values=dict(title=title.text(),project_ids=project.value(),meeting_date=day.date().toString('yyyy-MM-dd'),meeting_time=time.text().strip(),location=location.text(),agenda=agenda.text() if agenda.isModified() else data.get('agenda',''),meeting_notes=notes.toPlainText(),todos='')
            values.update(end_at=end.date().toString('yyyy-MM-dd') if all_day.isChecked() else end.dateTime().toString('yyyy-MM-ddTHH:mm'),all_day=all_day.isChecked())
            participants=[people.item(i).data(Qt.ItemDataRole.UserRole) for i in range(people.count()) if people.item(i).checkState()==Qt.CheckState.Checked]
            meeting_id[0]=self.s.save_meeting(values,participants,meeting_id[0],attachments=files.value())
            self.open_records.add(('meetings',meeting_id[0]))   # a new meeting is saved early by notes and tasks
            # add_note/add_task also save; reload so staged files are not inserted twice
            files.items=self.s.attachments(meeting=meeting_id[0]); files.refresh(0)
            delete.show()
            dialog.mark_saved()   # also when a note or a task saved it
        dialog.on_save=save
        dialog.saved_at.setObjectName('meeting_saved_at')
        def state():
            """Everything the Save button writes, to tell whether closing would lose changes."""
            return (title.text(),project.value(),day.date().toString('yyyy-MM-dd'),time.text(),end.dateTime().toString('yyyy-MM-ddTHH:mm'),all_day.isChecked(),location.text(),agenda.text(),notes.toPlainText(),
                    [people.item(i).checkState()==Qt.CheckState.Checked for i in range(people.count())],[dict(item) for item in files.value()])
        dialog.state=state
        dialog.close_question=tr('Toplantıda kaydedilmemiş değişiklikler var. Kapatmadan önce kaydedilsin mi?')
        note_list=table([tr('Bilgi notu'),tr('Bağlantılı iş')])
        note_list.setObjectName('meeting_info_notes')
        linked=table([tr('İş'),tr('Sorumlu'),tr('Son Tarih'),tr('Durum')])
        linked.setObjectName('meeting_linked_tasks')
        # tabs: 0 meeting notes, 1 info notes, 2 linked tasks, 3 attachments
        tabs=QTabWidget(); tabs.setObjectName('meeting_tabs')
        def update_counts():
            # the tabs hide each other's content, so their titles show how many entries they hold
            for index,caption,count in [(1,'Bilgi Notları',note_list.rowCount()),(2,'Bağlantılı İşler',linked.rowCount()),(3,'Ekler',len(files.items))]:
                if index<tabs.count(): tabs.setTabText(index,f'{tr(caption)} ({count})')
        def refresh_related():
            fill_table(note_list,[(n['id'],[n['body'],n['task_title'] or '—']) for n in self.s.rows('SELECT n.*,t.title task_title FROM notes n LEFT JOIN tasks t ON t.note_id=n.id WHERE n.meeting_id=?',(meeting_id[0],))])
            fill_table(linked,[(t['id'],[t['title'],t['person_name'] or self.s.me(),date_text(t['due_at']),tr(t['status'])]) for t in self.s.tasks() if meeting_id[0] and t['meeting_id']==meeting_id[0]])
            update_counts()
        def add_note():
            try:
                save()
                selected_text=notes.textCursor().selectedText().replace('\u2029','\n')
                self.edit_note(projects=project.value(),meeting=meeting_id[0],initial=selected_text)
                refresh_related()
                tabs.setCurrentIndex(1)
            except Exception as exc: QMessageBox.warning(dialog,tr('Not eklenemedi'),str(exc))
        def add_task():
            """A new task linked to this meeting, with its projects; selected text of the notes becomes its description
            (the user writes the title). The meeting is saved first, because a new one has no id yet."""
            try:
                save()
                selected_text=notes.textCursor().selectedText().replace('\u2029','\n').strip()
                before=linked.rowCount()
                self.edit_task(defaults=dict(description=selected_text,project_ids=project.value(),meeting_id=meeting_id[0]))
                refresh_related()
                if linked.rowCount()>before: tabs.setCurrentIndex(2)   # show it among the linked tasks
            except Exception as exc: QMessageBox.warning(dialog,tr('İş oluşturulamadı'),str(exc))
        def convert(kind):
            nid=selected(note_list)
            if nid:
                self.note_to_task(nid,kind); refresh_related()
                tabs.setCurrentIndex(2)
            else:
                tabs.setCurrentIndex(1)
                QMessageBox.information(dialog,tr('Not seçin'),tr('Önce bir bilgi notu ekleyin veya listeden seçin.'))
        # Toplantı Notları: the editor, and the button that turns the selected text into an info note
        notes_tab=QWidget(); notes_layout=QVBoxLayout(notes_tab)
        notes_layout.addWidget(notes,1)
        note_actions=QHBoxLayout()
        note_actions.addWidget(button(tr('+ Bilgi Notu / Seçili Metni Al'),add_note,True))
        create_task=button(tr('İş Oluştur / Seçili Metni Al'),add_task,True)   # keeps the 'primary' object name that colours it
        create_task.setToolTip(tr('Bu toplantıya bağlı yeni bir iş açar; seçili metin işin açıklaması olur.'))
        note_actions.addWidget(create_task)
        note_actions.addStretch()
        notes_layout.addLayout(note_actions)
        # Bilgi Notları: the list, and the buttons that turn the selected note into a task
        info_tab=QWidget(); info_layout=QVBoxLayout(info_tab)
        info_layout.addWidget(note_list,1)
        info_actions=QHBoxLayout()
        info_actions.addWidget(button(tr('+ Bilgi Notu'),add_note,True))
        info_actions.addWidget(button(tr('Bana İş Oluştur'),lambda:convert(KINDS[0])))
        info_actions.addWidget(button(tr('Takip İşi Oluştur'),lambda:convert(KINDS[1])))
        info_actions.addStretch()
        info_layout.addLayout(info_actions)
        tabs.addTab(notes_tab,tr('Toplantı Notları'))
        tabs.addTab(info_tab,tr('Bilgi Notları'))
        tabs.addTab(linked,tr('Bağlantılı İşler'))
        tabs.addTab(files,tr('Ekler'))
        files.on_change=update_counts
        # right below the agenda, taking all the remaining height of the window
        dialog.layout.setStretchFactor(dialog.form.parentWidget(),0)
        dialog.layout.insertWidget(dialog.layout.count()-1,tabs,1)   # above the footer
        linked.cellDoubleClicked.connect(lambda *_:(self.edit_task(selected(linked)),refresh_related()))
        note_list.cellDoubleClicked.connect(lambda *_:(self.edit_note(selected(note_list)),refresh_related()))
        self.list_menu(note_list,lambda nid:self.note_menu(nid,after=refresh_related),[(tr('+ Bilgi Notu'),add_note)],
                       lambda ids:self.delete_entries('notes',ids,after=refresh_related))
        self.list_menu(linked,lambda tid:[(tr('Aç / Düzenle'),lambda:(self.edit_task(tid),refresh_related())),
                                          (tr('Tamamlandı olarak işaretle'),lambda:(self.update_task(tid,status='Tamamlandı'),refresh_related())),
                                          (tr('E-posta ile Gönder…'),lambda:self.mail('tasks',[tid]))],
                       [(tr('İş Oluştur'),add_task)],lambda ids:self.events_menu([('task',i) for i in ids],after=refresh_related))
        self.mail_button(dialog,'meetings',meeting_id)
        delete=self.add_delete(dialog,lambda:tr('“{title}” toplantısı ve ekleri silinsin mi? Bilgi notları ve bağlantılı işler silinmez; yalnızca toplantıyla bağlantıları kaldırılır.',title=title.text()),
                               lambda:self.s.delete_meeting(meeting_id[0]))
        if ident: self.open_records.add(('meetings',ident))
        delete.setVisible(bool(ident))   # a new meeting gets it once it is saved
        refresh_related()
        try: dialog.exec()
        finally: self.open_records.discard(('meetings',meeting_id[0]))
        self.show_page(self.page_index)

    def edit_note(self,ident=None,projects=(),meeting=None,initial=''):
        data=self.s.get('notes',ident) if ident else {}
        if self.missing(data): return
        dialog=Form(tr('Bilgi Notu'),self,760)
        dialog.resize(760,720)
        body=textedit(data.get('body',initial),160)
        proj=self.project_checks(data['project_ids'] if ident else projects)
        proj.setObjectName('note_projects')
        files=AttachmentPanel(self.s,self.s.attachments(note=ident) if ident else [])
        files.setObjectName('note_attachments')
        dialog.form.addRow(tr('Projeler'),proj); dialog.form.addRow(tr('Not'),body); dialog.form.addRow(tr('Ekler'),files)
        note_id=[ident]   # a new note has one once it is first saved; the window stays open
        def save():
            note_id[0]=self.s.save_note(body.toPlainText(),meeting=data.get('meeting_id',meeting),ident=note_id[0],project_ids=proj.value(),attachments=files.value())
            files.items=self.s.attachments(note=note_id[0]); files.refresh(0)   # saved now; the next Save must not add them again
            delete.show()
        dialog.on_save=save
        self.mail_button(dialog,'notes',note_id)
        delete=self.add_delete(dialog,tr('Bu bilgi notu ve ekleri silinsin mi? Nottan oluşturulan iş silinmez.'),lambda:self.s.delete_note(note_id[0]))
        delete.setVisible(bool(ident))   # a new note gets it once it is saved
        if dialog.exec(): self.show_page(self.page_index)

    def mail(self,kind,idents,parent=None):
        """E-posta ile Gönder: the compose window for records of `kind` ('tasks', 'meetings', 'projects', 'notes', 'people')."""
        from .mail_ui import compose
        return compose(self,parent or QApplication.activeModalWidget() or self,kind,idents)

    def mail_button(self,dialog,kind,record):
        """E-posta ile Gönder in an edit window's footer; `record` is the window's [id]. A new record, or one changed since
        the last save, is saved first, so the e-mail shows what the window shows."""
        def send():
            if (record[0] is None or dialog.state()!=dialog.saved) and not dialog.save(): return
            self.mail(kind,[record[0]],dialog)
        mail_button=button(tr('E-posta ile Gönder'),send); mail_button.setObjectName('mail_button')
        mail_button.setToolTip(tr('Kaydeder ve kaydı ekleriyle birlikte Microsoft 365 hesabınızdan e-postayla gönderir'))
        dialog.buttons.addButton(mail_button,QDialogButtonBox.ButtonRole.ActionRole)
        return mail_button

    def note_to_task(self,note_id,kind):
        note=self.s.get('notes',note_id)
        existing=self.s.rows('SELECT id FROM tasks WHERE note_id=?',(note_id,))
        if existing:
            self.edit_task(existing[0]['id']); return
        self.edit_task(defaults=dict(title=first_line(note['body']),description=note['body'],project_ids=note['project_ids'],meeting_id=note['meeting_id'],note_id=note_id,kind=kind))

    def import_legacy(self):
        path,_=QFileDialog.getOpenFileName(self,tr('Eski Toplantı Veritabanı'),str(LEGACY_PATH),tr('SQLite (*.db *.sqlite);;Tüm Dosyalar (*)'))
        if path:
            result=self.run(lambda:self.s.import_legacy(path))
            if result is not None:
                QMessageBox.information(self,tr('Aktarım tamamlandı'),tr('Toplantı: {meetings}\nPersonel: {people}\nKaynak dosya değiştirilmedi. Daha önce aktarılan kayıtlar tekrar eklenmedi.',**result))
                self.show_page(self.page_index)

    def settings_page(self):
        area=QScrollArea(); area.setWidgetResizable(True)
        body=QWidget(); layout=QVBoxLayout(body)
        left=lambda widget:layout.addWidget(widget,0,Qt.AlignmentFlag.AlignLeft)   # as wide as its text, not the whole row
        from .calendar_ui import add_settings
        add_settings(self,layout)
        from .mail_ui import add_settings as mail_settings
        mail_settings(self,layout)
        layout.addWidget(label(tr('Kullanıcı'),'subheading'))
        name_row=QHBoxLayout()
        name_row.addWidget(label(tr('Adı Soyadı')))
        current=self.s.user_person()
        user_choice=combo([(tr('Seçilmedi'),None)]+[(p['name']+(' ('+tr('Pasif')+')' if not p['active'] else ''),p['id'])
                            for p in self.s.rows('SELECT * FROM people WHERE active=1 OR id=? ORDER BY name',(current,))],current)
        user_choice.setObjectName('user_person'); user_choice.setMinimumWidth(280)
        def save_person(*_):
            if self.run(lambda:self.s.set_user_person(user_choice.currentData()) or True):
                self.notify(tr('Kullanıcı kaydedildi: {name}',name=self.s.me()))
        user_choice.currentIndexChanged.connect(save_person)
        name_row.addWidget(user_choice)
        name_row.addWidget(button(tr('+ Personel'),lambda:self.show_page(PAGES.index('Personel'))))
        name_row.addStretch()
        layout.addLayout(name_row)
        layout.addWidget(label(tr('Personel listesinden kendinizi seçin; kendi işlerinizde Sorumlu olarak bu ad görünür (seçilmezse “Ben”). Uyarılarda da kullanılır. Listede yoksanız önce Personel ekranından ekleyin.'),'muted'))
        layout.addWidget(label(tr('Dil / Language'),'subheading'))
        choice_=QComboBox(); choice_.setObjectName('language_choice')
        for code,name in LANGUAGES.items(): choice_.addItem(name,code)
        choice_.setCurrentIndex(choice_.findData(language()))
        choice_.currentIndexChanged.connect(lambda *_:self.change_language(choice_.currentData()))
        choice_.setMinimumWidth(200)
        left(choice_)
        layout.addWidget(label(tr('Menüler, düğmeler ve iletiler seçilen dilde gösterilir. Kayıtlarınızın içeriği çevrilmez.'),'muted'))
        layout.addWidget(label(tr('Güvenlik'),'subheading'))
        layout.addWidget(label(tr('SQLite verileri bellekte işlenir; dosya ve yedekler AES-256-GCM ile şifrelenir. Parola dosyada saklanmaz.'),'muted'))
        left(button(tr('Parolayı Değiştir'),self.change_password))
        layout.addWidget(label(tr('Bildirimler'),'subheading'))
        for key,text in [('startup_alert',tr('Açılışta geciken işleri göster')),('deadline_alert',tr('Uygulama açıkken son tarih ve takip uyarıları'))]:
            check=QCheckBox(text); check.setChecked(self.s.setting(key)=='1')
            check.toggled.connect(lambda value,k=key:self.run(lambda:self.s.set_setting(k,'1' if value else '0')))
            layout.addWidget(check)
        layout.addWidget(label(tr('Uygulama kapalıyken bildirim çalışmaz. Açılışta kaçırılan son tarihler kontrol edilir. Saat dilimi İstanbul’dur.'),'muted'))
        layout.addWidget(label(tr('Ekler'),'subheading'))
        stats=self.s.attachment_stats()
        summary=tr('{count} ek • Toplam {size}',count=stats['count'],size=format_size(stats['size']))+(' • '+tr('{count} dosya bulunamadı',count=stats['missing']) if stats['missing'] else '')
        summary+='\n'+tr('Ek dosyası: {name} • {size}',name=self.s.vault.attachment_store.path.name,size=format_size(stats['pack']))
        if stats['reclaimable']:
            summary+=' • '+tr('{size} sıkıştırılarak geri kazanılabilir',size=format_size(stats['reclaimable']))
        layout.addWidget(label(summary,'alert' if stats['missing'] else 'muted'))
        row=QHBoxLayout()
        row.addWidget(button(tr('Ekleri Doğrula'),self.verify_attachments))
        compact=button(tr('Ek Dosyasını Sıkıştır'),self.compact_attachments); compact.setEnabled(bool(stats['reclaimable']))
        row.addWidget(compact)
        row.addStretch()
        layout.addLayout(row)
        layout.addWidget(label(tr('Tüm ekler data klasöründeki tek bir ek dosyasında, her biri kendi anahtarıyla ayrı şifrelenmiş olarak saklanır. Silinen eklerin yeri, uygulama açılırken veya Ek Dosyasını Sıkıştır ile geri kazanılır; anahtarları silindiği için o veriler okunamaz. Resim, PDF ve metin dosyaları uygulama içinde, diske şifresiz kopya çıkarılmadan açılır. Word, Excel ve PowerPoint dosyaları açılırken geçici, salt okunur, şifresiz bir kopya oluşturulur; uygulama kilitlenince veya kapanınca silinir.'),'muted'))
        layout.addWidget(label(tr('Şifreli Yedekleme'),'subheading'))
        row=QHBoxLayout()
        row.addWidget(button(tr('Şifreli Yedek Al'),self.backup))
        row.addWidget(button(tr('Yedekten Geri Yükle'),self.restore))
        row.addStretch()
        layout.addLayout(row)
        layout.addWidget(label(tr('Yedek (.wcalbak) veritabanını ve tüm ek dosyalarını tek dosyada, şifreli olarak içerir ve alındığı tarihteki parolayla açılır. Eski .wcal yedekleri de geri yüklenebilir. Geri yükleme öncesi mevcut veriler otomatik yedeklenir.'),'muted'))
        layout.addWidget(label(tr('Değişiklik Geçmişi'),'subheading'))
        log_button=button(tr('LOG Kayıtları'),self.show_change_log); log_button.setObjectName('show_change_log'); left(log_button)
        layout.addWidget(label(tr('İşlerde, toplantılarda, bilgi notlarında, projelerde, personelde, eklerde ve ayarlarda yapılan her ekleme, değişiklik ve silme tarihiyle birlikte şifreli veritabanında saklanır. LOG Kayıtları bunları en yeniden eskiye listeler; tarihe, personele, projeye ve kayıt türüne göre süzülebilir.'),'muted'))
        layout.addWidget(label(tr('Veri Aktarımı'),'subheading'))
        row=QHBoxLayout()
        row.addWidget(button(tr('Eski Toplantı Veritabanından Aktar'),self.import_legacy))
        row.addWidget(button(tr('Excel’den Personel Aktar'),self.import_excel))
        row.addStretch()
        layout.addLayout(row)
        self.update_settings(layout)
        layout.addWidget(label(tr('Veritabanı: ')+str(self.s.vault.path),'muted'))
        layout.addStretch(); area.setWidget(body)
        self.settings_tabs=QTabWidget(); self.settings_tabs.setObjectName('settings_tabs')
        self.settings_tabs.addTab(area,tr('Ayarlar'))
        self.settings_tabs.addTab(manual_browser(),tr('Kullanım Kılavuzu (F1)'))
        self.settings_tabs.setCornerWidget(self.search_bar,Qt.Corner.TopRightCorner)   # same row as the tabs
        self.body_layout.addWidget(self.settings_tabs)

    def update_settings(self,layout):
        """Settings → Program Güncelleme: the installed version and the update folder (kept in preferences.json)."""
        data=self.updates.folder
        layout.addWidget(label(tr('Program Güncelleme'),'subheading'))
        kind=tr('derlenmiş exe') if updater.frozen() else tr('Python kaynak kodu')
        version=label(tr('Yüklü sürüm: {version} ({kind})',version=__version__,kind=kind)); version.setObjectName('program_version'); layout.addWidget(version)
        row=QHBoxLayout()
        name=label(tr('Güncelleme klasörü veya linki')); name.setWordWrap(False)
        row.addWidget(name)
        folder=QLineEdit(updater.source(data)); folder.setObjectName('update_source'); folder.setMinimumWidth(420)
        folder.setPlaceholderText(tr(r'\\sunucu\paylaşım\SyncWork veya https://github.com/…')); folder.setClearButtonEnabled(True)
        def save():
            text=updater.clean_source(folder.text())
            folder.setText(text)
            if text==updater.source(data): return False
            if not self.run(lambda:updater.set_source(data,text) or True): return False
            self.updates.check() if text else self.updates.clear()
            return True
        def browse():
            chosen=QFileDialog.getExistingDirectory(self,tr('Güncelleme klasörünü seçin'),folder.text())
            if chosen:
                folder.setText(str(Path(chosen)))
                save()
        folder.editingFinished.connect(save)
        row.addWidget(folder,1)
        row.addWidget(button(tr('Gözat…'),browse))
        def check_now():
            if not save() and updater.source(data):   # a changed folder has just been checked
                self.updates.check()
        check=button(tr('Şimdi Denetle'),check_now)
        check.setObjectName('check_update'); check.setEnabled(updater.supported())
        row.addWidget(check)
        row.addStretch()
        layout.addLayout(row)
        status=label(self.update_text(),'muted'); status.setObjectName('update_status'); status.setWordWrap(True)
        layout.addWidget(status)
        layout.addWidget(label(tr('Açılışta ve her {minutes} dakikada bir bu klasördeki veya linkteki SyncWork sürümü denetlenir; yüklü olandan yeniyse sol menünün altında, Takvim Eşitleme satırının üstünde güncelleme düğmesi görünür. Tıklayınca yeni sürüm alınır, uygulama kapanır ve yeni sürümle yeniden açılır; data klasöründeki verileriniz değişmez. Python kaynak koduyla çalışan kurulum klasördeki program dosyalarını, exe kurulumu klasördeki SyncWork.exe dosyasını alır. Link olarak herkese açık bir GitHub deposu (https://github.com/…; exe için deponun son Release’i) veya bir web sunucusundaki latest.json verilebilir; yalnızca https:// linkleri kabul edilir. Alan boş bırakılırsa güncelleme denetlenmez.',minutes=updater.CHECK_MINUTES),'muted'))

    def show_manual(self):
        self.show_page(PAGES.index('Ayarlar'))
        self.settings_tabs.setCurrentIndex(1)

    def show_change_log(self):
        """The change log (LOG): every saved addition, change and deletion, newest first, filtered by date, person,
        project, record type and text."""
        dialog=allow_maximize(QDialog(self)); dialog.setObjectName('change_log'); dialog.setWindowTitle(tr('LOG Kayıtları'))
        layout=QVBoxLayout(dialog)
        def day(value,name):
            edit=QDateEdit(QDate.fromString(value,'yyyy-MM-dd')); edit.setCalendarPopup(True); edit.setDisplayFormat('dd.MM.yyyy'); edit.setObjectName(name)
            return edit
        today=now().date().isoformat()
        start=day(self.s.change_log_start() or today,'log_start'); end=day(today,'log_end')
        person=combo([(tr('Tüm personel'),None)]+[(p['name']+(' ('+tr('Pasif')+')' if not p['active'] else ''),p['id']) for p in self.s.rows('SELECT * FROM people ORDER BY name')])
        project=self.project_combo(all_label=tr('Tüm projeler'))
        kind=combo([(tr('Tüm kayıt türleri'),None)]+[(tr(k),k) for k in LOG_KIND_ORDER])
        search=QLineEdit(); search.setPlaceholderText(tr('Kayıt veya değişiklik ara')); search.setObjectName('log_search')
        for widget,name in [(person,'log_person'),(project,'log_project'),(kind,'log_kind')]: widget.setObjectName(name)
        filters=QHBoxLayout()
        filters.addWidget(label(tr('İlk gün'))); filters.addWidget(start); filters.addWidget(label(tr('Son gün'))); filters.addWidget(end)
        for widget in (person,project,kind): filters.addWidget(widget)
        filters.addWidget(search,1)
        layout.addLayout(filters)
        grid=table([tr('Zaman'),tr('Kayıt türü'),tr('İşlem'),tr('Kayıt'),tr('Projeler'),tr('Personel'),tr('Değişiklikler')]); grid.setObjectName('log_table')   # the long changes last, so the rest stay in view
        layout.addWidget(grid,1)
        count=label('','muted'); count.setObjectName('log_count')
        def refresh():
            rows,more=self.s.change_log(start.date().toString('yyyy-MM-dd'),end.date().toString('yyyy-MM-dd'),person.currentData(),project.currentData(),kind.currentData(),search.text())
            fill_table(grid,[(r['id'],[Cell(log_time(r['at']),r['at']),tr(r['kind']),tr(r['action'])+(' ('+tr(r['source'])+')' if r['source'] else ''),
                                       tr(r['title']) if r['kind']=='Ayar' else r['title'],'\n'.join(r['project_names']),'\n'.join(r['person_names']),
                                       '\n'.join(change_lines(r['kind'],r['changes']))]) for r in rows])
            count.setText(tr('{count} kayıt',count=len(rows))+(' • '+tr('Yalnızca en yeni {count} kayıt gösteriliyor; filtreleri daraltın.',count=len(rows)) if more else ''))
        for widget in (person,project,kind): widget.currentIndexChanged.connect(refresh)
        start.dateChanged.connect(refresh); end.dateChanged.connect(refresh); search.textChanged.connect(refresh)
        bottom=QHBoxLayout(); bottom.addWidget(count); bottom.addStretch(); bottom.addWidget(button(tr('Kapat'),dialog.accept))
        layout.addLayout(bottom)
        refresh(); grid.setFocus()   # not the first date field, whose day would show selected
        available=self.screen().availableGeometry()
        dialog.resize(min(1300,available.width()-60),min(800,available.height()-80))
        dialog.exec()

    def change_password(self):
        dialog=Form(tr('Parolayı Değiştir'),self)
        fields=[]
        for name in [tr('Mevcut parola'),tr('Yeni parola (en az 6 karakter)'),tr('Yeni parola tekrar')]:
            edit=QLineEdit(); edit.setEchoMode(QLineEdit.EchoMode.Password); fields.append(edit); dialog.form.addRow(name,edit)
        def save():
            if fields[1].text()!=fields[2].text(): raise ValueError(tr('Yeni parolalar eşleşmiyor.'))
            self.s.change_password(fields[0].text(),fields[1].text())
            for edit in fields: edit.clear()
            QMessageBox.information(dialog,tr('Parola değiştirildi'),tr('Yeni parola kaydedildi. Eski yedeklerin parolası değişmedi.'))
        dialog.on_save=save
        dialog.exec()

    def compact_attachments(self):
        def perform():
            reclaimed=busy(self.s.compact_attachments)
            QMessageBox.information(self,tr('Ek dosyası sıkıştırıldı'),tr('{size} geri kazanıldı.',size=format_size(reclaimed)))
            self.show_page(self.page_index)
        self.run(perform)

    def verify_attachments(self):
        def perform():
            result=busy(self.s.verify_attachments)
            problems=[tr('Bulunamadı: {name}',name=name) for name in result['missing']]+[tr('Hasarlı: {name}',name=name) for name in result['damaged']]
            if problems:
                QMessageBox.warning(self,tr('Ek denetimi'),tr('{ok} ek sağlam, {count} ekte sorun var:',ok=result['ok'],count=len(problems))+'\n\n'+'\n'.join(problems[:15])+('\n…' if len(problems)>15 else '')+tr('\n\nSorunlu ekleri yedekten geri yükleyebilir veya ilgili kayıttan kaldırabilirsiniz.'))
            else:
                QMessageBox.information(self,tr('Ek denetimi'),tr('{ok} ekin tamamı sağlam.',ok=result['ok']))
            self.show_page(self.page_index)
        self.run(perform)

    def backup(self):
        path,_=QFileDialog.getSaveFileName(self,tr('Şifreli Yedek'),f'syncwork-{now():%Y%m%d-%H%M%S}.wcalbak',tr('Şifreli Yedek (*.wcalbak)'))
        if path:
            def perform():
                result=busy(lambda:self.s.backup(path))
                text=tr('Şifreli yedek oluşturuldu: {count} ek dosyası dahil, toplam {size}.',count=result['attachments'],size=format_size(result['size']))
                if result['missing']:
                    text+='\n\n'+tr('Uyarı: {count} ek dosyası bulunamadığı için yedeğe eklenemedi. Ayarlar → Ekleri Doğrula ile kontrol edin.',count=result['missing'])
                QMessageBox.information(self,tr('Yedek alındı'),text)
            self.run(perform)

    def restore(self):
        path,_=QFileDialog.getOpenFileName(self,tr('Şifreli Yedeği Seç'),'',tr('Şifreli Yedek (*.wcalbak *.wcal)'))
        if not path: return
        password,ok=QInputDialog.getText(self,tr('Yedek Parolası'),tr('Yedek alınırken kullanılan parola:'),QLineEdit.EchoMode.Password)
        if not ok: return
        answer=QMessageBox.question(self,tr('Yedeği geri yükle'),tr('Mevcut veriler otomatik yedeklenecek ve seçilen yedekle değiştirilecek. Devam edilsin mi?'))
        if answer!=QMessageBox.StandardButton.Yes: return
        def perform():
            try:
                busy(lambda:self.s.restore_backup(path,password))
            except MissingAttachmentsError as exc:
                question=str(exc)+'\n\n'+tr('Yine de geri yüklensin mi? Bu ekler "Dosya bulunamadı" olarak görünecek.')
                if QMessageBox.question(self,tr('Eksik ek dosyaları'),question)!=QMessageBox.StandardButton.Yes: return
                busy(lambda:self.s.restore_backup(path,password,allow_missing=True))
            self.notified.clear()
            QMessageBox.information(self,tr('Geri yüklendi'),tr('Yedek geri yüklendi. Giriş parolanız değişmedi. Önceki durum data/backups klasörüne yedeklendi.'))
            self.show_page(self.page_index)
        self.run(perform)

    def check_deadlines(self,force=False):
        if not self.notifications or (not force and self.s.setting('deadline_alert')!='1'): return
        moment=stamp()
        pending=[]
        for task in self.s.tasks(mode='Açık'):
            for field,title in [('due_at',tr('Son tarih geçti')),('followup_at',tr('Takip zamanı'))]:
                key=(task['id'],field,task[field])
                if task[field] and task[field]<=moment and key not in self.notified:
                    self.notified.add(key)
                    pending.append(f"{title}: {task['title']} — {task['person_name'] or self.s.me()}")
        if pending:
            if self.page_index==0: self.show_page(0)
            lines=pending[:8]+([tr('…ve {count} uyarı daha (İşlerim ekranında görebilirsiniz).',count=len(pending)-8)] if len(pending)>8 else [])
            box=QMessageBox(QMessageBox.Icon.Warning,tr('İş Takibi Uyarısı'),'\n'.join(lines),QMessageBox.StandardButton.Ok,self)
            box.setInformativeText(tr('Uyarıyı kapatmak işi tamamlamaz. İşlerim ekranında durumu veya tarihi güncelleyin.'))
            box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            box.open()
            self.alert_box=box


ASSETS=Path(__file__).resolve().parent/'assets'   # logo and icon files, made by logo/make_logo.py


def svg_pixmap(path,width,ratio=None):
    """An SVG drawn `width` logical pixels wide; sharp on high-DPI screens unless `ratio` is given."""
    renderer=QSvgRenderer(str(path))
    if not renderer.isValid(): return QPixmap()
    app=QApplication.instance()
    ratio=ratio or (app.devicePixelRatio() if app else 1.0)
    size=renderer.defaultSize(); height=round(width*size.height()/size.width())
    image=QImage(round(width*ratio),round(height*ratio),QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter=QPainter(image); painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter,QRectF(0,0,image.width(),image.height())); painter.end()
    pixmap=QPixmap.fromImage(image); pixmap.setDevicePixelRatio(ratio)
    return pixmap


def logo_label(name,width,object_name):
    """A centred QLabel showing one of the SyncWork logo files."""
    logo=QLabel(); logo.setObjectName(object_name); logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
    pixmap=svg_pixmap(ASSETS/name,width); logo.setPixmap(pixmap); logo.setAccessibleName('SyncWork')
    logo.setMinimumHeight(round(pixmap.height()/pixmap.devicePixelRatio()))   # never squeezed (and cut) by the layout
    return logo


def app_icon():
    """The window and taskbar icon: the simple drawing up to 32 px, the detailed one above."""
    icon=QIcon()
    for size in (16,20,24,32,40,48,64,128,256):
        icon.addPixmap(svg_pixmap(ASSETS/('syncwork-icon-small.svg' if size<=32 else 'syncwork-icon.svg'),size,1.0))
    return icon


def configure_app(app):
    for font in ['segoeui.ttf','segoeuib.ttf']:
        path=Path('C:/Windows/Fonts')/font
        if path.exists(): QFontDatabase.addApplicationFont(str(path))
    app.setApplicationName('SyncWork')
    app.setWindowIcon(app_icon())
    app.setOrganizationName('Personal')
    app.setStyle('Fusion')
    app.setStyleSheet(STYLE)
    app.setQuitOnLastWindowClosed(False)
    apply_language(language())


_qt_translator=None


def apply_language(code):
    """Switch tr(), the default locale (dates, sizes) and Qt's own dialogs (buttons, file dialogs) to `code`."""
    global _qt_translator
    code=set_language(code)
    QLocale.setDefault(QLocale('tr_TR' if code=='tr' else 'en_GB'))
    app=QApplication.instance()
    if app is not None:
        if _qt_translator is not None:
            app.removeTranslator(_qt_translator)
            _qt_translator=None
        if code=='tr':
            translator=QTranslator(app)
            if translator.load('qtbase_tr',QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
                app.installTranslator(translator)
                _qt_translator=translator
    return code
