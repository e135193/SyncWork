"""Main-thread persistence for calendar sync; all account data stays in the vault."""
import json
import uuid
from datetime import timedelta

from .google_calendar import canonical, editable, local_fields, remote_fields
from .i18n import tr
from .service import LOCAL_TZ, now, stamp

SOURCE = 'Google Takvim'   # how changes made by synchronization are marked in the change log


class CalendarStore:
    def __init__(self, service):
        self.s = service

    def config(self):
        return json.loads(self.s.setting('google_calendar', '{}'))

    def enabled(self):
        return self.s.setting('google_sync_enabled', '0') == '1'

    def linked_elsewhere(self, account, calendar_id):
        """How many meetings are linked to another account or calendar than this one."""
        return self.s.db.execute('SELECT COUNT(*) FROM google_links WHERE account<>? OR calendar_id<>?',
                                 (account, calendar_id)).fetchone()[0]

    def connect(self, account, calendar, credentials, replace=False):
        """Remember the account and calendar. Links to another account or calendar block this unless `replace`:
        then they are forgotten (their events stay in the old calendar) and sync is switched off, so turning it on
        again shows what will be sent. Reconnecting the same calendar keeps the links, so nothing is sent twice."""
        elsewhere = self.linked_elsewhere(account, calendar['id'])
        if elsewhere and not replace:
            raise ValueError(tr('Mevcut eşitleme bağlantıları başka hesaba veya takvime ait. Aynı hesap ve takvimi seçin.'))
        with self.s.vault.transaction():
            if elsewhere:
                self.s.db.execute('DELETE FROM google_links WHERE account<>? OR calendar_id<>?', (account, calendar['id']))
                self.s._log_setting('google_sync_enabled', self.s.setting('google_sync_enabled', '0'), '0')
                self.s.db.execute("INSERT OR REPLACE INTO settings VALUES ('google_sync_enabled','0')")
            self._log_calendar(calendar.get('summary', calendar['id']))
            self.s.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', ('google_calendar', canonical(dict(
                account=account, calendar_id=calendar['id'], calendar_name=calendar.get('summary', calendar['id']), credentials=credentials))))

    def _log_calendar(self, name):
        """Log that the connected calendar changed (to '' when disconnected)."""
        old = self.config().get('calendar_name', '')
        if old != name:
            self.s._log('Güncellendi', 'Ayar', None, 'Google Takvim', [{'f': 'google_calendar', 'o': old, 'n': name}])

    def set_enabled(self, enabled):
        if enabled and not self.config().get('credentials'):
            raise ValueError(tr('Önce Google hesabını bağlayın.'))
        self.s.set_setting('google_sync_enabled', '1' if enabled else '0')

    def disconnect(self):
        with self.s.vault.transaction():
            self._log_calendar('')
            self.s._log_setting('google_sync_enabled', self.s.setting('google_sync_enabled', '0'), '0')
            self.s.db.execute("DELETE FROM settings WHERE key='google_calendar'")
            self.s.db.execute("INSERT OR REPLACE INTO settings VALUES ('google_sync_enabled','0')")
        # Links remain so reconnecting cannot create duplicate events.

    def snapshot(self):
        config = self.config()
        if not self.enabled() or not config.get('credentials'):
            raise ValueError(tr('Takvim eşitlemesi pasif.'))
        account, calendar = config['account'], config['calendar_id']
        moment = now().replace(tzinfo=LOCAL_TZ)
        first, last = moment - timedelta(days=365), moment + timedelta(days=730)
        meetings = {m['id']: m for m in self.s.rows('SELECT * FROM meetings')}
        # Reserve immutable event IDs before network IO, including on retries.
        with self.s.vault.transaction():
            linked = {r[0] for r in self.s.db.execute('SELECT meeting_id FROM google_links')}
            for ident, meeting in meetings.items():
                if ident not in linked and not meeting['calendar_cancelled'] and first.date().isoformat() <= meeting['meeting_date'] <= last.date().isoformat():
                    self.s.db.execute('INSERT INTO google_links(account,calendar_id,event_id,meeting_id,origin) VALUES (?,?,?,?,?)',
                                      (account, calendar, uuid.uuid4().hex, ident, 'local'))
        links = self.s.rows('SELECT * FROM google_links WHERE account=? AND calendar_id=?', (account, calendar))
        return dict(config, meetings=meetings, links=links, start=first.isoformat(), end=last.isoformat())

    def _apply_fields(self, ident, fields):
        before = self.s._snapshot('meetings', ident)
        if fields.get('calendar_cancelled'):
            self.s.db.execute('UPDATE meetings SET calendar_cancelled=1,updated_at=? WHERE id=?', (stamp(), ident))
        else:
            self.s._save('meetings', dict(fields, updated_at=stamp()), ident)
        self.s._log_change('meetings', ident, before, source=SOURCE)

    def apply(self, snapshot, result):
        config = self.config()
        if (config.get('account'), config.get('calendar_id')) != (snapshot['account'], snapshot['calendar_id']):
            raise ValueError(tr('Eşitleme sırasında hesap değişti. Tekrar deneyin.'))
        taken = {link['event_id']: link for link in snapshot['links']}
        with self.s.vault.transaction():
            for change in result['changes']:
                args = (snapshot['account'], snapshot['calendar_id'], change['event_id'])
                link = self.s.db.execute('SELECT * FROM google_links WHERE account=? AND calendar_id=? AND event_id=?', args).fetchone()
                if link:
                    if link['meeting_id'] is None:
                        continue  # locally deleted; never resurrect or target a reused row id
                    ident, old = link['meeting_id'], taken.get(change['event_id'])
                    if old is None or (link['baseline'], link['conflict']) != (old['baseline'], old['conflict']):
                        continue  # a conflict was resolved while the sync ran: the next sync compares again
                    before = local_fields(snapshot['meetings'][ident])
                    if local_fields(self.s.get('meetings', ident)) != before:
                        # Edited in SyncWork while the sync ran in the background: the edit stays. Only what both sides agreed
                        # on is recorded (Google holds the version the sync started from); the next sync sends the edit or,
                        # when Google changed too, shows a conflict.
                        if not change['conflict'] and change['baseline'] == canonical(before):
                            self.s.db.execute("UPDATE google_links SET baseline=?,conflict='' WHERE account=? AND calendar_id=? AND event_id=?",
                                              (change['baseline'], *args))
                        continue
                    if change['fields']:
                        self._apply_fields(ident, change['fields'])
                    self.s.db.execute('UPDATE google_links SET baseline=?,conflict=? WHERE account=? AND calendar_id=? AND event_id=?',
                                      (change['baseline'], change['conflict'], *args))
                elif change['fields'] and not change['fields'].get('calendar_cancelled'):
                    ident = self.s._save('meetings', dict(change['fields'], created_at=stamp(), updated_at=stamp()))
                    self.s._log_change('meetings', ident, None, source=SOURCE)
                    self.s.db.execute('INSERT INTO google_links VALUES (?,?,?,?,?,?,?)',
                                      (*args, ident, 'remote', change['baseline'], ''))
            if result.get('credentials'):
                config['credentials'] = result['credentials']
            self.s.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', ('google_calendar', canonical(config)))
            if not result['error']:   # the sidebar shows when the last complete sync ran
                self.s.db.execute("INSERT OR REPLACE INTO settings VALUES ('google_sync_time',?)", (stamp(),))
            self.s.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', ('google_sync_status', result['error'] or
                tr('Son eşitleme: {time} • Alınan: {received} • Gönderilen: {sent} • Çakışma: {conflicts}',
                   time=stamp(), received=result['imported'], sent=result['uploaded'], conflicts=result['conflicts'])))

    def conflicts(self):
        return self.s.rows("SELECT g.*,m.title FROM google_links g JOIN meetings m ON m.id=g.meeting_id WHERE g.conflict<>''")

    def resolve(self, meeting, use_google):
        row = self.s.db.execute("SELECT * FROM google_links WHERE meeting_id=? AND conflict<>''", (meeting,)).fetchone()
        if not row:
            return
        remote = json.loads(row['conflict'])
        if not use_google and (not editable(remote) or remote.get('status') == 'cancelled'):
            raise ValueError(tr('Davetler, tekrarlayan toplantılar ve iptaller Google tarafında düzenlenmelidir.'))
        fields = remote_fields(remote)
        with self.s.vault.transaction():
            if use_google:
                self._apply_fields(meeting, fields)
            self.s.db.execute('UPDATE google_links SET baseline=?,conflict=? WHERE meeting_id=?', (canonical(fields), '', meeting))
