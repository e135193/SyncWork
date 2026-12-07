"""Google account connection and sync controls, kept separate from the main UI."""
import threading
import time

from PySide6.QtCore import QEvent, QObject, QTimer, Qt
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QVBoxLayout

from .calendar_store import CalendarStore
from .google_calendar import UserError, authorize, client_config, synchronize
from .i18n import tr


IDLE_SECONDS = 60   # an automatic sync waits until the keyboard and mouse have been quiet this long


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
    def __init__(self, window, automatic=True):
        super().__init__(window)
        self.window = window
        self.store = CalendarStore(window.s)
        self.running = False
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
        self.timer.stop(); self.retry.stop()

    def automatic(self):
        """The timer's sync; it never interrupts: while a dialog is open or the user is typing or clicking, it waits."""
        if not self.store.enabled() or not self.window.isVisible() or self.running:
            return
        if QApplication.activeModalWidget() or self.activity.idle() < IDLE_SECONDS:
            self.retry.start()
            return
        self.sync(automatic=True)

    def work(self, action, text):
        """The main window is modal-locked; network code receives no SQLite objects.
        Wait for completion before closing so no callback can outlive the vault.
        """
        if self.running:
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
        def perform():
            try:
                result['value'] = action()
            except UserError as exc:   # already translated and free of codes or URLs
                result['error'] = str(exc)
            except Exception:
                result['error'] = tr('Google işlemi tamamlanamadı. Kurulumu, internet bağlantısını ve hesap izinlerini kontrol edin.')
        timers = [self.window.timer, self.window.view_maker.timer]
        running = [timer for timer in timers if timer.isActive()]
        for timer in running:
            timer.stop()
        thread = threading.Thread(target=perform, daemon=True)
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
        if self.store.enabled():
            QTimer.singleShot(0, self, lambda: self.window.run(self.sync))

    def sync(self, automatic=False):
        if self.running or not self.store.enabled():
            return
        try:
            snapshot = self.store.snapshot()
            result = self.work(lambda: synchronize(snapshot), tr('Google takvimiyle toplantılar eşitleniyor…'))
            if result is None:
                return
            self.store.apply(snapshot, result)
            status = self.window.s.setting('google_sync_status', '')
            self.window.notify(status)
            if not automatic or result['imported'] or result['conflicts']:   # an automatic sync redraws only when something came in
                self.window.show_page(self.window.page_index)
            if result['error'] and not automatic:
                QMessageBox.warning(self.window, tr('Takvim eşitlemesi'), status)
        except Exception as exc:
            message = str(exc)
            self.window.s.set_setting('google_sync_status', message)
            if not automatic:
                QMessageBox.warning(self.window, tr('Takvim eşitlemesi'), message)
            else:
                self.window.notify(message)

    def disconnect(self):
        self.store.disconnect()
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
    layout.addWidget(label(tr('Aktifken uygulama açık ve kilitsiz olduğu sürece 5 dakikada bir eşitler; siz yazarken veya bir pencere açıkken araya girmez, bir dakikalık bir aradan sonra çalışır. Pasifken Google bağlantısı kurulmaz. Outlook aynı Google takvimindeki değişiklikleri gösterir.'), 'muted'))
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
