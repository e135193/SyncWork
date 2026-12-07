"""Google Calendar transport and deterministic meeting reconciliation.

Network work runs on plain snapshots, never on the live SQLite connection. Only
title, location and start/end times leave the vault. Notes, files and participants
stay local. Google invitations and recurring instances are imported read-only.
"""
from __future__ import annotations

import json
from functools import partial
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from .i18n import tr
from .service import LOCAL_TZ

SCOPES = ['https://www.googleapis.com/auth/calendar.events',
          'https://www.googleapis.com/auth/calendar.calendarlist.readonly']
TOKEN_URI = 'https://oauth2.googleapis.com/token'
AUTH_URI = 'https://accounts.google.com/o/oauth2/auth'
API = 'https://www.googleapis.com/calendar/v3'
UNTITLED = 'Başlıksız toplantı'   # stored for events without a title; not translated, so it never changes with the language


class UserError(ValueError):
    """A translated message meant for the user; other exceptions are shown as a generic message."""


class CalendarError(UserError):
    def __init__(self, status=0):
        self.status = status
        super().__init__(tr('Google takvim işlemi başarısız (kod {code}). Bağlantıyı ve hesap izinlerini kontrol edin.', code=status))


def libraries():
    try:
        from google.auth.transport.requests import AuthorizedSession, Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        return AuthorizedSession, Request, Credentials, InstalledAppFlow
    except ImportError as exc:
        raise UserError(tr('Google bağlantısı için Kurulum.bat dosyasını yeniden çalıştırın.')) from exc


def client_config(path):
    try:
        raw = Path(path).read_text(encoding='utf-8-sig')
        config = json.loads(raw)['installed']
        if not config.get('client_id', '').endswith('.apps.googleusercontent.com') or not config.get('client_secret'):
            raise ValueError()
        # Never send credentials to endpoints supplied by an imported file.
        return {'installed': {'client_id': config['client_id'], 'client_secret': config['client_secret'],
                              'auth_uri': AUTH_URI, 'token_uri': TOKEN_URI,
                              'redirect_uris': ['http://localhost']}}
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise UserError(tr('Google Cloud masaüstü uygulaması istemci JSON dosyasını seçin.')) from exc


def authorize(config):
    """System-browser OAuth with PKCE; only a loopback listener, with a bounded wait."""
    *_, InstalledAppFlow = libraries()
    flow = InstalledAppFlow.from_client_config(config, SCOPES, autogenerate_code_verifier=True)
    flow.oauth2session.request = partial(flow.oauth2session.request, timeout=30)
    try:
        credentials = flow.run_local_server(host='127.0.0.1', port=0, open_browser=True,
            timeout_seconds=180, authorization_prompt_message='',
            success_message='SyncWork: Google authorization received. You can close this window.',
            prompt='consent select_account', access_type='offline')
        if not credentials.refresh_token or not credentials.has_scopes(SCOPES):
            raise ValueError()
        client = GoogleCalendar(json.loads(credentials.to_json()))
        try:
            calendars = client.calendars()
            account = next(c['id'] for c in calendars if c.get('primary'))
            return dict(credentials=client.credentials_data(), calendars=calendars, account=account)
        finally:
            client.close()
    except Exception as exc:
        # OAuth exceptions can include codes/URLs; never expose their raw contents.
        raise UserError(tr('Google bağlantısı tamamlanamadı. İzinleri, test kullanıcısını ve internet bağlantısını kontrol edip tekrar deneyin.')) from exc


class GoogleCalendar:
    def __init__(self, credentials):
        AuthorizedSession, Request, Credentials, _ = libraries()
        credentials = dict(credentials, token_uri=TOKEN_URI)
        self.credentials = Credentials.from_authorized_user_info(credentials, SCOPES)
        self.session = AuthorizedSession(self.credentials, refresh_timeout=30)

    def credentials_data(self):
        return json.loads(self.credentials.to_json())

    def close(self):
        self.session.close()

    def request(self, method, path, params=None, body=None, etag=None):
        try:
            response = self.session.request(method, API + path, params=params, json=body,
                headers={'If-Match': etag} if etag else {}, timeout=30, allow_redirects=False)
            if not 200 <= response.status_code < 300:
                raise CalendarError(response.status_code)
            return response.json() if response.content else {}
        except CalendarError:
            raise
        except Exception as exc:
            raise CalendarError() from exc

    def pages(self, path, params):
        result = []
        params = dict(params)
        for _ in range(100):
            page = self.request('GET', path, params)
            result.extend(page.get('items', []))
            if not page.get('nextPageToken'):
                return result
            params['pageToken'] = page['nextPageToken']
        raise UserError(tr('Takvim çok büyük; daha küçük bir takvim seçin.'))

    def calendars(self):
        return self.pages('/users/me/calendarList', {'maxResults': 250})

    def path(self, calendar, event=None):
        base = '/calendars/' + quote(calendar, safe='') + '/events'
        return base + '/' + quote(event, safe='') if event else base

    def events(self, calendar, start, end):
        # A bounded full window also detects changed recurring occurrences. Known
        # events outside this window are fetched individually by reconcile().
        return self.pages(self.path(calendar), dict(singleEvents='true', showDeleted='true',
            timeMin=start, timeMax=end, maxResults=2500, timeZone='Europe/Istanbul'))

    def get(self, calendar, event):
        try:
            return self.request('GET', self.path(calendar, event))
        except CalendarError as exc:
            if exc.status in (404, 410):
                return None
            raise

    def insert(self, calendar, event, payload):
        return self.request('POST', self.path(calendar), {'sendUpdates': 'none'}, dict(payload, id=event))

    def patch(self, calendar, event, payload, etag):
        if not etag:
            raise CalendarError(412)
        return self.request('PATCH', self.path(calendar, event), {'sendUpdates': 'none'}, payload, etag)


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def instant(text):
    value = datetime.fromisoformat(text.replace('Z', '+00:00'))
    if value.tzinfo is None:
        raise ValueError('missing time zone')
    return value.astimezone(LOCAL_TZ).replace(tzinfo=None).isoformat(timespec='minutes')


def remote_fields(event):
    if event.get('status') == 'cancelled':
        return {'calendar_cancelled': 1}
    start, end = event['start'], event['end']
    all_day = 'date' in start
    first = start['date'] if all_day else instant(start['dateTime'])
    last = end['date'] if all_day else instant(end['dateTime'])
    if last <= first:
        raise ValueError('invalid duration')
    return dict(title=event.get('summary') or UNTITLED, location=event.get('location', ''),
                meeting_date=first[:10], meeting_time='' if all_day else first[11:],
                end_at=last, all_day=int(all_day), calendar_cancelled=0)


def local_fields(meeting):
    if meeting.get('calendar_cancelled'):
        return {'calendar_cancelled': 1}
    all_day = bool(meeting.get('all_day'))
    day = meeting['meeting_date']
    start = datetime.fromisoformat(day + 'T' + (meeting['meeting_time'] or '09:00'))
    end = meeting.get('end_at') or ((start + timedelta(days=1)).date().isoformat() if all_day
                                  else (start + timedelta(hours=1)).isoformat(timespec='minutes'))
    return dict(title=meeting['title'], location=meeting['location'], meeting_date=day,
                meeting_time='' if all_day else start.strftime('%H:%M'), end_at=end,
                all_day=int(all_day), calendar_cancelled=0)


def event_payload(fields):
    if fields.get('calendar_cancelled'):
        raise ValueError('cancelled local record')
    if fields['all_day']:
        start = {'date': fields['meeting_date']}
        end = {'date': fields['end_at'][:10]}
    else:
        start = {'dateTime': fields['meeting_date'] + 'T' + fields['meeting_time'] + ':00+03:00', 'timeZone': 'Europe/Istanbul'}
        end = {'dateTime': fields['end_at'] + ':00+03:00', 'timeZone': 'Europe/Istanbul'}
    return dict(summary=fields['title'], location=fields['location'], start=start, end=end)


def editable(event):
    # Never update an invitation/series or send messages to its attendees.
    return (not event.get('recurringEventId') and not event.get('recurrence')
            and not event.get('attendees') and event.get('organizer', {}).get('self', False)
            and event.get('eventType', 'default') == 'default')


def reconcile(snapshot, client):
    """Return acknowledged operations even after a partial network failure.

    Reservations are durable before this runs. Deterministic insert IDs and a
    three-way comparison make retries safe after a remote commit/local failure.
    Deletions in SyncWork leave tombstones; Google cancellations retain local notes.
    """
    result = {'changes': [], 'error': '', 'imported': 0, 'uploaded': 0, 'conflicts': 0}
    calendar = snapshot['calendar_id']
    try:
        events = {e['id']: e for e in client.events(calendar, snapshot['start'], snapshot['end'])}
        links = {r['event_id']: r for r in snapshot['links']}
        for event_id, link in links.items():
            if link['meeting_id'] is None:
                continue
            remote = events.get(event_id)
            if remote is None:
                remote = client.get(calendar, event_id)
            local = local_fields(snapshot['meetings'][link['meeting_id']])
            base = json.loads(link['baseline']) if link['baseline'] else None
            if remote is None and base is None and link['origin'] == 'local':
                try:
                    remote = client.insert(calendar, event_id, event_payload(local))
                except CalendarError as exc:
                    if exc.status != 409:
                        raise
                    remote = client.get(calendar, event_id)
                    if remote is None:
                        raise
                result['uploaded'] += 1
            if remote is None:
                remote = {'id': event_id, 'status': 'cancelled'}
            fields = remote_fields(remote)
            change = dict(event_id=event_id, fields=None, baseline=link['baseline'], conflict='')
            if local == fields:
                change['baseline'] = canonical(fields)
            elif base is not None and fields == base:
                if editable(remote) and not local.get('calendar_cancelled'):
                    try:
                        updated = client.patch(calendar, event_id, event_payload(local), remote.get('etag'))
                    except CalendarError as exc:
                        if exc.status != 412:
                            raise
                        change['conflict'] = canonical(client.get(calendar, event_id) or {'id': event_id, 'status': 'cancelled'})
                    else:
                        change.update(fields=remote_fields(updated), baseline=canonical(remote_fields(updated)))
                        result['uploaded'] += 1
                else:
                    change['conflict'] = canonical(remote)
            elif local == base or (base is None and link['origin'] == 'remote'):
                change.update(fields=fields, baseline=canonical(fields))
                result['imported'] += 1
            else:
                change['conflict'] = canonical(remote)
            if change['conflict']:
                result['conflicts'] += 1
            result['changes'].append(change)
        for event_id, event in events.items():
            if event_id in links or event.get('status') == 'cancelled' or event.get('eventType', 'default') != 'default':
                continue
            fields = remote_fields(event)
            result['changes'].append(dict(event_id=event_id, fields=fields, baseline=canonical(fields), conflict=''))
            result['imported'] += 1
    except Exception as exc:
        result['error'] = str(exc) if isinstance(exc, CalendarError) else tr('Eşitleme tamamlanamadı; kaydedilen ilerleme korunur. Tekrar deneyin.')
    return result


def synchronize(snapshot):
    client = GoogleCalendar(snapshot['credentials'])
    try:
        result = reconcile(snapshot, client)
        result['credentials'] = client.credentials_data()
        return result
    finally:
        client.close()
