"""Calendar sync uses fake Google responses and disposable encrypted vaults only."""
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from syncwork.calendar_store import CalendarStore
from syncwork.google_calendar import (CalendarError, GoogleCalendar, authorize, canonical, client_config,
                                      event_payload, local_fields, reconcile, remote_fields)
from syncwork.service import Service, now
from syncwork.storage import SCHEMA_VERSION, Vault, inspect_snapshot


class FakeGoogle:
    def __init__(self):
        self.saved = {}
        self.writes = []
        self.visible = None

    def events(self, calendar, start, end):
        return [copy.deepcopy(v) for k, v in self.saved.items() if self.visible is None or k in self.visible]

    def get(self, calendar, event):
        return copy.deepcopy(self.saved.get(event))

    def insert(self, calendar, event, payload):
        if event in self.saved:
            raise CalendarError(409)
        self.saved[event] = dict(payload, id=event, etag='v1', organizer={'self': True})
        self.writes.append(('insert', event, copy.deepcopy(payload)))
        return self.get(calendar, event)

    def patch(self, calendar, event, payload, etag):
        if self.saved[event]['etag'] != etag:
            raise CalendarError(412)
        self.saved[event].update(payload, etag=etag + 'x')
        self.writes.append(('patch', event, copy.deepcopy(payload)))
        return self.get(calendar, event)


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.vault = Vault(self.root/'test.wcal', 'test-password', create=True)
        self.s = Service(self.vault)
        self.store = CalendarStore(self.s)
        self.store.connect('user@example.test', {'id': 'calendar', 'summary': 'Calendar'}, {'refresh_token': 'SECRET-REFRESH'})
        self.store.set_enabled(True)
        self.google = FakeGoogle()

    def tearDown(self):
        self.vault.close(); self.temp.cleanup()

    def meeting(self, **fields):
        data = dict(title='Local meeting', meeting_date=now().date().isoformat(), meeting_time='09:00',
                    location='Room', meeting_notes='PRIVATE NOTES', agenda='PRIVATE AGENDA')
        data.update(fields)
        return self.s.save_meeting(data)

    def remote(self, ident='remote', **extra):
        event = dict(id=ident, summary='Google meeting', location='Remote room',
            start={'dateTime': now().date().isoformat()+'T12:00:00Z'},
            end={'dateTime': now().date().isoformat()+'T13:00:00Z'},
            etag='v1', organizer={'self': True})
        event.update(extra)
        self.google.saved[ident] = event
        return event

    def sync(self):
        snap = self.store.snapshot()
        result = reconcile(snap, self.google)
        self.store.apply(snap, result)
        self.assertFalse(result['error'], result['error'])
        return result

    def test_upload_is_idempotent_and_private_fields_never_leave(self):
        self.meeting()
        self.sync(); self.sync()
        self.assertEqual(len(self.google.writes), 1)
        payload = self.google.writes[0][2]
        self.assertEqual(set(payload), {'summary', 'location', 'start', 'end'})
        self.assertNotIn(b'SECRET-REFRESH', self.vault.path.read_bytes())

    def test_import_update_and_timezone_keep_local_notes(self):
        event = self.remote(); self.sync()
        ident = self.s.meetings()[0]['id']
        self.assertEqual(self.s.get('meetings', ident)['meeting_time'], '15:00')
        meeting = self.s.get('meetings', ident); meeting['meeting_notes'] = 'Keep this'
        self.s.save_meeting(meeting, ident=ident)
        event.update(summary='Moved remotely', etag='v2'); self.sync()
        saved = self.s.get('meetings', ident)
        self.assertEqual((saved['title'], saved['meeting_notes']), ('Moved remotely', 'Keep this'))
        self.assertFalse(self.google.writes)

    def test_local_edit_updates_remote_without_destroying_description(self):
        event = self.remote(description='Google private description'); self.sync()
        meeting = self.s.meetings()[0]; meeting['location'] = 'Changed room'
        self.s.save_meeting(meeting, ident=meeting['id']); self.sync()
        self.assertEqual(event['description'], 'Google private description')
        self.assertEqual(event['location'], 'Changed room')

    def test_two_sided_change_requires_explicit_resolution(self):
        event = self.remote(); self.sync()
        meeting = self.s.meetings()[0]; meeting['title'] = 'Local change'
        self.s.save_meeting(meeting, ident=meeting['id'])
        event.update(summary='Remote change', etag='v2')
        result = self.sync()
        self.assertEqual(result['conflicts'], 1)
        self.assertEqual(self.s.get('meetings', meeting['id'])['title'], 'Local change')
        self.assertEqual(event['summary'], 'Remote change')
        self.store.resolve(meeting['id'], False); self.sync()
        self.assertEqual(event['summary'], 'Local change')
        self.assertFalse(self.store.conflicts())

    def edit_while_syncing(self, ident, **fields):
        """A sync whose result is saved only after the meeting was edited (it runs in the background)."""
        snap = self.store.snapshot(); result = reconcile(snap, self.google)
        meeting = self.s.get('meetings', ident); meeting.update(fields); self.s.save_meeting(meeting, ident=ident)
        self.store.apply(snap, result)
        self.assertEqual({k: self.s.get('meetings', ident)[k] for k in fields}, fields)   # the edit stays

    def test_an_edit_made_while_google_also_changed_becomes_a_conflict(self):
        event = self.remote(); self.sync()
        ident = self.s.meetings()[0]['id']
        event.update(summary='Remote change', etag='v2')
        self.edit_while_syncing(ident, title='Local change')   # the sync would have imported 'Remote change'
        self.assertEqual(self.sync()['conflicts'], 1)
        self.assertEqual((self.s.get('meetings', ident)['title'], event['summary']), ('Local change', 'Remote change'))

    def test_an_edit_made_during_a_sync_is_sent_by_the_next_one(self):
        event = self.remote(); self.sync()
        ident = self.s.meetings()[0]['id']
        self.assertTrue(self.s.setting('google_sync_time'))
        self.edit_while_syncing(ident, location='New room')   # a sync that found nothing to do
        self.assertEqual((self.sync()['conflicts'], event['location']), (0, 'New room'))
        meeting = self.s.get('meetings', ident); meeting['location'] = 'First room'; self.s.save_meeting(meeting, ident=ident)
        self.edit_while_syncing(ident, location='Second room')   # a sync that sends 'First room'
        self.assertEqual(event['location'], 'First room')
        self.assertEqual((self.sync()['conflicts'], event['location']), (0, 'Second room'))

    def test_google_resolution_keeps_notes(self):
        event = self.remote(); self.sync()
        meeting = self.s.meetings()[0]; meeting.update(title='Local', meeting_notes='Keep')
        self.s.save_meeting(meeting, ident=meeting['id'])
        event.update(summary='Remote', etag='v2'); self.sync()
        self.store.resolve(meeting['id'], True)
        self.assertEqual(self.s.get('meetings', meeting['id'])['title'], 'Remote')
        self.assertEqual(self.s.get('meetings', meeting['id'])['meeting_notes'], 'Keep')

    def test_recurrence_and_invitation_are_read_only(self):
        for extra in [{'recurringEventId': 'series'}, {'attendees': [{'email': 'guest@example.test'}]}, {'organizer': {'self': False}}]:
            with self.subTest(extra=extra):
                event_id = 'r' + str(len(self.google.saved))
                self.remote(event_id, **extra); self.sync()
                ident = self.s.db.execute('SELECT meeting_id FROM google_links WHERE event_id=?', (event_id,)).fetchone()[0]
                meeting = self.s.get('meetings', ident); meeting['title'] = 'Local'
                self.s.save_meeting(meeting, ident=ident); self.sync()
                self.assertTrue(self.store.conflicts())
                with self.assertRaises(ValueError): self.store.resolve(ident, False)
                self.store.resolve(ident, True)
        self.assertFalse(self.google.writes)

    def test_cancellation_keeps_meeting_notes_and_removes_calendar_entry(self):
        event = self.remote(); self.sync()
        ident = self.s.meetings()[0]['id']
        note = self.s.save_note('Important note', meeting=ident)
        event['status'] = 'cancelled'; self.sync()
        self.assertEqual(self.s.get('meetings', ident)['calendar_cancelled'], 1)
        self.assertIsNotNone(self.s.get('notes', note))
        self.assertEqual(self.s.calendar_items(now().date().isoformat()), [])

    def test_local_delete_does_not_resurrect_or_delete_google(self):
        self.remote(); self.sync()
        ident = self.s.meetings()[0]['id']; self.s.delete_meeting(ident)
        new = self.meeting(); self.assertEqual(new, ident)
        self.sync(); self.sync()
        self.assertEqual(len(self.s.meetings()), 1)
        self.assertIn('remote', self.google.saved)
        self.assertEqual(len(self.google.saved), 2)

    def test_outside_window_tracked_event_is_fetched_not_cancelled(self):
        self.remote(); self.sync(); self.google.visible = set()
        self.sync()
        self.assertFalse(self.s.meetings()[0]['calendar_cancelled'])

    def test_remote_commit_local_failure_retry_does_not_duplicate(self):
        self.meeting(); snap = self.store.snapshot()
        result = reconcile(snap, self.google)
        with patch.object(self.vault, 'persist', side_effect=OSError('disk full')):
            with self.assertRaises(OSError): self.store.apply(snap, result)
        self.sync()
        self.assertEqual(len(self.google.writes), 1)

    def test_partial_network_failure_retains_progress(self):
        self.meeting(); self.meeting(location='Room 2')
        original = self.google.insert
        calls = []
        def fail_second(*args):
            calls.append(1)
            if len(calls) == 2: raise CalendarError(503)
            return original(*args)
        with patch.object(self.google, 'insert', side_effect=fail_second):
            snap = self.store.snapshot(); result = reconcile(snap, self.google)
        self.assertTrue(result['error']); self.store.apply(snap, result)
        self.sync(); self.assertEqual(len(self.google.saved), 2)

    def test_etag_race_becomes_conflict(self):
        event = self.remote(); self.sync()
        meeting = self.s.meetings()[0]; meeting['title'] = 'Local'
        self.s.save_meeting(meeting, ident=meeting['id'])
        with patch.object(self.google, 'patch', side_effect=CalendarError(412)):
            result = self.sync()
        self.assertEqual(result['conflicts'], 1)

    def test_all_day_exclusive_end_round_trip(self):
        self.remote(start={'date': '2026-12-04'}, end={'date': '2026-12-06'})
        self.sync(); meeting = self.s.meetings()[0]
        self.assertEqual((meeting['all_day'], meeting['end_at']), (1, '2026-12-06'))
        payload = event_payload(local_fields(meeting))
        self.assertEqual(payload['end'], {'date': '2026-12-06'})

    def test_restore_disables_sync_and_keeps_mapping(self):
        self.meeting(); self.sync()
        backup = self.root/'backup.wcalbak'; self.s.backup(backup)
        self.s.restore_backup(backup, 'test-password')
        self.assertFalse(self.store.enabled())
        self.assertEqual(len(self.s.rows('SELECT * FROM google_links')), 1)

    def test_disabled_never_prepares_network_work(self):
        self.store.set_enabled(False)
        with self.assertRaises(ValueError): self.store.snapshot()
        self.assertFalse(self.s.rows('SELECT * FROM google_links'))

    def test_disconnect_removes_credentials_but_not_links(self):
        self.meeting(); self.sync(); self.store.disconnect()
        self.assertFalse(self.store.enabled()); self.assertEqual(self.store.config(), {})
        self.assertTrue(self.s.rows('SELECT * FROM google_links'))
        with self.assertRaises(ValueError): self.store.set_enabled(True)

    def test_cannot_rebind_linked_records_to_another_account(self):
        self.meeting(); self.sync()
        with self.assertRaises(ValueError): self.store.connect('other', {'id': 'calendar'}, {})

    def test_switching_calendar_forgets_old_links_after_consent_and_same_calendar_keeps_them(self):
        self.meeting(); self.sync()
        self.assertEqual(self.store.linked_elsewhere('user@example.test', 'calendar'), 0)
        self.store.connect('user@example.test', {'id': 'calendar', 'summary': 'Calendar'}, {'refresh_token': 'NEW'})   # same: kept
        self.assertEqual(len(self.s.rows('SELECT * FROM google_links')), 1); self.assertTrue(self.store.enabled())
        self.sync(); self.assertEqual(len(self.google.writes), 1)   # nothing sent twice
        self.assertEqual(self.store.linked_elsewhere('user@example.test', 'work'), 1)
        self.store.connect('user@example.test', {'id': 'work', 'summary': 'Work'}, {'refresh_token': 'NEW'}, replace=True)
        self.assertEqual(self.s.rows('SELECT * FROM google_links'), [])
        self.assertFalse(self.store.enabled())   # turned on again only after the upload question
        self.assertEqual(self.store.config()['calendar_id'], 'work')

    def test_untitled_events_keep_their_title_in_every_language(self):
        from syncwork.google_calendar import UNTITLED
        from syncwork.i18n import set_language
        self.remote(summary=''); self.sync()
        try:
            set_language('en')
            result = self.sync()
        finally:
            set_language('tr')
        self.assertEqual(self.s.meetings()[0]['title'], UNTITLED)
        self.assertEqual((result['imported'], result['conflicts']), (0, 0))

    def test_schema_eleven_migration_and_snapshot_validation(self):
        self.s.db.execute('DROP TABLE google_links')
        for column in ('end_at', 'all_day', 'calendar_cancelled'):
            self.s.db.execute('ALTER TABLE meetings DROP COLUMN '+column)
        self.s.db.execute("UPDATE metadata SET value='11' WHERE key='schema'")
        self.s.db.commit()
        Service(self.vault)
        self.assertEqual(self.s.db.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()[0], SCHEMA_VERSION)
        inspect_snapshot(self.s.db.serialize())


class TransportTests(unittest.TestCase):
    def test_paginated_lists_and_encoded_ids(self):
        client = object.__new__(GoogleCalendar)
        client.request = Mock(side_effect=[{'items': [{'id': 'a'}], 'nextPageToken': 'p2'}, {'items': [{'id': 'b'}]}])
        self.assertEqual(len(client.events('a/b@example.test', 'start', 'end')), 2)
        self.assertEqual(client.request.call_args.args[2]['pageToken'], 'p2')
        self.assertIn('a%2Fb%40example.test', client.request.call_args.args[1])

    def test_patch_uses_etag_and_no_participants(self):
        client = object.__new__(GoogleCalendar); client.session = Mock()
        client.session.request.return_value.status_code = 200
        client.session.request.return_value.content = b'{}'
        client.patch('calendar', 'event', {'summary': 'Title'}, 'v2')
        kwargs = client.session.request.call_args.kwargs
        self.assertEqual(kwargs['headers'], {'If-Match': 'v2'})
        self.assertEqual(kwargs['params'], {'sendUpdates': 'none'})
        self.assertFalse(kwargs['allow_redirects'])

    def test_imported_client_file_cannot_redirect_credentials(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'client.json'
            path.write_text(json.dumps({'installed': {'client_id': 'x.apps.googleusercontent.com', 'client_secret': 'secret',
                'token_uri': 'https://invalid.test', 'auth_uri': 'https://invalid.test'}}))
            config = client_config(path)['installed']
            self.assertEqual(config['token_uri'], 'https://oauth2.googleapis.com/token')
            path.write_text('{"web": {}}')
            with self.assertRaises(ValueError): client_config(path)

    def test_oauth_uses_pkce_loopback_and_timeout(self):
        flow_type = Mock(); flow = flow_type.from_client_config.return_value
        flow.run_local_server.side_effect = TimeoutError('secret-url')
        with patch('syncwork.google_calendar.libraries', return_value=(None, None, None, flow_type)):
            with self.assertRaises(ValueError) as exc: authorize({'installed': {}})
        self.assertNotIn('secret-url', str(exc.exception))
        self.assertTrue(flow_type.from_client_config.call_args.kwargs['autogenerate_code_verifier'])
        self.assertEqual(flow.run_local_server.call_args.kwargs['host'], '127.0.0.1')
        self.assertEqual(flow.run_local_server.call_args.kwargs['timeout_seconds'], 180)


class CalendarUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_automatic_sync_waits_until_the_user_pauses(self):
        import time
        from syncwork.calendar_ui import IDLE_SECONDS
        from syncwork.ui import MainWindow
        with tempfile.TemporaryDirectory() as folder:
            vault = Vault(Path(folder)/'test.wcal', 'test-password', create=True)
            window = MainWindow(Service(vault), notifications=False)
            controller = window.calendar_sync
            try:
                window.show(); self.app.processEvents()
                with patch.object(controller.store, 'enabled', return_value=True), patch.object(controller, 'sync') as sync:
                    controller.activity.last = time.monotonic()   # the user just typed
                    controller.automatic()
                    self.assertFalse(sync.called); self.assertTrue(controller.retry.isActive())
                    controller.activity.last = time.monotonic() - IDLE_SECONDS - 1
                    controller.automatic()
                    sync.assert_called_once_with(automatic=True)
            finally:
                controller.stop(); window.timer.stop(); window.hide(); window.deleteLater(); self.app.processEvents(); vault.close()

    def test_user_messages_pass_through_the_wait_window(self):
        from PySide6.QtCore import QTimer
        from syncwork.google_calendar import UserError
        from syncwork.ui import MainWindow
        with tempfile.TemporaryDirectory() as folder:
            vault = Vault(Path(folder)/'test.wcal', 'test-password', create=True)
            window = MainWindow(Service(vault), notifications=False)
            try:
                def fail(): raise UserError('Test kullanıcısını kontrol edin.')
                with self.assertRaises(ValueError) as caught: window.calendar_sync.work(fail, 'Bekleyin')
                self.assertEqual(str(caught.exception), 'Test kullanıcısını kontrol edin.')
                def crash(): raise RuntimeError('https://secret.test/?code=1')
                with self.assertRaises(ValueError) as caught: window.calendar_sync.work(crash, 'Bekleyin')
                self.assertNotIn('secret', str(caught.exception))
            finally:
                window.calendar_sync.stop(); window.timer.stop(); window.hide(); window.deleteLater(); self.app.processEvents(); vault.close()

    def test_sync_runs_in_the_background_and_shows_in_the_sidebar(self):
        import threading
        import time
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QDialog, QMessageBox
        from syncwork.google_calendar import UserError
        from syncwork.i18n import tr
        from syncwork.ui import MainWindow
        with tempfile.TemporaryDirectory() as folder:
            vault = Vault(Path(folder)/'test.wcal', 'test-password', create=True)
            window = MainWindow(Service(vault), notifications=False)
            controller, line = window.calendar_sync, window.sync_status
            google, gate = FakeGoogle(), threading.Event()
            day = now().date().isoformat()
            google.saved['remote'] = dict(id='remote', summary='Google meeting', location='', etag='v1', organizer={'self': True},
                                          start={'dateTime': day+'T12:00:00Z'}, end={'dateTime': day+'T13:00:00Z'})
            def network(snapshot):
                gate.wait(10)
                return reconcile(snapshot, google)
            def spin(seconds, until=lambda: False):
                end = time.monotonic() + seconds
                while time.monotonic() < end and not until():
                    self.app.processEvents(); time.sleep(0.02)
            dialog = QDialog(window); dialog.setModal(True)
            try:
                window.show(); self.app.processEvents()
                self.assertTrue(line.isHidden())   # sync is off
                controller.store.connect('user@example.test', {'id': 'calendar', 'summary': 'Calendar'}, {'refresh_token': 'x'})
                controller.store.set_enabled(True); window.show_page(0)
                self.assertFalse(line.isHidden()); self.assertEqual(line.detail.text(), tr('Henüz eşitlenmedi.'))
                with patch('syncwork.calendar_ui.synchronize', network), patch.object(QMessageBox, 'warning') as warning:
                    controller.sync(automatic=True)
                    self.assertIsNone(QApplication.activeModalWidget())   # no wait window
                    self.assertEqual(line.detail.text(), tr('Eşitleniyor…')); self.assertFalse(line.bar.isHidden())
                    dialog.show()   # e.g. a meeting being edited: the result waits until it closes
                    gate.set(); controller.job['thread'].join(10); spin(0.8)
                    self.assertIsNotNone(controller.job); self.assertEqual(window.s.meetings(), [])
                    dialog.close(); spin(5, lambda: controller.job is None)
                    self.assertEqual([m['title'] for m in window.s.meetings()], ['Google meeting'])
                    self.assertTrue(line.detail.text().startswith(tr('Son eşitleme {time}', time='')))
                    self.assertTrue(line.bar.isHidden())
                    def fail(snapshot): raise UserError('Test bağlantısı kurulamadı.')
                    with patch('syncwork.calendar_ui.synchronize', fail):
                        controller.sync(automatic=True); spin(5, lambda: controller.job is None)
                    self.assertEqual(line.detail.text(), tr('Eşitlenemedi'))
                    self.assertIn('Test bağlantısı kurulamadı.', line.toolTip())
                    self.assertFalse(warning.called)   # an automatic sync shows its failure only in the sidebar
                with patch.object(controller, 'sync') as sync:
                    QTest.mouseClick(line, Qt.MouseButton.LeftButton)
                sync.assert_called_once_with()
            finally:
                dialog.close(); controller.stop(); window.timer.stop(); window.hide(); window.deleteLater(); self.app.processEvents(); vault.close()

    def test_settings_switch_is_off_and_requires_connection(self):
        from PySide6.QtWidgets import QCheckBox, QMessageBox
        from syncwork.ui import MainWindow
        with tempfile.TemporaryDirectory() as folder:
            vault = Vault(Path(folder)/'test.wcal', 'test-password', create=True)
            window = MainWindow(Service(vault), notifications=False)
            try:
                window.show_page(6)
                check = window.findChild(QCheckBox, 'google_sync_enabled')
                self.assertIsNotNone(check); self.assertFalse(check.isChecked())
                with patch.object(QMessageBox, 'warning') as warning:
                    check.setChecked(True)
                self.assertTrue(warning.called); self.assertFalse(check.isChecked())
            finally:
                window.timer.stop(); window.calendar_sync.stop(); window.hide(); window.deleteLater(); self.app.processEvents(); vault.close()


if __name__ == '__main__':
    unittest.main()
