"""Sending e-mail through the user's own Microsoft 365 account (Microsoft Graph), standard library only.

The sign-in is OAuth 2.0 with PKCE in the system browser, answered on a loopback listener on this computer: SyncWork never
sees the password and keeps only the refresh token, in the encrypted vault's settings. The network work runs in a thread on
plain values, never on SQLite objects. Attachments go from memory to Graph, never through a file: a draft is created, files
under 3 MB are added in one request each, larger ones through an upload session (pieces under 4 MB, sent without the
Authorization header, as Graph requires), then the draft is sent and Graph keeps it in Sent Items. A failed or cancelled
send deletes the draft again.
"""
import base64
import hashlib
import json
import re
import secrets
import select
import socket
import time
import webbrowser
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from urllib.request import Request, urlopen

from .i18n import tr

LOGIN = 'https://login.microsoftonline.com/{tenant}/oauth2/v2.0/'
GRAPH = 'https://graph.microsoft.com/v1.0'
SCOPES = 'offline_access User.Read Mail.ReadWrite Mail.Send'   # Mail.ReadWrite: drafts and their attachments; Mail.Send: sending
DEFAULT_TENANT = 'organizations'   # any work or school account; an app registered for one organization needs its tenant
SMALL = 3 * 1024 * 1024            # attachments under this go in one request; larger ones through an upload session
PIECE = 12 * 320 * 1024            # upload-session pieces: 3.75 MiB, under Graph's 4 MB
MAX_ATTACHMENT = 150 * 1024 * 1024 # Graph's largest attachment
LIMIT_MB = 35                      # Exchange Online's default message size limit (an administrator may raise it)
SIGN_IN_SECONDS = 180              # how long the browser sign-in is waited for
TIMEOUT = 60                       # seconds per request
GUID = re.compile(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')
TENANT = re.compile(r'^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$')
ADDRESS = re.compile(r'^[^@\s<>,;"]+@[^@\s<>,;"]+\.[^@\s<>,;".]+$')


class MailError(ValueError):
    """A translated message meant for the user (no tokens, codes of the sign-in or URLs)."""


class Cancelled(Exception):
    """The user stopped the sign-in or the sending."""


def settings(client_id, tenant):
    """The application (client) ID and tenant typed in Settings, checked: (client_id, tenant)."""
    client_id, tenant = str(client_id or '').strip(), str(tenant or '').strip() or DEFAULT_TENANT
    if not GUID.match(client_id):
        raise MailError(tr('Uygulama (istemci) kimliğini, Microsoft Entra’daki uygulama kaydında gösterildiği gibi '
                           '00000000-0000-0000-0000-000000000000 biçiminde yazın.'))
    if not TENANT.match(tenant):
        raise MailError(tr('Kiracı olarak dizin (kiracı) kimliğini veya şirketinizin alan adını yazın.'))
    return client_id, tenant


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


def _reason(detail):
    """A short, safe reason from an error answer: its error code and any AADSTS number (never the trace or a URL)."""
    parts = [str(detail.get('error') or '')[:60]] + re.findall(r'AADSTS\d+', str(detail.get('error_description') or ''))[:1]
    return ', '.join(p for p in parts if p) or '?'


def _problem(exc):
    try:
        return json.loads(exc.read() or b'{}')
    except (OSError, ValueError):
        return {}


def token(client_id, tenant, **fields):
    """The token endpoint: an authorization code or a refresh token in, {'access_token', 'refresh_token', …} out."""
    data = urlencode(dict(fields, client_id=client_id, scope=SCOPES)).encode('ascii')
    request = Request(LOGIN.format(tenant=quote(tenant, safe='')) + 'token', data=data,
                      headers={'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'})
    try:
        with urlopen(request, timeout=TIMEOUT) as response:
            answer = json.loads(response.read())
    except HTTPError as exc:
        detail = _problem(exc)
        if fields.get('grant_type') == 'refresh_token' and detail.get('error') in ('invalid_grant', 'interaction_required'):
            raise MailError(tr('Microsoft oturumunun süresi dolmuş veya oturum geri alınmış. Ayarlar → E-posta Gönderimi’nden '
                               'hesabı yeniden bağlayın.')) from None
        raise MailError(tr('Microsoft oturumu açılamadı ({reason}). Uygulama kaydını, kiracıyı ve izinleri kontrol edin.',
                           reason=_reason(detail))) from None
    except (URLError, OSError, ValueError):
        raise MailError(tr('Microsoft’a bağlanılamadı. İnternet bağlantısını kontrol edip tekrar deneyin.')) from None
    if not isinstance(answer, dict) or not answer.get('access_token'):
        raise MailError(tr('Microsoft oturumu açılamadı ({reason}). Uygulama kaydını, kiracıyı ve izinleri kontrol edin.', reason='?'))
    return answer


def call(method, url, access=None, body=None, data=None, headers=None):
    """One Graph request (https only): JSON `body` or raw `data`; the JSON answer ({} when empty)."""
    if not url.startswith('https://'):
        raise MailError(tr('E-posta gönderilemedi: Microsoft 365 beklenmeyen bir adres bildirdi.'))
    head = {'Accept': 'application/json'}
    if access:
        head['Authorization'] = 'Bearer ' + access
    if body is not None:
        data = json.dumps(body).encode('utf-8')
        head['Content-Type'] = 'application/json'
    head.update(headers or {})
    try:
        with urlopen(Request(url, data=data, method=method, headers=head), timeout=TIMEOUT) as response:
            raw = response.read()
        return json.loads(raw) if raw else {}
    except HTTPError as exc:
        detail = _problem(exc).get('error') or {}
        code = str(detail.get('code') or '') if isinstance(detail, dict) else ''
        if exc.code == 413 or code == 'ErrorMessageSizeExceeded':
            raise MailError(tr('E-posta, posta sunucusunun boyut sınırını aşıyor. Bazı ekleri çıkarıp tekrar deneyin.')) from None
        if exc.code == 401:
            raise MailError(tr('Microsoft oturumunun süresi dolmuş veya oturum geri alınmış. Ayarlar → E-posta Gönderimi’nden '
                               'hesabı yeniden bağlayın.')) from None
        if exc.code == 403:
            raise MailError(tr('Microsoft 365 bu işleme izin vermedi. Uygulama kaydında Mail.ReadWrite ve Mail.Send izinlerinin '
                               'verildiğini kontrol edip hesabı yeniden bağlayın.')) from None
        message = ' '.join(str(detail.get('message') or '').split())[:300] if isinstance(detail, dict) else ''
        raise MailError(tr('E-posta gönderilemedi (kod {code}): {reason}', code=exc.code, reason=message or code or '?')) from None
    except (URLError, OSError, ValueError):
        raise MailError(tr('Microsoft 365’e bağlanılamadı. İnternet bağlantısını kontrol edip tekrar deneyin.')) from None


def listen():
    """Listening sockets for the sign-in's answer, on this computer only: 127.0.0.1 and, on the same port if it can be had,
    ::1 (a browser may try either for localhost). (sockets, port)."""
    sockets = []
    try:
        for family, host in ((socket.AF_INET, '127.0.0.1'), (socket.AF_INET6, '::1')):
            server = socket.socket(family, socket.SOCK_STREAM)
            try:
                if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):   # Windows: no other program can take the port over
                    server.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                server.bind((host, sockets[0].getsockname()[1] if sockets else 0))
                server.listen(5)
                sockets.append(server)
            except OSError:
                server.close()
                if not sockets:
                    raise
        return sockets, sockets[0].getsockname()[1]
    except OSError:
        for server in sockets:
            server.close()
        raise MailError(tr('Oturum açma için bu bilgisayarda bir bağlantı noktası açılamadı.')) from None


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


def wait_for_code(sockets, state, deadline, cancelled):
    """The authorization code the browser brings back to the listener; other requests (e.g. the favicon) are refused."""
    while True:
        if cancelled():
            raise Cancelled()
        left = deadline - time.monotonic()
        if left <= 0:
            raise MailError(tr('Microsoft oturumu süresinde tamamlanmadı. Tarayıcıda hesabınızı seçip izinleri onaylayarak tekrar deneyin.'))
        ready, _, _ = select.select(sockets, [], [], min(1.0, left))
        for server in ready:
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
                if target.path != '/' or not ({'code', 'error'} & set(query)) or not secrets.compare_digest(query.get('state', '').encode('utf-8'), state.encode('ascii')):
                    _answer(conn, '404 Not Found', 'SyncWork')
                    continue
                if 'error' in query:
                    _answer(conn, '200 OK', tr('Microsoft oturumu açılamadı.'), tr('SyncWork’e dönüp iletiyi okuyun.'))
                    raise MailError(tr('Microsoft oturumu tamamlanmadı ({reason}). İzinleri onaylayıp tekrar deneyin; kuruluşunuz '
                                       'izin vermiyorsa BT yöneticinizden uygulama için yönetici onayı isteyin.', reason=_reason(query)))
                _answer(conn, '200 OK', tr('Microsoft oturumu açıldı.'), tr('Bu pencereyi kapatıp SyncWork’e dönebilirsiniz.'))
                return query['code']


def authorize(client_id, tenant, opener=webbrowser.open, cancelled=lambda: False, seconds=SIGN_IN_SECONDS):
    """Sign in in the system browser; the account to keep: {client_id, tenant, refresh_token, address, name}."""
    client_id, tenant = settings(client_id, tenant)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).rstrip(b'=').decode('ascii')
    state = secrets.token_urlsafe(24)
    sockets, port = listen()
    redirect = f'http://localhost:{port}'   # registered as http://localhost: Microsoft ignores the port of a localhost address
    try:
        url = LOGIN.format(tenant=quote(tenant, safe='')) + 'authorize?' + urlencode(dict(
            client_id=client_id, response_type='code', redirect_uri=redirect, response_mode='query', scope=SCOPES,
            state=state, code_challenge=challenge, code_challenge_method='S256', prompt='select_account'))
        if not opener(url):
            raise MailError(tr('Tarayıcı açılamadı.'))
        code = wait_for_code(sockets, state, time.monotonic() + seconds, cancelled)
    finally:
        for server in sockets:
            server.close()
    tokens = token(client_id, tenant, grant_type='authorization_code', code=code, redirect_uri=redirect, code_verifier=verifier)
    if not tokens.get('refresh_token'):
        raise MailError(tr('Microsoft oturumu açılamadı ({reason}). Uygulama kaydını, kiracıyı ve izinleri kontrol edin.', reason='offline_access'))
    me = call('GET', GRAPH + '/me?$select=displayName,mail,userPrincipalName', tokens['access_token'])
    return dict(client_id=client_id, tenant=tenant, refresh_token=tokens['refresh_token'],
                address=me.get('mail') or me.get('userPrincipalName') or '', name=me.get('displayName') or '')


def send(account, message, files, progress=lambda done, total: None, cancelled=lambda: False):
    """Send `message` ({'subject', 'body', 'to', 'cc'}; plain text) with `files` [(name, bytes)] from `account`.
    Returns the account with its renewed refresh token, to be kept for the next time."""
    for name, data in files:
        if len(data) > MAX_ATTACHMENT:
            raise MailError(tr('“{name}” 150 MB’tan büyük; e-postayla gönderilemez.', name=name))
    tokens = token(account['client_id'], account['tenant'], grant_type='refresh_token', refresh_token=account['refresh_token'])
    renewed = dict(account, refresh_token=tokens.get('refresh_token') or account['refresh_token'])
    access = tokens['access_token']
    people = lambda items: [{'emailAddress': {'address': address}} for address in items]
    draft = call('POST', GRAPH + '/me/messages', access, {
        'subject': message.get('subject', ''), 'body': {'contentType': 'Text', 'content': message.get('body', '')},
        'toRecipients': people(message.get('to', [])), 'ccRecipients': people(message.get('cc', []))})
    if not draft.get('id'):
        raise MailError(tr('E-posta gönderilemedi (kod {code}): {reason}', code=201, reason='?'))
    base = GRAPH + '/me/messages/' + quote(draft['id'], safe='')
    total, done = sum(len(data) for _, data in files), 0
    def check():
        if cancelled():
            raise Cancelled()
    try:
        for name, data in files:
            check()
            if len(data) < SMALL:
                call('POST', base + '/attachments', access, {'@odata.type': '#microsoft.graph.fileAttachment', 'name': name,
                                                             'contentBytes': base64.b64encode(data).decode('ascii')})
                done += len(data); progress(done, total)
                continue
            session = call('POST', base + '/attachments/createUploadSession', access,
                           {'AttachmentItem': {'attachmentType': 'file', 'name': name, 'size': len(data)}})
            upload = str(session.get('uploadUrl') or '')
            for start in range(0, len(data), PIECE):
                check()
                piece = data[start:start + PIECE]
                call('PUT', upload, data=piece, headers={'Content-Type': 'application/octet-stream',   # pre-authorized: no token
                                                         'Content-Range': f'bytes {start}-{start + len(piece) - 1}/{len(data)}'})
                done += len(piece); progress(done, total)
        check()
        call('POST', base + '/send', access, data=b'')
    except BaseException:
        try:
            call('DELETE', base, access)   # leave no half-made draft behind
        except Exception:
            pass
        raise
    return renewed
