"""Sending e-mail through the user's own Google account (Gmail API), standard library only.

The sign-in is OAuth 2.0 for desktop apps with PKCE in the system browser, answered on a loopback listener on 127.0.0.1, with
the same kind of Google Cloud "Desktop app" client as the calendar sync (whose client is reused when it is connected). The
scopes are openid and email (to learn the address) and gmail.send, which can only send: SyncWork cannot read the mailbox.
Only the client and the refresh token are kept, in the encrypted vault's settings. The network work runs in a thread on plain
values, never on SQLite objects. The message (plain text and attachments) is built in memory and uploaded as one
message/rfc822 request whose body is read piece by piece, so the progress shows and Vazgeç stops it before Gmail has it;
nothing is written to a file. Gmail keeps the sent message in the Sent folder.
"""
import base64
import email.policy
import hashlib
import json
import mimetypes
import re
import secrets
import select
import socket
import time
import webbrowser
from email.message import EmailMessage
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

from .i18n import tr

AUTH = 'https://accounts.google.com/o/oauth2/v2/auth'
TOKEN = 'https://oauth2.googleapis.com/token'
SEND = 'https://gmail.googleapis.com/upload/gmail/v1/users/me/messages/send?uploadType=media'
SEND_SCOPE = 'https://www.googleapis.com/auth/gmail.send'   # send only; no access to the mailbox's messages
SCOPES = 'openid email ' + SEND_SCOPE
LIMIT_MB = 25                        # Gmail's attachment limit (a Workspace administrator may set another)
MAX_MESSAGE = 35 * 1024 * 1024       # the largest message the Gmail API's upload takes
SIGN_IN_SECONDS = 180                # how long the browser sign-in is waited for
TIMEOUT = 120                        # seconds per request (the upload of a large message included)
ADDRESS = re.compile(r'^[^@\s<>,;"]+@[^@\s<>,;"]+\.[^@\s<>,;".]+$')


class MailError(ValueError):
    """A translated message meant for the user (no tokens, codes of the sign-in or URLs)."""


class Cancelled(Exception):
    """The user stopped the sign-in or the sending."""


def client_file(path):
    """(client_id, client_secret) of a Google Cloud "Desktop app" OAuth client JSON file, checked as for the calendar."""
    from .google_calendar import client_config
    config = client_config(path)['installed']
    return config['client_id'], config['client_secret']


def addresses(text):
    """'Ali Yılmaz <ali@ornek.com>; veli@ornek.com' → ['ali@ornek.com', 'veli@ornek.com'] (each once); a malformed one is named."""
    found = []
    for part in re.split(r'[;,\n]', str(text or '')):
        part = part.strip()
        if not part:
            continue
        inner = re.search(r'<([^<>]*)>\s*$', part)
        address = (inner.group(1) if inner else part).strip()
        if not ADDRESS.match(address):
            raise MailError(tr('Geçersiz e-posta adresi: {address}', address=part))
        if address.lower() not in {a.lower() for a in found}:
            found.append(address)
    return found


def _problem(exc):
    try:
        return json.loads(exc.read() or b'{}')
    except (OSError, ValueError):
        return {}


def _reason(detail):
    """A short, safe reason from an error answer: its error code only (never a description, trace or URL)."""
    code = detail.get('error') if isinstance(detail, dict) else ''
    return str(code if isinstance(code, str) else '')[:60] or '?'


def token(client_id, client_secret, **fields):
    """The token endpoint: an authorization code or a refresh token in, {'access_token', 'refresh_token', …} out."""
    data = urlencode(dict(fields, client_id=client_id, **({'client_secret': client_secret} if client_secret else {}))).encode('ascii')
    request = Request(TOKEN, data=data, headers={'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'})
    try:
        with urlopen(request, timeout=TIMEOUT) as response:
            answer = json.loads(response.read())
    except HTTPError as exc:
        detail = _problem(exc)
        if fields.get('grant_type') == 'refresh_token' and detail.get('error') in ('invalid_grant', 'unauthorized_client'):
            raise MailError(tr('Google oturumunun süresi dolmuş veya izin geri alınmış. Ayarlar → E-posta Gönderimi’nden hesabı '
                               'yeniden bağlayın.')) from None
        raise MailError(tr('Google oturumu açılamadı ({reason}). Google Cloud istemcisini ve izinleri kontrol edin.',
                           reason=_reason(detail))) from None
    except (URLError, OSError, ValueError):
        raise MailError(tr('Google’a bağlanılamadı. İnternet bağlantısını kontrol edip tekrar deneyin.')) from None
    if not isinstance(answer, dict) or not answer.get('access_token'):
        raise MailError(tr('Google oturumu açılamadı ({reason}). Google Cloud istemcisini ve izinleri kontrol edin.', reason='?'))
    return answer


def call(method, url, access, data=None, headers=None):
    """One Gmail request (https only); the JSON answer ({} when empty)."""
    if not url.startswith('https://'):
        raise MailError(tr('E-posta gönderilemedi (kod {code}): {reason}', code=0, reason='https'))
    head = {'Accept': 'application/json', 'Authorization': 'Bearer ' + access}
    head.update(headers or {})
    try:
        with urlopen(Request(url, data=data, method=method, headers=head), timeout=TIMEOUT) as response:
            raw = response.read()
        return json.loads(raw) if raw else {}
    except HTTPError as exc:
        body = _problem(exc)
        detail = body.get('error') if isinstance(body.get('error'), dict) else {}
        text = json.dumps(body)
        if exc.code == 401:
            raise MailError(tr('Google oturumunun süresi dolmuş veya izin geri alınmış. Ayarlar → E-posta Gönderimi’nden hesabı '
                               'yeniden bağlayın.')) from None
        if 'SERVICE_DISABLED' in text or 'accessNotConfigured' in text:
            raise MailError(tr('Google Cloud projesinde Gmail API etkin değil. E-posta Kurulumu’ndaki gibi Gmail API’yi etkinleştirip '
                               'birkaç dakika sonra tekrar deneyin.')) from None
        if exc.code == 403 and ('SCOPE_INSUFFICIENT' in text or 'insufficientPermissions' in text):
            raise MailError(tr('Google, e-posta gönderme iznini vermedi. Hesabı yeniden bağlayıp “e-posta gönderme” iznini onaylayın.')) from None
        if exc.code == 413:
            raise MailError(tr('E-posta Gmail’in boyut sınırını aşıyor. Bazı ekleri çıkarıp tekrar deneyin.')) from None
        message = ' '.join(str(detail.get('message') or '').split())[:300]
        raise MailError(tr('E-posta gönderilemedi (kod {code}): {reason}', code=exc.code, reason=message or '?')) from None
    except (URLError, OSError, ValueError):
        raise MailError(tr('Google’a bağlanılamadı. İnternet bağlantısını kontrol edip tekrar deneyin.')) from None


def listen():
    """A listening socket for the sign-in's answer, on this computer only (127.0.0.1): (socket, port)."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):   # Windows: no other program can take the port over
            server.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        server.bind(('127.0.0.1', 0))
        server.listen(5)
    except OSError:
        server.close()
        raise MailError(tr('Oturum açma için bu bilgisayarda bir bağlantı noktası açılamadı.')) from None
    return server, server.getsockname()[1]


def _answer(conn, status, title, text=''):
    page = ('<!doctype html><meta charset="utf-8"><title>SyncWork</title>'
            '<body style="font-family:Segoe UI,Arial,sans-serif;margin:48px;color:#17324d">'
            f'<h2>{title}</h2><p>{text}</p>').encode('utf-8')
    head = f'HTTP/1.1 {status}\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {len(page)}\r\nConnection: close\r\n\r\n'
    try:
        conn.sendall(head.encode('ascii') + page)
    except OSError:
        pass


def _read_head(conn):
    data = b''
    while b'\r\n\r\n' not in data and len(data) < 16384:
        piece = conn.recv(4096)
        if not piece:
            break
        data += piece
    return data.decode('latin-1')


def wait_for_code(server, state, deadline, cancelled):
    """The authorization code the browser brings back to the listener; other requests (e.g. the favicon) are refused."""
    while True:
        if cancelled():
            raise Cancelled()
        left = deadline - time.monotonic()
        if left <= 0:
            raise MailError(tr('Google oturumu süresinde tamamlanmadı. Tarayıcıda hesabınızı seçip izinleri onaylayarak tekrar deneyin.'))
        ready, _, _ = select.select([server], [], [], min(1.0, left))
        if not ready:
            continue
        try:
            conn, _ = server.accept()
        except OSError:
            continue
        with conn:
            conn.settimeout(5)
            try:
                line = _read_head(conn).split('\r\n', 1)[0].split(' ')
            except OSError:
                continue
            target = urlsplit(line[1]) if len(line) >= 3 and line[0] == 'GET' else urlsplit('')
            query = {key: values[0] for key, values in parse_qs(target.query).items()}
            if target.path != '/' or not ({'code', 'error'} & set(query)) or \
                    not secrets.compare_digest(query.get('state', '').encode('utf-8'), state.encode('ascii')):
                _answer(conn, '404 Not Found', 'SyncWork')
                continue
            if 'error' in query:
                _answer(conn, '200 OK', tr('Google oturumu açılamadı.'), tr('SyncWork’e dönüp iletiyi okuyun.'))
                raise MailError(tr('Google oturumu tamamlanmadı ({reason}). İzinleri onaylayıp tekrar deneyin; şirket hesabıysa '
                                   'BT yöneticinizin uygulamaya izin vermesi gerekebilir.', reason=_reason(query)))
            _answer(conn, '200 OK', tr('Google oturumu açıldı.'), tr('Bu pencereyi kapatıp SyncWork’e dönebilirsiniz.'))
            return query['code']


def claims(id_token):
    """The claims of an ID token received straight from Google's token endpoint (over https, so not verified again)."""
    try:
        payload = str(id_token).split('.')[1]
        return json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)))
    except (IndexError, ValueError, TypeError):
        return {}


def authorize(client_id, client_secret, opener=webbrowser.open, cancelled=lambda: False, seconds=SIGN_IN_SECONDS):
    """Sign in in the system browser; the account to keep: {client_id, client_secret, refresh_token, address, name}."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).rstrip(b'=').decode('ascii')
    state = secrets.token_urlsafe(24)
    server, port = listen()
    redirect = f'http://127.0.0.1:{port}'   # desktop clients may use any loopback port
    try:
        url = AUTH + '?' + urlencode(dict(client_id=client_id, redirect_uri=redirect, response_type='code', scope=SCOPES,
                                          state=state, code_challenge=challenge, code_challenge_method='S256',
                                          access_type='offline', prompt='consent select_account'))
        if not opener(url):
            raise MailError(tr('Tarayıcı açılamadı.'))
        code = wait_for_code(server, state, time.monotonic() + seconds, cancelled)
    finally:
        server.close()
    tokens = token(client_id, client_secret, grant_type='authorization_code', code=code, redirect_uri=redirect, code_verifier=verifier)
    if SEND_SCOPE not in str(tokens.get('scope', '')).split():   # the consent screen lets each permission be left unticked
        raise MailError(tr('Google, e-posta gönderme iznini vermedi. Hesabı yeniden bağlayıp “e-posta gönderme” iznini onaylayın.'))
    if not tokens.get('refresh_token'):
        raise MailError(tr('Google oturumu açılamadı ({reason}). Google Cloud istemcisini ve izinleri kontrol edin.', reason='refresh_token'))
    person = claims(tokens.get('id_token'))
    return dict(client_id=client_id, client_secret=client_secret, refresh_token=tokens['refresh_token'],
                address=str(person.get('email') or ''), name=str(person.get('name') or ''))


def build(account, message, files):
    """The message as sent: plain text in UTF-8 and the attachments, in RFC 5322 form (bytes)."""
    mail = EmailMessage()
    if account.get('address'):
        mail['From'] = account['address']
    mail['To'] = ', '.join(message.get('to', []))
    if message.get('cc'):
        mail['Cc'] = ', '.join(message['cc'])
    mail['Subject'] = ' '.join(str(message.get('subject', '')).split())   # one line: a line break would start a new header
    mail.set_content(message.get('body', ''))
    for name, data in files:
        kind = mimetypes.guess_type(name)[0] or 'application/octet-stream'
        main, sub = kind.split('/', 1)
        mail.add_attachment(bytes(data), maintype=main, subtype=sub, filename=name)
    return mail.as_bytes(policy=email.policy.SMTP)


class Upload:
    """The request body read piece by piece by http.client: reports progress and stops the upload when cancelled."""
    def __init__(self, data, progress, cancelled):
        self.data, self.done, self.progress, self.cancelled = data, 0, progress, cancelled
    def read(self, size=-1):
        if self.cancelled():
            raise Cancelled()
        size = len(self.data) - self.done if size is None or size < 0 else size
        piece = self.data[self.done:self.done + size]
        self.done += len(piece)
        self.progress(self.done, len(self.data))
        return piece


def send(account, message, files, progress=lambda done, total: None, cancelled=lambda: False):
    """Send `message` ({'subject', 'body', 'to', 'cc'}; plain text) with `files` [(name, bytes)] from `account`.
    Returns the account to keep (with a new refresh token if Google gave one)."""
    raw = build(account, message, files)
    if len(raw) > MAX_MESSAGE:
        raise MailError(tr('E-posta Gmail’in boyut sınırını aşıyor. Bazı ekleri çıkarıp tekrar deneyin.'))
    if cancelled():
        raise Cancelled()
    tokens = token(account['client_id'], account.get('client_secret', ''), grant_type='refresh_token', refresh_token=account['refresh_token'])
    renewed = dict(account, refresh_token=tokens.get('refresh_token') or account['refresh_token'])
    answer = call('POST', SEND, tokens['access_token'], data=Upload(raw, progress, cancelled),
                  headers={'Content-Type': 'message/rfc822', 'Content-Length': str(len(raw))})
    if not answer.get('id'):
        raise MailError(tr('E-posta gönderilemedi (kod {code}): {reason}', code=200, reason='?'))
    return renewed
