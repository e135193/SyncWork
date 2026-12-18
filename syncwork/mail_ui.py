"""E-posta ile gönderme: the texts made from records, the compose window and the Settings section (Microsoft 365).

The network work (`mail.authorize`, `mail.send`) runs in a thread under a modal window with Vazgeç; it gets plain values
(the account, the text, the attachments' bytes) and nothing of the vault. The account, with its refresh token, is kept in
the vault's settings, so it is as encrypted as the rest of the data.
"""
import json
import threading

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QDialog, QFormLayout, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QPlainTextEdit, QProgressBar, QVBoxLayout, QWidget)

from . import mail
from .i18n import tr
from .service import KINDS, shown_date

ACCOUNT = 'mail_account'    # the connected account: JSON {client_id, tenant, refresh_token, address, name}
ADDRESS = 'mail_address'    # its address, a logged setting, so connecting and disconnecting show in the LOG
CLIENT = 'mail_client_id'   # the app registration's application (client) ID, kept after a disconnect
TENANT = 'mail_tenant'      # its tenant (directory) ID or domain; '' = any work or school account
RULE = '-' * 40             # between the tasks of a list


def account(s):
    """The connected account, or {} when none is."""
    try:
        data = json.loads(s.setting(ACCOUNT, '') or '{}')
    except ValueError:
        return {}
    return data if isinstance(data, dict) and data.get('refresh_token') else {}


# ---- the texts -------------------------------------------------------------------------------------------------------

def _fields(pairs):
    return '\n'.join(f'{name}: {value}' for name, value in pairs if str(value or '').strip())


def _section(title, text):
    text = str(text or '').strip()
    return f'{title}:\n{text}' if text else ''


def _list(title, lines):
    return f'{title}:\n' + '\n'.join(lines) if lines else ''


def _body(*parts):
    return '\n\n'.join(p for p in parts if p)


def _files(items, checked=True, source=None):
    """Attachments offered in the compose window (missing ones cannot be sent, so they are left out)."""
    return [dict(id=a['id'], name=a['name'], size=a['size'], description=a.get('description') or '', checked=checked,
                 source=source(a) if source else '') for a in items if not a.get('missing')]


def _file_lines(items):
    return [f'- {a["name"]}' + (f' — {a["description"]}' if a.get('description') else '') for a in items if not a.get('missing')]


def _email(s, person):
    row = s.get('people', person) if person else None
    return [row['email']] if row and row.get('email') else []


def _task_line(s, t):
    """One task in a list: title — status — responsible — due."""
    return f'- {t["title"]} — {tr(t["status"])} — {t["person_name"] or s.me()} — {shown_date(t["due_at"]) or tr("Tarihsiz")}'


def task_text(s, t):
    from .ui import percent
    status = tr(t['status']) + (f' ({percent(t["progress"])})' if t['status'] == 'Devam ediyor' and t['progress'] else '')
    return _body(_fields([
        (tr('İş'), t['title']), (tr('Durum'), status), (tr('Öncelik'), tr(t['priority'])),
        (tr('Projeler'), ', '.join((t['project_name'] or '').splitlines())), (tr('Disiplin'), tr(t['area']) if t['area'] else ''),
        (tr('İş türü'), tr(t['kind'])), (tr('Sorumlu personel'), t['person_name'] or s.me()),
        (tr('Son tamamlanma'), shown_date(t['due_at'])), (tr('Çalışma planı'), shown_date(t['planned_at'])),
        (tr('Takip zamanı'), shown_date(t['followup_at'])), (tr('Kaynak toplantı'), t['meeting_title']),
        (tr('Açılış'), shown_date(t['created_at'])), (tr('Kapanış'), shown_date(t['completed_at']))]),
        _section(tr('Açıklama'), t['description']), _section(tr('Çözüm'), t['resolution']),
        _list(tr('Ekler'), _file_lines(s.attachments(task=t['id']))))


def task_mail(s, idents):
    """One task, or several chosen in a list (their attachments then offered, not ticked)."""
    rows = {t['id']: t for t in s.tasks()}
    tasks = [rows[i] for i in idents if i in rows]
    if not tasks:
        raise ValueError(tr('Kayıt bulunamadı.'))
    one = len(tasks) == 1
    files = [f for t in tasks for f in _files(s.attachments(task=t['id']), one, None if one else (lambda a, t=t: t['title']))]
    return dict(subject=tasks[0]['title'] if one else tr('{count} iş', count=len(tasks)),
                body=('\n\n' + RULE + '\n\n').join(task_text(s, t) for t in tasks),
                to=_email(s, tasks[0]['person_id']) if one and tasks[0]['kind'] == KINDS[1] else [], files=files)


def meeting_mail(s, ident):
    m = s.get('meetings', ident)
    if not m:
        raise ValueError(tr('Kayıt bulunamadı.'))
    projects = [r['name'] for r in s.rows('SELECT p.name FROM meeting_projects mp JOIN projects p ON p.id=mp.project_id WHERE mp.meeting_id=? ORDER BY p.name', (ident,))]
    people = s.rows('SELECT p.* FROM people p JOIN meeting_people mp ON mp.person_id=p.id WHERE mp.meeting_id=? ORDER BY p.name', (ident,))
    end = str(m.get('end_at') or '')
    if m.get('all_day'):
        time = tr('Tüm gün')
    elif end[:10] == m['meeting_date'] and len(end) > 10:
        time = f'{m["meeting_time"]}–{end[11:16]}'
    else:
        time = m['meeting_time'] + (f' – {shown_date(end)}' if end else '')
    notes = ['- ' + n['body'].strip().replace('\n', '\n  ') for n in s.notes(meeting=ident) if n['body'].strip()]
    tasks = [_task_line(s, t) for t in s.tasks() if t['meeting_id'] == ident]
    attached = s.attachments(meeting=ident)
    body = _body(_fields([(tr('Toplantı'), m['title']), (tr('Tarih'), shown_date(m['meeting_date'])), (tr('Saat'), time),
                          (tr('Konum'), m['location']), (tr('Projeler'), ', '.join(projects)),
                          (tr('Katılımcılar'), ', '.join(p['name'] for p in people))]),
                 _section(tr('Gündem'), m['agenda']), _section(tr('Toplantı Notları'), m['meeting_notes']),
                 _section(tr('Yapılacaklar'), m['todos']), _list(tr('Bilgi Notları'), notes),
                 _list(tr('Bağlantılı İşler'), tasks), _list(tr('Ekler'), _file_lines(attached)))
    return dict(subject=f'{m["title"]} — {shown_date(m["meeting_date"])}', body=body,
                to=[p['email'] for p in people if p['email']], files=_files(attached))


def project_mail(s, ident):
    from .ui import first_line
    p = s.get('projects', ident)
    if not p:
        raise ValueError(tr('Kayıt bulunamadı.'))
    tasks = s.tasks(project=ident)
    ongoing = [_task_line(s, t) for t in tasks if t['status'] != 'Tamamlandı']
    done = [_task_line(s, t) for t in tasks if t['status'] == 'Tamamlandı']
    meetings = [f'- {shown_date(m["meeting_date"])} — {m["title"]}' for m in s.meetings(project=ident)]
    attached = s.project_attachments(ident)
    def source(a):   # where a file of the project's tasks, meetings and notes comes from
        if a['task_id']: return tr('İş: ') + (a['task_title'] or '')
        if a['meeting_id']: return tr('Toplantı: ') + (a['meeting_title'] or '')
        if a['note_id']: return tr('Bilgi notu: ') + first_line(a['note_body'] or '')
        return ''
    own = [a for a in attached if a['project_id']]
    body = _body(_fields([(tr('Proje'), p['name']), (tr('Durum'), tr('Aktif') if p['active'] else tr('Pasif')),
                          (tr('Başlangıç tarihi'), shown_date(p.get('start_date'))), (tr('Bitiş tarihi'), shown_date(p.get('end_date')))]),
                 _section(tr('Açıklama'), p['description']),
                 _list(tr('Açık İşler ({count})', count=len(ongoing)), ongoing), _list(tr('Tamamlanan İşler ({count})', count=len(done)), done),
                 _list(tr('Toplantılar'), meetings), _list(tr('Ekler'), _file_lines(own)))
    files = _files(own) + _files([a for a in attached if not a['project_id']], False, source)
    return dict(subject=tr('Proje: {name}', name=p['name']), body=body, to=[], files=files)


def note_mail(s, ident):
    from .ui import first_line
    n = s.get('notes', ident)
    if not n:
        raise ValueError(tr('Kayıt bulunamadı.'))
    projects = [r['name'] for r in s.rows('SELECT p.name FROM note_projects np JOIN projects p ON p.id=np.project_id WHERE np.note_id=? ORDER BY p.name', (ident,))]
    meeting = s.get('meetings', n['meeting_id']) if n['meeting_id'] else None
    attached = s.attachments(note=ident)
    body = _body(_fields([(tr('Projeler'), ', '.join(projects)),
                          (tr('Kaynak toplantı'), f'{meeting["title"]} — {shown_date(meeting["meeting_date"])}' if meeting else '')]),
                 n['body'].strip(), _list(tr('Ekler'), _file_lines(attached)))
    return dict(subject=first_line(n['body']) or tr('Bilgi notu'), body=body, to=[], files=_files(attached))


def person_mail(s, ident):
    """To a person: their open tasks, e.g. as a reminder."""
    p = s.get('people', ident)
    if not p:
        raise ValueError(tr('Kayıt bulunamadı.'))
    tasks = [_task_line(s, t) for t in s.tasks(person=ident, mode='Açık')]
    body = _body(tr('Merhaba {name},', name=p['name']),
                 _list(tr('Sorumlu olduğunuz açık işler'), tasks) if tasks else tr('Sorumlu olduğunuz açık iş yok.'))
    return dict(subject=tr('Açık işler'), body=body, to=[p['email']] if p['email'] else [], files=[])


BUILDERS = {'tasks': task_mail, 'meetings': lambda s, ids: meeting_mail(s, ids[0]), 'projects': lambda s, ids: project_mail(s, ids[0]),
            'notes': lambda s, ids: note_mail(s, ids[0]), 'people': lambda s, ids: person_mail(s, ids[0])}


# ---- the windows -----------------------------------------------------------------------------------------------------

def wait(window, parent, title, text, work):
    """Run work(progress, cancelled) in a thread under a modal window whose Vazgeç stops it. Its value; None when it was
    cancelled or failed (a failure is shown). The window's alert and drawing timers pause meanwhile."""
    from .ui import button, format_size, label
    class Box(QDialog):   # Esc stops the work; the window closes itself once the thread has ended
        def reject(self): stop()
        def closeEvent(self, event): event.ignore()
    box = Box(parent); box.setObjectName('mail_wait'); box.setWindowTitle(title)
    box.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
    layout = QVBoxLayout(box)
    message = label(text); message.setMinimumWidth(440); layout.addWidget(message)
    bar = QProgressBar(); bar.setRange(0, 0); bar.setTextVisible(False); layout.addWidget(bar)
    state, result = {'done': 0, 'total': 0, 'stop': False}, {}
    def stop():
        state['stop'] = True
        message.setText(tr('Vazgeçiliyor…')); cancel.setEnabled(False)
    cancel = button(tr('Vazgeç'), stop)
    row = QHBoxLayout(); row.addStretch(); row.addWidget(cancel); layout.addLayout(row)
    def run():
        try:
            result['value'] = work(lambda done, total: state.update(done=done, total=total), lambda: state['stop'])
        except mail.Cancelled:
            pass
        except mail.MailError as exc:   # translated, without tokens or addresses of the sign-in
            result['error'] = str(exc)
        except Exception:
            result['error'] = tr('E-posta işlemi tamamlanamadı. İnternet bağlantısını ve ayarları kontrol edip tekrar deneyin.')
    thread = threading.Thread(target=run, daemon=True)
    def tick():
        if state['total'] and not state['stop']:
            bar.setRange(0, 1000); bar.setValue(int(state['done'] * 1000 / state['total']))
            message.setText(tr('Ekler gönderiliyor… {done} / {total}', done=format_size(state['done']), total=format_size(state['total'])))
        if not thread.is_alive():
            box.done(QDialog.DialogCode.Accepted)
    poll = QTimer(box); poll.setInterval(100); poll.timeout.connect(tick)
    paused = [timer for timer in (window.timer, window.view_maker.timer) if timer.isActive()]
    for timer in paused:
        timer.stop()
    thread.start(); poll.start()
    try:
        box.exec()
        thread.join()
    finally:
        for timer in paused:
            timer.start()
        box.deleteLater()
    if result.get('error'):
        QMessageBox.warning(parent, title, result['error'])
    return result.get('value')


def pick_people(parent, s, field):
    """Kişi Seç…: tick people from the People list (those with an e-mail address); the field keeps any other address."""
    from .ui import button, label
    people = s.rows("SELECT name,email FROM people WHERE email<>'' ORDER BY active DESC, name")
    if not people:
        QMessageBox.information(parent, tr('Kişi Seç'), tr('Personel listesinde e-posta adresi olan kişi yok. Adresleri Personel ekranından ekleyin.'))
        return
    known = {p['email'].lower() for p in people}
    try:
        typed = mail.addresses(field.text())
    except mail.MailError:
        typed = []
    chosen = {a.lower() for a in typed}
    dialog = QDialog(parent); dialog.setObjectName('mail_people'); dialog.setWindowTitle(tr('Kişi Seç')); dialog.resize(460, 520)
    layout = QVBoxLayout(dialog)
    search = QLineEdit(); search.setPlaceholderText(tr('Ad veya e-posta ara')); layout.addWidget(search)
    names = QListWidget(); layout.addWidget(names, 1)
    for p in people:
        item = QListWidgetItem(f'{p["name"]} <{p["email"]}>')
        item.setData(Qt.ItemDataRole.UserRole, p['email'])
        item.setCheckState(Qt.CheckState.Checked if p['email'].lower() in chosen else Qt.CheckState.Unchecked)
        names.addItem(item)
    names.itemClicked.connect(lambda item: item.setCheckState(Qt.CheckState.Unchecked if item.checkState() == Qt.CheckState.Checked else Qt.CheckState.Checked))
    from .service import folded
    search.textChanged.connect(lambda text: [names.item(i).setHidden(folded(text) not in folded(names.item(i).text())) for i in range(names.count())])
    row = QHBoxLayout(); row.addStretch()
    row.addWidget(button(tr('Seçimi Uygula'), dialog.accept, True)); row.addWidget(button(tr('Vazgeç'), dialog.reject)); layout.addLayout(row)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    ticked = [names.item(i).text() for i in range(names.count()) if names.item(i).checkState() == Qt.CheckState.Checked]
    field.setText('; '.join([a for a in typed if a.lower() not in known] + ticked))


class Compose(QDialog):
    """The compose window: Kimden, Kime, Bilgi, Konu, the text made from the record (editable) and its attachments to
    tick; Gönder sends it from the connected Microsoft 365 account."""
    def __init__(self, window, parent, draft, sender):
        super().__init__(parent)
        from .ui import allow_maximize, button, format_size, label, shortcut
        allow_maximize(self)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setObjectName('mail_compose'); self.setWindowTitle(tr('E-posta Gönder')); self.resize(780, 680)
        self.window_, self.sender_, self.sent = window, sender, [False]   # sent: a list, readable after exec() deleted the window
        own = sender.get('address', '').lower()
        layout = QVBoxLayout(self)
        layout.addWidget(label(tr('E-posta Gönder'), 'subheading'))
        form = QFormLayout(); layout.addLayout(form)
        form.addRow(tr('Kimden'), label(f'{sender.get("name", "")} <{sender.get("address", "")}>'.strip()))
        def addresses_row(name, values):
            field = QLineEdit('; '.join(v for v in values if v.lower() != own)); field.setObjectName(name)
            field.setPlaceholderText(tr('ad@ornek.com; ikinci@ornek.com'))
            row = QWidget(); line = QHBoxLayout(row); line.setContentsMargins(0, 0, 0, 0)
            line.addWidget(field, 1); line.addWidget(button(tr('Kişi Seç…'), lambda: pick_people(self, window.s, field)))
            return field, row
        self.to, row = addresses_row('mail_to', draft.get('to', [])); form.addRow(tr('Kime'), row)
        self.cc, row = addresses_row('mail_cc', []); form.addRow(tr('Bilgi'), row)
        self.subject = QLineEdit(draft.get('subject', '')); self.subject.setObjectName('mail_subject'); form.addRow(tr('Konu'), self.subject)
        self.body = QPlainTextEdit(draft.get('body', '')); self.body.setObjectName('mail_body')
        layout.addWidget(self.body, 2)
        self.files = QListWidget(); self.files.setObjectName('mail_files')
        for f in draft.get('files', []):
            text = f'{f["name"]}  ({format_size(f["size"])})' + (f'  — {f["source"]}' if f.get('source') else '')
            item = QListWidgetItem(text); item.setData(Qt.ItemDataRole.UserRole, f)
            item.setToolTip(f['description'] or f['name'])
            item.setCheckState(Qt.CheckState.Checked if f['checked'] else Qt.CheckState.Unchecked)
            self.files.addItem(item)
        self.total = label('', 'muted')
        if self.files.count():   # as tall as its rows (at most six), leaving the room to the text
            rows = min(self.files.count(), 6)
            self.files.setMaximumHeight(self.files.sizeHintForRow(0) * rows + 2 * self.files.frameWidth() + 8)
            layout.addWidget(label(tr('Ekler'), 'subheading')); layout.addWidget(self.files); layout.addWidget(self.total)
        self.files.itemChanged.connect(lambda *_: self.count())
        layout.addWidget(label(tr('E-posta şifresiz gönderilir: alıcılar ve posta sunucuları metni ve ekleri okuyabilir. '
                                  'Gönderilen e-posta Outlook’taki Gönderilmiş Öğeler klasöründe de görünür.'), 'muted'))
        send = button(tr('Gönder'), self.send, True)   # objectName 'primary' styles it; tests find it by its text
        close = button(tr('Vazgeç'), self.reject)
        row = QHBoxLayout(); row.addStretch(); row.addWidget(send); row.addWidget(close); layout.addLayout(row)
        shortcut(self, 'Ctrl+Return', self.send)
        send.setToolTip(tr('Gönder (Ctrl+Enter)'))
        self.count()
        self.start = self.state()

    def chosen(self):
        return [self.files.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.files.count())
                if self.files.item(i).checkState() == Qt.CheckState.Checked]

    def count(self):
        from .ui import format_size
        chosen = self.chosen(); size = sum(f['size'] for f in chosen)
        text = tr('Seçili ekler: {count} • {size}', count=len(chosen), size=format_size(size))
        if size > mail.LIMIT_MB * 1024 * 1024:
            text += '\n' + tr('Toplam {limit} MB’ı aşıyor; posta sunucusu e-postayı reddedebilir.', limit=mail.LIMIT_MB)
        self.total.setText(text)

    def state(self):
        return (self.to.text(), self.cc.text(), self.subject.text(), self.body.toPlainText(), [f['id'] for f in self.chosen()])

    def reject(self):
        if self.sent[0] or self.state() == self.start or QMessageBox.question(
                self, tr('E-posta Gönder'), tr('E-posta gönderilmeden kapatılsın mı?'),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            super().reject()

    def send(self):
        s = self.window_.s
        try:
            to, cc = mail.addresses(self.to.text()), mail.addresses(self.cc.text())
            if not to:
                raise mail.MailError(tr('Kime alanına en az bir e-posta adresi yazın.'))
            files = [(f['name'], s.attachment_data(f['id'])) for f in self.chosen()]
        except Exception as exc:
            QMessageBox.warning(self, tr('E-posta gönderilemedi'), str(exc)); return
        message = dict(subject=self.subject.text().strip(), body=self.body.toPlainText(), to=to, cc=cc)
        sender = account(s) or self.sender_
        renewed = wait(self.window_, self, tr('E-posta Gönder'), tr('E-posta gönderiliyor…'),
                       lambda progress, cancelled: mail.send(sender, message, files, progress, cancelled))
        if not renewed:
            return
        self.sent[0] = True
        self.window_.run(lambda: s.set_setting(ACCOUNT, json.dumps(renewed)))   # the renewed sign-in for the next e-mail
        self.window_.notify(tr('E-posta gönderildi: {count} alıcı', count=len(to) + len(cc)))
        self.accept()


def compose(window, parent, kind, idents):
    """Open the compose window for records of `kind` ('tasks', 'meetings', 'projects', 'notes', 'people'); True if sent."""
    sender = account(window.s)
    if not sender:
        QMessageBox.information(parent, tr('E-posta hesabı bağlı değil'),
                                tr('E-posta göndermek için önce Ayarlar → E-posta Gönderimi bölümünden Microsoft 365 hesabınızı bağlayın.'))
        return False
    try:
        draft = BUILDERS[kind](window.s, list(idents))
    except ValueError as exc:
        QMessageBox.warning(parent, tr('E-posta Gönder'), str(exc))
        return False
    dialog = Compose(window, parent, draft, sender)
    sent = dialog.sent
    dialog.exec()
    return sent[0]


# ---- Settings → E-posta Gönderimi ------------------------------------------------------------------------------------

def connect(window, client_id, tenant):
    client_id, tenant = mail.settings(client_id, tenant)
    value = wait(window, window, tr('Microsoft Hesabını Bağla'),
                 tr('Tarayıcıda Microsoft 365 hesabınızı seçip izinleri onaylayın. Bu pencere en fazla 3 dakika bekler.'),
                 lambda progress, cancelled: mail.authorize(client_id, tenant, cancelled=cancelled))
    if not value:
        return
    s = window.s
    s.each(lambda pair: s.set_setting(*pair), [(CLIENT, client_id), (TENANT, '' if tenant == mail.DEFAULT_TENANT else tenant),
                                               (ACCOUNT, json.dumps(value)), (ADDRESS, value['address'])])
    window.notify(tr('E-posta hesabı bağlandı: {address}', address=value['address']))
    window.show_page(window.page_index)


def disconnect(window):
    if QMessageBox.question(window, tr('Bağlantıyı Kaldır'), tr('Microsoft 365 hesabının bağlantısı kaldırılsın mı? E-posta göndermek için hesabı yeniden bağlamanız gerekir.'),
                            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
        return
    s = window.s
    if window.run(lambda: s.each(lambda pair: s.set_setting(*pair), [(ACCOUNT, ''), (ADDRESS, '')]) or True):
        window.show_page(window.page_index)


def show_help(window):
    from PySide6.QtCore import QUrl
    from .i18n import language
    from .ui import MANUAL_DIR, button, manual_browser
    box = QDialog(window); box.setWindowTitle(tr('E-posta Kurulumu')); box.resize(850, 650)
    layout = QVBoxLayout(box); browser = manual_browser()
    url = QUrl.fromLocalFile(str(MANUAL_DIR / (language() + '.html'))); url.setFragment('email-setup'); browser.setSource(url)
    layout.addWidget(browser); layout.addWidget(button(tr('Kapat'), box.accept)); box.exec()


def add_settings(window, layout):
    from .ui import button, label
    s = window.s
    sender = account(s)
    layout.addWidget(label(tr('E-posta Gönderimi (Microsoft 365)'), 'subheading'))
    layout.addWidget(label(tr('Bağlı hesap: {address}', address=sender.get('address') or '—') if sender else tr('Bağlı hesap yok.'), 'muted'))
    form = QFormLayout()
    client = QLineEdit(s.setting(CLIENT, '')); client.setObjectName('mail_client_id')
    client.setPlaceholderText('00000000-0000-0000-0000-000000000000'); client.setMaximumWidth(420)
    tenant = QLineEdit(s.setting(TENANT, '')); tenant.setObjectName('mail_tenant'); tenant.setMaximumWidth(420)
    tenant.setPlaceholderText(tr('Dizin (kiracı) kimliği veya alan adı'))
    form.addRow(tr('Uygulama (istemci) kimliği'), client); form.addRow(tr('Kiracı'), tenant)
    layout.addLayout(form)
    row = QHBoxLayout()
    join = button(tr('Microsoft Hesabını Bağla'), lambda: window.run(lambda: connect(window, client.text(), tenant.text()))); join.setObjectName('mail_connect')
    row.addWidget(join)
    leave = button(tr('Bağlantıyı Kaldır'), lambda: disconnect(window)); leave.setObjectName('mail_disconnect'); leave.setEnabled(bool(sender))
    row.addWidget(leave)
    row.addWidget(button(tr('E-posta Kurulumu'), lambda: show_help(window)))
    row.addStretch(); layout.addLayout(row)
    layout.addWidget(label(tr('İşleri, toplantıları, projeleri, bilgi notlarını ve eklerini Microsoft 365 hesabınızdan e-postayla gönderir '
                              '(pencerelerdeki E-posta ile Gönder düğmesi ve listelerin sağ tık menüsü). Oturum tarayıcıda açılır: parolanız '
                              'SyncWork’e girmez, yalnızca oturum anahtarı şifreli veritabanında saklanır. Kurulum için bir kez Microsoft '
                              'Entra’da uygulama kaydı gerekir; E-posta Kurulumu adım adım anlatır.'), 'muted'))
