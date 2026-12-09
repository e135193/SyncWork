"""Google account connection and sync controls, kept separate from the main UI."""
import threading
import time

from PySide6.QtCore import QEvent, QObject, QTimer, Qt, Signal
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QMessageBox,
                               QProgressBar, QVBoxLayout)

from .calendar_store import CalendarStore
from .google_calendar import UserError, authorize, client_config, synchronize
from .i18n import tr
from .service import now, shown_date


IDLE_SECONDS = 60   # an automatic sync waits until the keyboard and mouse have been quiet this long
WORKER = {'thread': None}   # the background sync's thread: it may outlive a locked window, and no new sync starts before it ends
OK, BUSY, PROBLEM, IDLE = '#2bc0b1', '#f2c14e', '#ff8f80', '#8fa3b8'   # colours of the sidebar line's dot


def attempt(action, result):
    """Run `action` (on any thread); put its value, or a message fit for the user, into `result`."""
    try:
        result['value'] = action()
    except UserError as exc:   # already translated and free of codes or URLs
        result['error'] = str(exc)
    except Exception:
        result['error'] = tr('Google işlemi tamamlanamadı. Kurulumu, internet bağlantısını ve hesap izinlerini kontrol edin.')


class Activity(QObject):
    """Remembers when the user last typed, clicked or scrolled anywhere in the application."""
    EVENTS = {QEvent.Type.KeyPress, QEvent.Type.MouseButtonPress, QEvent.Type.Wheel}

    def __init__(self, parent):
        super().__init__(parent)
        self.last = time.monotonic()
        QApplication.instance().installEventFilter(self)

    def idle(self):
        return time.monotonic() - self.last

    def eventFilter(self, watched, event):
        if event.type() in self.EVENTS:
            self.last = time.monotonic()
        return False


class CalendarController(QObject):
    changed = Signal()   # a sync started or ended, or the switch changed: the sidebar line redraws

    def __init__(self, window, automatic=True):
        super().__init__(window)
        self.window = window
        self.store = CalendarStore(window.s)
        self.running = False   # the modal wait window (Google sign-in) is open
        self.job = None        # the background sync: its thread, snapshot and result
        self.error = ''        # why this session's last sync failed ('' after one that succeeded)
        self.waiting = QTimer(self)   # checks whether the background sync has ended and its result can be saved
        self.waiting.setInterval(250); self.waiting.timeout.connect(self.finish)
        self.activity = Activity(self)
        self.timer = QTimer(self)
        self.timer.setInterval(5 * 60 * 1000)
        self.timer.timeout.connect(self.automatic)
        self.retry = QTimer(self)   # a sync put off while the user was busy runs again a little later
        self.retry.setSingleShot(True); self.retry.setInterval(30 * 1000)
        self.retry.timeout.connect(self.automatic)
        if automatic:
            self.timer.start()
            QTimer.singleShot(5000, self, self.automatic)

    def stop(self):
        """Lock or exit: a sync still on the network is left to end, but its result is not saved (the next one repeats it safely)."""
        self.timer.stop(); self.retry.stop(); self.waiting.stop()
        self.job = None

    def busy(self):
        thread = WORKER['thread']
        return self.running or self.job is not None or bool(thread and thread.is_alive())

    def automatic(self):
        """The timer's sync; it never interrupts: while a dialog is open or the user is typing or clicking, it waits."""
        if not self.store.enabled() or not self.window.isVisible() or self.busy():
            return
        if QApplication.activeModalWidget() or self.activity.idle() < IDLE_SECONDS:
            self.retry.start()
            return
        self.sync(automatic=True)

    def work(self, action, text):
        """A modal wait window for the Google sign-in; network code receives no SQLite objects.
        Wait for completion before closing so no callback can outlive the vault.
        """
        if self.busy():
            return None
        class Wait(QDialog):
            def reject(self):
                pass
            def closeEvent(self, event):
                event.ignore()
        self.running = True
        box = Wait(self.window)
        box.setWindowTitle(tr('Takvim eşitlemesi'))
        box.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        layout = QVBoxLayout(box)
        message = QLabel(text); message.setWordWrap(True); message.setMinimumWidth(420); layout.addWidget(message)
        bar = QProgressBar(); bar.setRange(0, 0); layout.addWidget(bar)
        result = {}
        timers = [self.window.timer, self.window.view_maker.timer]
        running = [timer for timer in timers if timer.isActive()]
        for timer in running:
            timer.stop()
        thread = threading.Thread(target=attempt, args=(action, result), daemon=True)
        thread.start()
        poll = QTimer(box); poll.setInterval(100)
        poll.timeout.connect(lambda: thread.is_alive() or box.accept()); poll.start()
        try:
            box.exec()
            thread.join()
        finally:
            self.running = False
            for timer in running:
                timer.start()
            box.deleteLater()
        if result.get('error'):
            raise ValueError(result['error'])
        return result.get('value')

    def connect(self):
        from .ui import Form, combo
        path, _ = QFileDialog.getOpenFileName(self.window, tr('Google OAuth istemci dosyasını seçin'), '', 'JSON (*.json)')
        if not path:
            return
        config = client_config(path)
        result = self.work(lambda: authorize(config), tr('Tarayıcıda Google hesabınıza giriş yapıp takvim izinlerini verin. Bu pencere en fazla 3 dakika bekler.'))
        if not result:
            return
        calendars = [c for c in result['calendars'] if c.get('accessRole') in ('owner', 'writer')]
        if not calendars:
            raise ValueError(tr('Yazılabilir Google takvimi bulunamadı.'))
        dialog = Form(tr('Eşitlenecek Google takvimi'), self.window, 620)
        dialog.resize(620, 300)
        dialog.form.addRow(tr('Hesap'), QLabel(result['account']))
        previous = self.store.config().get('calendar_id')
        choices = combo([(c.get('summary', c['id']), c['id']) for c in calendars], previous or result['account'])
        dialog.form.addRow(tr('Takvim'), choices)
        def save():
            calendar = next(c for c in calendars if c['id'] == choices.currentData())
            elsewhere = self.store.linked_elsewhere(result['account'], calendar['id'])
            if elsewhere and QMessageBox.question(dialog, tr('Başka takvime geç'),
                    tr('{count} toplantı başka bir Google hesabı veya takvimiyle eşitlenmişti. Bu takvime geçilirse o bağlantılar silinir: etkinlikler eski takvimde olduğu gibi kalır, eşitleme kapanır ve yeniden açıldığında toplantılar bu takvime gönderilir. Devam edilsin mi?', count=elsewhere),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                raise ValueError(tr('Takvim değiştirilmedi.'))
            self.store.connect(result['account'], calendar, result['credentials'], replace=bool(elsewhere))
        dialog.on_save = save
        if dialog.exec():
            self.window.show_page(self.window.page_index)

    def toggle(self, enabled, checkbox):
        try:
            if enabled:
                if not self.store.config().get('credentials'):
                    raise ValueError(tr('Önce Google hesabını bağlayın.'))
                answer = QMessageBox.question(self.window, tr('Takvim eşitlemesini aktifleştir'),
                    tr('Son 1 yıl ve gelecek 2 yıldaki toplantıların başlık, konum ve başlangıç/bitiş bilgileri seçilen Google takvimiyle çift yönlü eşitlenecek. Önceden eşitlenen kayıtlar tarih aralığı dışında da izlenir. Özel notlar, ekler ve katılımcı listesi gönderilmez. Devam edilsin mi?'),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
                if answer != QMessageBox.StandardButton.Yes:
                    enabled = False
            self.store.set_enabled(enabled)
        except Exception as exc:
            QMessageBox.warning(self.window, tr('Takvim eşitlemesi'), str(exc))
        checkbox.blockSignals(True); checkbox.setChecked(self.store.enabled()); checkbox.blockSignals(False)
        self.changed.emit()
        if self.store.enabled():
            QTimer.singleShot(0, self, lambda: self.window.run(self.sync))

    def sync(self, automatic=False):
        """Synchronize in the background: the sidebar shows it and the window stays usable. Network code gets only the snapshot."""
        if self.busy() or not self.store.enabled():
            return
        try:
            snapshot = self.store.snapshot()
        except Exception as exc:
            self.failed(str(exc), automatic)
            return
        result = {}
        thread = threading.Thread(target=attempt, args=(lambda: synchronize(snapshot), result), daemon=True)
        self.job = dict(thread=thread, snapshot=snapshot, result=result, automatic=automatic)
        WORKER['thread'] = thread
        thread.start()
        self.waiting.start()
        self.changed.emit()

    def finish(self):
        """Save the ended sync's result once no dialog is open: one may be editing a meeting."""
        job = self.job
        if job is None:
            self.waiting.stop()
            return
        if job['thread'].is_alive() or QApplication.activeModalWidget():
            return
        self.waiting.stop()
        self.job = None
        automatic = job['automatic']
        try:
            if 'error' in job['result']:
                raise ValueError(job['result']['error'])
            result = job['result']['value']
            self.store.apply(job['snapshot'], result)
        except Exception as exc:
            self.failed(str(exc), automatic)
            return
        self.error = result['error']
        self.changed.emit()
        status = self.window.s.setting('google_sync_status', '')
        if not automatic:
            self.window.notify(status)
        if not automatic or result['imported'] or result['conflicts']:   # an automatic sync redraws only when something came in
            self.window.show_page(self.window.page_index)
        if result['error'] and not automatic:
            QMessageBox.warning(self.window, tr('Takvim eşitlemesi'), status)

    def failed(self, message, automatic):
        self.error = message
        self.changed.emit()
        self.window.s.set_setting('google_sync_status', message)
        if not automatic:
            QMessageBox.warning(self.window, tr('Takvim eşitlemesi'), message)

    def disconnect(self):
        self.store.disconnect()
        self.changed.emit()
        self.window.show_page(self.window.page_index)

    def conflicts(self):
        from .ui import button, fill_table, selected, table
        dialog = QDialog(self.window); dialog.setWindowTitle(tr('Eşitleme çakışmaları')); dialog.resize(900, 480)
        layout = QVBoxLayout(dialog)
        explanation = QLabel(tr('İki tarafta değişen kayıtlar otomatik ezilmez. Google sürümünü alın veya yerel sürümü sonraki eşitlemede gönderin. Davetler, tekrarlayan toplantılar ve iptaller için Google sürümünü kullanın.'))
        explanation.setWordWrap(True); layout.addWidget(explanation)
        grid = table([tr('Toplantı'), tr('Yerel başlangıç'), tr('Google başlangıç'), tr('Google başlığı')])
        layout.addWidget(grid)
        def refresh():
            import json
            from .google_calendar import remote_fields
            rows = []
            for row in self.store.conflicts():
                local = self.window.s.get('meetings', row['meeting_id'])
                remote = remote_fields(json.loads(row['conflict']))
                rows.append((row['meeting_id'], [row['title'], local['meeting_date'] + ' ' + local['meeting_time'],
                    tr('İptal edildi') if remote.get('calendar_cancelled') else remote['meeting_date'] + ' ' + remote['meeting_time'], remote.get('title', '')]))
            fill_table(grid, rows)
        def choose(use_google):
            ident = selected(grid)
            if ident is not None:
                self.window.run(lambda: self.store.resolve(ident, use_google)); refresh()
        actions = QHBoxLayout()
        actions.addWidget(button(tr('Google sürümünü kullan'), lambda: choose(True)))
        actions.addWidget(button(tr('Yerel sürümü gönder'), lambda: choose(False)))
        actions.addWidget(button(tr('Kapat'), dialog.accept)); layout.addLayout(actions)
        refresh(); dialog.exec(); self.window.show_page(self.window.page_index)


class SyncStatus(QFrame):
    """The sidebar's calendar sync line while sync is on: running, the last sync, a failure, conflicts. A click syncs now."""
    def __init__(self, controller):
        super().__init__()
        self.setObjectName('sync_status')
        self.controller = controller
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 9, 15, 9); layout.setSpacing(3)
        self.title = QLabel(objectName='sync_title')
        self.detail = QLabel(objectName='sync_detail'); self.detail.setWordWrap(True)
        self.bar = QProgressBar(objectName='sync_bar'); self.bar.setRange(0, 0); self.bar.setTextVisible(False); self.bar.setFixedHeight(3)
        for item in (self.title, self.detail, self.bar):
            layout.addWidget(item)
        controller.changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        controller, store = self.controller, self.controller.store
        running = controller.job is not None
        self.setVisible(running or store.enabled())
        if self.isHidden():
            return
        last = controller.window.s.setting('google_sync_time', '')
        conflicts = len(store.conflicts())
        if running:
            colour, text = BUSY, tr('Eşitleniyor…')
        elif controller.error:
            colour, text = PROBLEM, tr('Eşitlenemedi')
        elif last:
            colour, text = OK, tr('Son eşitleme {time}', time=last[11:] if last[:10] == now().date().isoformat() else shown_date(last))
        else:
            colour, text = IDLE, tr('Henüz eşitlenmedi.')
        if conflicts and not running:
            colour, text = PROBLEM, text + '\n' + tr('Çakışma: {count}', count=conflicts)
        self.title.setText(f'<span style="color:{colour}">●</span>&nbsp; ' + tr('Takvim Eşitleme'))
        self.detail.setText(text)
        self.detail.setStyleSheet(f'color: {PROBLEM};' if colour == PROBLEM else '')
        self.bar.setVisible(running)
        status = controller.window.s.setting('google_sync_status', '')
        self.setToolTip('\n'.join(filter(None, [controller.error or status, tr('Şimdi eşitlemek için tıklayın.')])))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.controller.window.run(self.controller.sync)


def add_settings(window, layout):
    from .ui import button, label, manual_browser
    controller = window.calendar_sync
    store = controller.store
    config = store.config()
    layout.addWidget(label(tr('Mail / Takvim Senkronizasyonu'), 'subheading'))
    enabled = QCheckBox(tr('Senkronizasyon aktif (Google Takvim / Outlook)'))
    enabled.setObjectName('google_sync_enabled'); enabled.setChecked(store.enabled())
    enabled.toggled.connect(lambda value: controller.toggle(value, enabled))
    layout.addWidget(enabled)
    layout.addWidget(label(tr('Aktifken uygulama açık ve kilitsiz olduğu sürece 5 dakikada bir arka planda eşitler ve durumunu sol menüde gösterir; siz yazarken veya bir pencere açıkken başlamaz, bir dakikalık bir aradan sonra çalışır. Pasifken Google bağlantısı kurulmaz. Outlook aynı Google takvimindeki değişiklikleri gösterir.'), 'muted'))
    layout.addWidget(label(tr('Bağlı hesap: {account} • Takvim: {calendar}', account=config.get('account', '—'), calendar=config.get('calendar_name', '—')), 'muted'))
    layout.addWidget(label(window.s.setting('google_sync_status', tr('Henüz eşitlenmedi.')), 'muted'))
    row = QHBoxLayout()
    row.addWidget(button(tr('Google Hesabını Bağla'), lambda: window.run(controller.connect)))
    sync = button(tr('Şimdi Eşitle'), controller.sync); sync.setEnabled(store.enabled()); row.addWidget(sync)
    disconnect = button(tr('Bağlantıyı Kaldır'), controller.disconnect); disconnect.setEnabled(bool(config)); row.addWidget(disconnect)
    row.addWidget(button(tr('Çakışmaları İncele'), controller.conflicts)); row.addStretch(); layout.addLayout(row)
    def help_():
        from PySide6.QtCore import QUrl
        from .ui import MANUAL_DIR
        from .i18n import language
        box = QDialog(window); box.setWindowTitle(tr('Google Takvim Kurulumu')); box.resize(850, 650)
        lay = QVBoxLayout(box); browser = manual_browser()
        url = QUrl.fromLocalFile(str(MANUAL_DIR / (language() + '.html'))); url.setFragment('google-calendar'); browser.setSource(url)
        lay.addWidget(browser); lay.addWidget(button(tr('Kapat'), box.accept)); box.exec()
    layout.addWidget(button(tr('Google Takvim Kurulumu'), help_), 0, Qt.AlignmentFlag.AlignLeft)
    layout.addWidget(label(tr('Google’dan iptal edilen toplantılar notları korunarak işaretlenir. SyncWork’ten silmek Google etkinliğini silmez. Davet ve seri değişikliklerini Outlook/Google üzerinden yapın.'), 'muted'))
