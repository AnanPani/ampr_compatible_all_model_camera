import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine
from app.services import archive


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.images = self.root / 'snapshots'
        self.images.mkdir()
        self.engine = create_engine('sqlite:///' + str(self.root / 'live.db'))
        self.patches = [patch.object(archive, 'engine', self.engine),
                        patch.object(archive, 'ROOT', self.root / 'archives'),
                        patch.object(archive, 'SNAPSHOT_DIR', self.images)]
        for p in self.patches:
            p.start()
        with archive.connect() as db:
            db.executescript('''
            CREATE TABLE system_settings(key TEXT PRIMARY KEY,value TEXT,updated_at TEXT);
            CREATE TABLE anpr_events(id INTEGER PRIMARY KEY,license_plate TEXT,event_time TEXT,
             direction TEXT,camera_key TEXT,snapshot_path TEXT,plate_image_path TEXT);
            CREATE TABLE parking_transactions(id INTEGER PRIMARY KEY,entry_event_id INTEGER,
             exit_event_id INTEGER,license_plate TEXT,entry_time TEXT,exit_time TEXT);
            ''')
            for i in range(1, 5):
                db.execute('INSERT INTO anpr_events VALUES(?,?,?,?,?,?,?)',
                           (i, '=TEST', f'2020-01-0{i} 00:00:00', 'in' if i % 2 else 'out',
                            'car_entry' if i % 2 else 'car_exit', f'/static/snapshots/{i}.jpg', None))
                (self.images / f'{i}.jpg').write_bytes(f'image{i}'.encode())
        archive.save_config(True, 6)

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.engine.dispose()
        self.tmp.cleanup()

    def test_calendar_months(self):
        self.assertEqual(archive.cutoff(6, datetime(2024, 8, 31)), datetime(2024, 2, 29))

    def test_backup_cleanup_and_formula_text(self):
        from openpyxl import load_workbook
        job = archive.prepare('admin')
        self.assertEqual(job['events'], 2)
        book = load_workbook(archive.folder(job['id']) / 'events.xlsx')
        self.assertEqual(book.active['B2'].data_type, 's')
        book.close()
        result = archive.cleanup(job['id'], 'admin')
        self.assertEqual(result['deleted_events'], 2)
        self.assertFalse((self.images / '1.jpg').exists())
        self.assertTrue((self.images / '3.jpg').exists())
        with archive.connect() as db:
            self.assertEqual([r[0] for r in db.execute('SELECT id FROM anpr_events')], [3, 4])
        with closing(sqlite3.connect(archive.folder(job['id']) / 'database.db')) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM anpr_events').fetchone()[0], 4)

    def test_corrupt_backup_prevents_delete(self):
        job = archive.prepare('admin')
        (archive.folder(job['id']) / 'events.xlsx').write_bytes(b'corrupt')
        with self.assertRaises(ValueError):
            archive.cleanup(job['id'], 'admin')
        with archive.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM anpr_events').fetchone()[0], 4)

    def test_new_payment_and_changed_record_are_protected(self):
        job = archive.prepare('admin')
        with archive.connect() as db:
            db.execute("UPDATE anpr_events SET license_plate='changed' WHERE id=1")
            db.execute("INSERT INTO parking_transactions(id,exit_event_id) VALUES(1,2)")
        self.assertEqual(archive.cleanup(job['id'], 'admin')['deleted_events'], 0)

    def test_shared_image_is_retained(self):
        with archive.connect() as db:
            db.execute("UPDATE anpr_events SET snapshot_path='/static/snapshots/1.jpg' WHERE id=4")
        job = archive.prepare('admin')
        archive.cleanup(job['id'], 'admin')
        self.assertTrue((self.images / '1.jpg').exists())

    def test_missing_snapshot_reported(self):
        (self.images / '1.jpg').unlink()
        job = archive.prepare('admin')
        self.assertEqual(job['missing_files'], 1)
        self.assertEqual(archive.cleanup(job['id'], 'admin')['state'], 'completed')

    def test_modified_snapshot_not_deleted(self):
        job = archive.prepare('admin')
        (self.images / '1.jpg').write_bytes(b'changed')
        self.assertEqual(archive.cleanup(job['id'], 'admin')['state'], 'partial')
        self.assertTrue((self.images / '1.jpg').exists())

    def test_unsafe_paths(self):
        self.assertIsNone(archive.snapshot_path('/static/snapshots/../../secret'))
        with self.assertRaises(ValueError):
            archive.folder('../secret')

    def test_disabled_and_no_eligible(self):
        archive.save_config(False, 6)
        self.assertFalse(archive.status()['due'])
        with self.assertRaises(ValueError):
            archive.prepare('admin')
        archive.save_config(True, 6)
        with archive.connect() as db:
            db.execute('DELETE FROM anpr_events WHERE id IN (1,2)')
        self.assertFalse(archive.status()['due'])

    def test_failed_excel_does_not_delete(self):
        with patch('openpyxl.workbook.workbook.Workbook.save', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                archive.prepare('admin')
        with archive.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM anpr_events').fetchone()[0], 4)

    def test_api_auth_validation_and_confirmation(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.routers.archive import router
        from app.services.auth import require_admin
        from types import SimpleNamespace
        app = FastAPI()
        app.include_router(router)
        with TestClient(app) as client:
            for method, url in [('GET', '/status'), ('POST', '/prepare'),
                                ('GET', '/history'), ('GET', '/bad/download/database.db')]:
                self.assertEqual(client.request(method, '/api/admin/archive' + url).status_code, 401)
            app.dependency_overrides[require_admin] = lambda: SimpleNamespace(username='test-admin')
            self.assertEqual(client.put('/api/admin/archive/settings', json={'enabled':True,'months':0}).status_code, 422)
            response = client.post('/api/admin/archive/prepare')
            self.assertEqual(response.status_code, 200)
            job = response.json()['id']
            self.assertEqual(client.post(f'/api/admin/archive/{job}/cleanup', json={'confirmation':'no'}).status_code, 400)
            self.assertEqual(client.get(f'/api/admin/archive/{job}/download/events.xlsx').status_code, 200)
            self.assertEqual(client.post(f'/api/admin/archive/{job}/cleanup', json={'confirmation':'ARCHIVE'}).status_code, 200)

    def test_partial_cleanup_retry(self):
        job = archive.prepare('admin')
        original = Path.unlink
        def fail_one(path, *args, **kwargs):
            if path == self.images / '1.jpg':
                raise PermissionError('locked image')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'unlink', fail_one):
            self.assertEqual(archive.cleanup(job['id'], 'admin')['state'], 'partial')
        self.assertEqual(archive.cleanup(job['id'], 'admin')['state'], 'completed')
        self.assertFalse((self.images / '1.jpg').exists())


if __name__ == '__main__':
    unittest.main()
