import unittest
from unittest.mock import MagicMock, patch

from streamlit.testing.v1 import AppTest

from app import connect, MQTTReceiver, current_receiver, database_status, parse_telemetry, validate_log


class DashboardTests(unittest.TestCase):
    def setUp(self):
        receiver = MagicMock()
        receiver.snapshot.return_value = dict(state='Test receiver', received=0, invalid=0, readings=[], latest=None, age=None)
        mock = patch('app.get_receiver', return_value=receiver)
        mock.start()
        self.addCleanup(mock.stop)

    def test_old_cached_receiver_is_stopped_and_replaced(self):
        old = MagicMock()
        old.snapshot.return_value = dict(state='connected', saved=1, failed=0, invalid=0)
        new = MQTTReceiver()
        with patch('app.get_receiver', side_effect=[old, new]) as cache:
            self.assertIs(current_receiver(), new)
            old.stop.assert_called_once()
            cache.clear.assert_called_once()
        with patch('app.get_receiver', return_value=new) as cache:
            self.assertIs(current_receiver(), new)
            cache.clear.assert_not_called()

    def test_neon_pooler_compatible_connection(self):
        with patch.dict('os.environ', {'DATABASE_URL': 'postgresql://example'}), patch('app.psycopg.connect') as driver:
            conn = driver.return_value
            self.assertIs(connect(), conn)
            self.assertNotIn('options', driver.call_args.kwargs)
            conn.execute.assert_called_once_with("SET LOCAL statement_timeout = '8s'")
            conn.execute.side_effect = RuntimeError('timeout setup failed')
            with self.assertRaises(RuntimeError):
                connect()
            conn.close.assert_called_once()

    def test_validation(self):
        self.assertEqual(validate_log(dict(roll=1, pitch=2, distance=3, label='NORMAL')), dict(roll=1, pitch=2, distance=3))
        for data in (None, {}, dict(roll=True, pitch=0, distance=3), dict(roll=181, pitch=0, distance=3), dict(roll=0, pitch=0, distance=float('nan')), dict(roll=0, pitch=0, distance=0)):
            with self.assertRaises(ValueError):
                validate_log(data)

    def test_missing_database(self):
        with patch.dict('os.environ', {}, clear=True):
            self.assertEqual(database_status()['status'], 'not_configured')

    def test_database_failure_does_not_leak_credentials(self):
        with patch.dict('os.environ', {'DATABASE_URL': 'secret'}), patch('app.connect', side_effect=RuntimeError('secret')):
            result = database_status()
            self.assertEqual(result['status'], 'disconnected')
            self.assertNotIn('secret', str(result))

    def test_bridge(self):
        receiver = MQTTReceiver()
        message = MagicMock(payload=b'{"roll":1,"pitch":2,"distance":30,"label":"NORMAL"}')
        with patch('app.write_log') as write:
            receiver.on_message(None, None, message)
            write.assert_not_called()
            message.payload = b'{"roll":true}'
            receiver.on_message(None, None, message)
            self.assertEqual(write.call_count, 0)

    def test_single_mqtt_connection_and_reconnect(self):
        receiver = MQTTReceiver()
        client = MagicMock()
        client.subscribe.return_value = (0, 1)
        config = ('broker.hivemq.com', 8883, 'test/topic', '', '')
        with patch('app.mqtt.Client', return_value=client) as factory:
            receiver.ensure_started(config)
            receiver.ensure_started(config)
            factory.assert_called_once()
            client.loop_start.assert_called_once()
            client.connect_async.assert_called_once_with('broker.hivemq.com', 8883, keepalive=60)
            receiver.on_connect(client, None, None, MagicMock(is_failure=False), None)
            client.subscribe.assert_called_once_with('test/topic', qos=1)
            receiver.on_subscribe(client, None, 1, [MagicMock(is_failure=False)], None)
            self.assertEqual(receiver.snapshot()['state'], 'Terhubung; topic siap, menunggu pesan')
            receiver.stop()
            client.disconnect.assert_called_once()
            client.loop_stop.assert_called_once()

    def test_mqtt_never_writes_database(self):
        receiver = MQTTReceiver()
        message = MagicMock(payload=b'{"roll":1,"pitch":2,"distance":30}')
        with patch('app.write_log') as write:
            for _ in range(65):
                receiver.on_message(None, None, message)
            write.assert_not_called()
        snapshot = receiver.snapshot()
        self.assertEqual(snapshot['received'], 65)
        self.assertEqual(len(snapshot['readings']), 60)
        self.assertEqual(snapshot['latest']['distance'], 30)
        message.payload = b'x' * 4097
        receiver.on_message(None, None, message)
        self.assertEqual(receiver.snapshot()['invalid'], 1)

    def test_baseline_serial_and_json(self):
        serial = b'Roll:-1.46\tPitch:25.45\tYaw:0.00\tDistance:34.20\tLED:0\tFlag:NORMAL'
        parsed = parse_telemetry(serial)
        self.assertEqual(parsed['roll'], -1.46)
        self.assertEqual(parsed['pitch'], 25.45)
        self.assertEqual(parsed['flag'], 'NORMAL')
        self.assertEqual(parsed['led'], 0)
        self.assertTrue(parsed['sensor_valid'])
        receiver = MQTTReceiver()
        with patch('app.write_log') as write:
            receiver.on_message(None, None, MagicMock(payload=serial))
            write.assert_not_called()
        self.assertEqual(receiver.snapshot()['latest']['flag'], 'NORMAL')
        self.assertIsNotNone(receiver.snapshot()['age'])
        self.assertTrue(parse_telemetry(b'{"Roll":1,"Pitch":2,"Distance":30,"Flag":"UNCERTAIN"}')['sensor_valid'])

    def test_sensor_error_is_live_but_not_logged(self):
        receiver = MQTTReceiver()
        for distance in (-1, 30):
            serial = f'Roll:1 Pitch:2 Yaw:3 Distance:{distance} LED:1 Flag:SENSOR_ERROR'.encode()
            with patch('app.write_log') as write:
                receiver.on_message(None, None, MagicMock(payload=serial))
                write.assert_not_called()
        self.assertEqual(receiver.snapshot()['sensor_errors'], 2)
        self.assertEqual(receiver.snapshot()['latest']['flag'], 'SENSOR_ERROR')
        for payload in (b'Kalibrasi selesai!', b'Roll:nan Pitch:0 Distance:30', b'{"roll":true,"pitch":2,"distance":30}', b'Roll:1 Pitch:2 Distance:30 Flag:WRONG'):
            with self.assertRaises(ValueError):
                parse_telemetry(payload)

    def test_streamlit_database(self):
        status = dict(status='connected', connected=True, ready=True, message='Database connected')
        with patch('app.database_status', return_value=status), patch('app.read_logs', return_value=[dict(roll=1, pitch=2, distance=30)]):
            app = AppTest.from_string('from app import main\nmain()').run(timeout=20)
            self.assertFalse(app.exception)
            self.assertEqual(list(app.dataframe[0].value.columns), ['Roll (°)', 'Pitch (°)', 'Distance (cm)'])
            self.assertEqual(len(app.dataframe[0].value), 1)

    def test_manual_save(self):
        status = dict(status='connected', connected=True, ready=True, message='Connected')
        with patch('app.database_status', return_value=status), patch('app.read_logs', return_value=[]), patch('app.write_log') as write:
            app = AppTest.from_string('from app import main\nmain()').run(timeout=20)
            app.button(key='FormSubmitter:sensor_log-Simpan log').click().run()
            self.assertFalse(app.exception)
            write.assert_called_once_with(dict(roll=-1.46, pitch=25.45, distance=34.2))

    def test_streamlit_database_unavailable(self):
        status = dict(status='not_configured', connected=False, ready=False, message='DATABASE_URL belum diatur.')
        with patch('app.database_status', return_value=status), patch('app.read_logs', side_effect=RuntimeError):
            app = AppTest.from_string('from app import main\nmain()').run(timeout=20)
            self.assertFalse(app.exception)
            self.assertTrue(app.warning)
            self.assertTrue(app.error)


if __name__ == '__main__':
    unittest.main()
