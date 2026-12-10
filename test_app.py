import json
import unittest
from unittest.mock import MagicMock, patch

import psycopg
from db import database_status

from app import app


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.records = []
        writer = patch('app.write_log', side_effect=lambda log: self.records.insert(0, log.copy()))
        reader = patch('app.read_logs', side_effect=lambda limit: self.records[:limit])
        writer.start()
        reader.start()
        self.addCleanup(writer.stop)
        self.addCleanup(reader.stop)

    def test_dashboard_and_assets(self):
        for path in ('/', '/app.js', '/style.css'):
            with self.client.get(path) as response:
                self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get('/.env').status_code, 404)

    def test_public_api_persistence(self):
        data = dict(roll=-1.46, pitch=25.45, distance=34.2)
        self.assertEqual(self.client.post('/api/logs', json=data).status_code, 201)
        data.update(distance=80)
        self.assertEqual(self.client.post('/api/logs', json=data).status_code, 201)
        response = self.client.get('/api/logs?limit=1')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertEqual(len(response.json['logs']), 1)
        self.assertEqual(response.json['logs'][0], dict(roll=-1.46, pitch=25.45, distance=80))

    def test_validation(self):
        for limit in ('0', '1001', 'abc', '1.5'):
            self.assertEqual(self.client.get('/api/logs?limit=' + limit).status_code, 400)
        for data in (None, [], {}, {'label': []}, {'device_id': 'a', 'roll': True, 'pitch': 0, 'distance': 1, 'label': 'NORMAL'}):
            self.assertEqual(self.client.post('/api/logs', data=json.dumps(data)).status_code, 400)
        self.assertEqual(self.client.post('/api/logs', data='{').status_code, 400)
        self.assertEqual(self.client.post('/api/logs', data='x' * 4097).status_code, 413)

    def test_logs_ignore_metadata(self):
        data = dict(roll=1, pitch=2, distance=30, device_id='test', label='HOLE', confidence=.9)
        self.assertEqual(self.client.post('/api/logs', json=data).status_code, 201)
        self.assertEqual(self.records, [dict(roll=1, pitch=2, distance=30)])

    def test_database_status(self):
        with patch.dict('os.environ', {}, clear=True):
            response = self.client.get('/api/database/status')
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json['status'], 'not_configured')
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
        for state, code in [('connected', 200), ('schema_missing', 503), ('disconnected', 503)]:
            with patch('app.database_status', return_value=dict(status=state, ready=state == 'connected')):
                self.assertEqual(self.client.get('/api/database/status').status_code, code)

    def test_database_probe(self):
        with patch.dict('os.environ', {'DATABASE_URL': 'postgresql://secret'}):
            connection = MagicMock()
            with patch('db.connect', return_value=connection):
                result = database_status()
                self.assertTrue(result['connected'])
                self.assertTrue(result['ready'])
                self.assertEqual(connection.__enter__.return_value.execute.call_count, 2)
            connection = MagicMock()
            connection.__enter__.return_value.execute.side_effect = [MagicMock(), psycopg.errors.UndefinedTable()]
            with patch('db.connect', return_value=connection):
                result = database_status()
                self.assertEqual(result['status'], 'schema_missing')
                self.assertTrue(result['connected'])
                self.assertFalse(result['ready'])
            with patch('db.connect', side_effect=RuntimeError('postgresql://secret')):
                result = database_status()
                self.assertEqual(result['status'], 'disconnected')
                self.assertNotIn('secret', json.dumps(result))

    def test_storage_failure(self):
        with patch('app.read_logs', side_effect=RuntimeError):
            self.assertEqual(self.client.get('/api/logs').status_code, 503)
        with patch('app.write_log', side_effect=RuntimeError):
            data = dict(device_id='device01', roll=0, pitch=0, distance=30, label='NORMAL')
            self.assertEqual(self.client.post('/api/logs', json=data).status_code, 503)


if __name__ == '__main__':
    unittest.main()
