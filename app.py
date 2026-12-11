"""Self-contained Streamlit dashboard, MQTT receiver, and Neon storage."""
import atexit
import csv
from collections import deque
import io
import json
import math
import os
import random
import time
import re
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import paho.mqtt.client as mqtt
import psycopg
from psycopg.rows import dict_row
import streamlit as st
from dotenv import load_dotenv

SCHEMA = 'CREATE TABLE IF NOT EXISTS sensor_logs (\n    sequence BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,\n    roll DOUBLE PRECISION NOT NULL CHECK (roll BETWEEN -180 AND 180),\n    pitch DOUBLE PRECISION NOT NULL CHECK (pitch BETWEEN -180 AND 180),\n    distance DOUBLE PRECISION NOT NULL CHECK (distance > 0 AND distance <= 400)\n);\n'

def connect():
    url = os.environ.get('DATABASE_URL')
    if not url:
        raise RuntimeError('DATABASE_URL is not configured')
    return psycopg.connect(url, connect_timeout=8, options='-c statement_timeout=8000', row_factory=dict_row)


def init_db():
    with connect() as conn:
        conn.execute(SCHEMA)


def read_logs(limit):
    with connect() as conn:
        rows = conn.execute('''SELECT roll, pitch, distance
                               FROM sensor_logs ORDER BY sequence DESC LIMIT %s''', (limit,)).fetchall()
    return rows


def write_log(log):
    with connect() as conn:
        # Serialize insert/prune transactions so concurrent uploads preserve retention.
        conn.execute('SELECT pg_advisory_xact_lock(739215001)')
        conn.execute('INSERT INTO sensor_logs (roll, pitch, distance) VALUES (%(roll)s, %(pitch)s, %(distance)s)', log)
        conn.execute('''DELETE FROM sensor_logs WHERE sequence <=
                        (SELECT sequence FROM sensor_logs ORDER BY sequence DESC OFFSET 10000 LIMIT 1)''')


def database_status():
    """Probe the connection and verify that the telemetry table can be read."""
    if not os.environ.get('DATABASE_URL'):
        return dict(status='not_configured', connected=False, ready=False,
                    message='DATABASE_URL belum diatur.')
    try:
        with connect() as conn:
            conn.execute('SELECT 1').fetchone()
            try:
                conn.execute('SELECT roll, pitch, distance FROM sensor_logs LIMIT 0')
            except psycopg.errors.UndefinedTable:
                return dict(status='schema_missing', connected=True, ready=False,
                            message='Database terhubung. Klik Buat tabel database di sidebar.')
        return dict(status='connected', connected=True, ready=True,
                    message='Database terhubung dan siap digunakan.')
    except Exception:
        return dict(status='disconnected', connected=False, ready=False,
                    message='Koneksi database gagal. Periksa konfigurasi dan jaringan server.')


def validate_log(data):
    if not isinstance(data, dict):
        raise ValueError('Payload harus berupa objek JSON.')
    log = {key: data.get(key) for key in ('roll', 'pitch', 'distance')}
    if not all(type(v) in (int, float) and math.isfinite(v) for v in log.values()):
        raise ValueError('Roll, pitch, dan distance harus berupa angka valid.')
    if abs(log['roll']) > 180 or abs(log['pitch']) > 180 or not 0 < log['distance'] <= 400:
        raise ValueError('Roll/pitch harus −180 hingga 180°, distance >0 hingga 400 cm.')
    return log

FLAGS = {'NORMAL', 'UNEVEN', 'STEP_DOWN', 'HOLE', 'UNCERTAIN', 'SENSOR_ERROR'}


def parse_telemetry(payload):
    """Accept baseline Serial output or JSON forwarded through MQTT."""
    if len(payload) > 4096:
        raise ValueError('Payload terlalu besar.')
    text = payload.decode('utf-8').strip() if isinstance(payload, bytes) else payload.strip()
    if text.startswith('{'):
        data = json.loads(text)
    else:
        pairs = re.findall(r'([A-Za-z_]+):([^\s]+)', text)
        if not pairs:
            raise ValueError('Format telemetry tidak dikenal.')
        data = dict(pairs)
    if not isinstance(data, dict):
        raise ValueError('Telemetry harus berupa objek.')
    data = {key.lower(): value for key, value in data.items()}
    values = {}
    for key in ('roll', 'pitch', 'distance', 'yaw'):
        if key == 'yaw' and key not in data:
            continue
        value = data.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise ValueError('Nilai sensor tidak valid.')
        values[key] = float(value)
        if not math.isfinite(values[key]):
            raise ValueError('Nilai sensor tidak valid.')
    flag = data.get('flag', data.get('label'))
    if flag is not None and (not isinstance(flag, str) or flag not in FLAGS):
        raise ValueError('Flag tidak dikenal.')
    values['flag'] = flag
    led = data.get('led')
    if led is not None:
        if led not in (0, 1, '0', '1'):
            raise ValueError('LED harus 0 atau 1.')
        values['led'] = int(led)
    # Baseline uses -1 for ultrasonic timeout and SENSOR_ERROR for stale sensors.
    valid = (flag != 'SENSOR_ERROR' and abs(values['roll']) <= 180
             and abs(values['pitch']) <= 180 and 2 <= values['distance'] <= 400)
    values['sensor_valid'] = valid
    return values


class MQTTReceiver:
    """One receiver per app process; callbacks never call Streamlit APIs."""
    def __init__(self):
        self.lock = threading.Lock()
        self.lifecycle_lock = threading.RLock()
        self.client = None
        self.config = None
        self.state = 'Belum dimulai'
        self.received = 0
        self.live_readings = deque(maxlen=60)
        self.invalid = 0
        self.sensor_errors = 0
        self.latest = None
        self.last_received = None
        atexit.register(self.stop)

    def snapshot(self):
        with self.lock:
            return dict(state=self.state, received=self.received, invalid=self.invalid,
                        readings=list(self.live_readings),
                        sensor_errors=self.sensor_errors, latest=self.latest.copy() if self.latest else None,
                        age=time.monotonic() - self.last_received if self.last_received is not None else None)

    def set_state(self, state):
        with self.lock:
            self.state = state

    def stop(self):
        with self.lifecycle_lock:
            if self.client is not None:
                self.client.disconnect()
                self.client.loop_stop()
                self.client = None
            self.config = None

    def ensure_started(self, config):
        with self.lifecycle_lock:
            if self.config == config and self.client is not None:
                return
            self.stop()
            host, port, topic, username, password = config
            client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
            client.tls_set()
            if username:
                client.username_pw_set(username, password)
            client.reconnect_delay_set(min_delay=1, max_delay=60)
            client.on_connect = self.on_connect
            client.on_subscribe = self.on_subscribe
            client.on_disconnect = self.on_disconnect
            client.on_connect_fail = lambda _client, _userdata: self.set_state('Koneksi gagal; mencoba kembali…')
            client.on_message = self.on_message
            self.topic = topic
            self.client = client
            self.config = config
            self.set_state('Menghubungkan…')
            client.connect_async(host, port, keepalive=60)
            client.loop_start()

    def on_connect(self, client, _userdata, _flags, reason_code, _properties):
        if reason_code.is_failure:
            self.set_state('Koneksi MQTT ditolak')
        else:
            self.set_state('Terhubung; berlangganan topic…')
            result, _mid = client.subscribe(self.topic, qos=1)
            if result != mqtt.MQTT_ERR_SUCCESS:
                self.set_state('Subscribe gagal')

    def on_subscribe(self, _client, _userdata, _mid, reasons, _properties):
        self.set_state('Subscribe ditolak' if any(code.is_failure for code in reasons) else 'Terhubung; topic siap, menunggu pesan')

    def on_disconnect(self, _client, _userdata, _flags, _reason, _properties):
        self.set_state('MQTT terputus; mencoba kembali…')

    def on_message(self, _client, _userdata, message):
        try:
            telemetry = parse_telemetry(message.payload)
        except (ValueError, UnicodeDecodeError):
            with self.lock:
                self.invalid += 1
            return
        with self.lock:
            self.latest = telemetry
            self.last_received = time.monotonic()
            self.received += 1
            if not telemetry['sensor_valid']:
                self.sensor_errors += 1
            self.live_readings.append({key: telemetry[key] if telemetry['sensor_valid'] else None
                                       for key in ('roll', 'pitch', 'distance')})


@st.cache_resource
def get_receiver():
    return MQTTReceiver()


def current_receiver():
    """Replace older cached receivers and stop their background MQTT loop."""
    receiver = get_receiver()
    snapshot = receiver.snapshot()
    if not {'received', 'readings', 'latest', 'age'}.issubset(snapshot):
        receiver.stop()
        get_receiver.clear()
        receiver = get_receiver()
    return receiver


def load_settings():
    load_dotenv()
    for key in ('DATABASE_URL', 'MQTT_HOST', 'MQTT_PORT', 'MQTT_TOPIC', 'MQTT_USERNAME', 'MQTT_PASSWORD'):
        if not os.environ.get(key):
            try:
                os.environ[key] = str(st.secrets[key])
            except (FileNotFoundError, KeyError):
                pass

def main():
    load_settings()
    st.set_page_config(page_title="SafeStep AI", page_icon="👟", layout="wide")
    st.title('SafeStep AI')
    st.caption('ESP32 · HC-SR04 · MPU6050 | Monitoring sensor')
    st.caption('Penerima MQTT berjalan otomatis selama aplikasi aktif.')
    st.session_state.setdefault('demo_rows', [])

    with st.sidebar:
        st.header('Sumber data')
        source = st.radio('Mode', ['Database Neon', 'Demo lokal'])
        refresh = st.toggle('Refresh otomatis (5 detik)', value=True)
        limit = st.selectbox('Jumlah log', [100, 500, 1000])
        st.button('Refresh sekarang')
        if st.button('Buat tabel database'):
            try:
                init_db()
                st.success('Tabel database siap.')
            except Exception:
                st.error('Gagal membuat tabel. Periksa DATABASE_URL dan izin database.')
        st.caption('Demo hanya disimpan selama sesi. Log database berisi roll, pitch, dan distance.')


    @st.fragment(run_every=30)
    def connection_panel():
        st.subheader('Koneksi database')
        st.button('Cek koneksi')
        status = database_status()
        if status['ready']:
            st.success(status['message'])
        elif status['connected'] or status['status'] == 'not_configured':
            st.warning(status['message'])
        else:
            st.error(status['message'])
        st.caption('Terakhir dicek: ' + datetime.now(ZoneInfo('Asia/Jakarta')).strftime('%H:%M:%S WIB') + ' · otomatis setiap 30 detik')


    connection_panel()

    receiver = current_receiver()
    try:
        receiver.ensure_started((os.environ.get('MQTT_HOST') or 'broker.hivemq.com',
                                 int(os.environ.get('MQTT_PORT') or 8883),
                                 os.environ.get('MQTT_TOPIC') or 'safestep/telemetry',
                                 os.environ.get('MQTT_USERNAME', ''), os.environ.get('MQTT_PASSWORD', '')))
    except Exception:
        receiver.stop()
        receiver.set_state('Gagal memulai MQTT. Periksa konfigurasi broker.')

    @st.fragment(run_every=1)
    def mqtt_panel():
        status = receiver.snapshot()
        st.subheader('Monitoring MQTT realtime')
        st.write(status['state'])
        st.caption(f"Diterima: {status.get('received', 0)} · Payload tidak valid: {status.get('invalid', 0)} · Refresh tampilan setiap 1 detik")
        st.caption('Broker: ' + (os.environ.get('MQTT_HOST') or 'broker.hivemq.com') + ' · Topic: ' +
                   (os.environ.get('MQTT_TOPIC') or 'safestep/telemetry'))

        latest = status.get('latest')
        if latest:
            st.subheader('Monitoring firmware baseline')
            if status['age'] > 5:
                st.warning('STALE / OFFLINE · tidak ada telemetry baru dalam 5 detik.')
            elif not latest['sensor_valid']:
                st.error('SENSOR_ERROR · pembacaan tidak valid.')
            elif latest['flag'] == 'NORMAL':
                st.success('NORMAL')
            elif latest['flag']:
                st.warning(latest['flag'])
            else:
                st.info('Flag klasifikasi tidak dikirim.')
            for column, key, title in zip(st.columns(3), ('roll', 'pitch', 'distance'), ('Roll (°)', 'Pitch (°)', 'Distance (cm)')):
                column.metric(title, f"{latest[key]:.2f}")
            st.caption('Yaw: ' + (f"{latest['yaw']:.2f}°" if 'yaw' in latest else '—') +
                       ' · LED: ' + ({0: 'OFF', 1: 'ON'}.get(latest.get('led'), '—')) +
                       f" · Umur telemetry: {status['age']:.1f} detik")
            st.caption(f"Error sensor diterima: {status.get('sensor_errors', 0)} · Data MQTT hanya untuk monitoring, tidak disimpan ke Neon atau CSV.")
            if status.get('readings'):
                st.line_chart(pd.DataFrame(status['readings'])[['distance']], y_label='Distance (cm)', x_label='60 pesan MQTT terakhir')
        else:
            st.info('Menunggu telemetry ESP32. Pastikan Wi-Fi, broker, port, dan topic firmware sesuai konfigurasi dashboard.')

    mqtt_panel()

    with st.expander('Cek format Serial firmware baseline'):
        st.caption('Firmware mencetak setiap 100 ms pada baud 115200. Tempel satu baris untuk memeriksa format; tidak disimpan ke database.')
        serial_line = st.text_input('Baris Serial', placeholder='Roll:-1.46\tPitch:25.45\tYaw:0.00\tDistance:34.20\tLED:0\tFlag:NORMAL')
        if st.button('Periksa telemetry'):
            try:
                parsed = parse_telemetry(serial_line)
                st.json(parsed)
            except (ValueError, UnicodeDecodeError):
                st.error('Baris Serial tidak valid. Salin satu baris lengkap dari Serial Monitor.')

    with st.expander('Tambah log sensor ke Neon'):
        with st.form('sensor_log', clear_on_submit=False):
            roll = st.number_input('Roll (°)', min_value=-180.0, max_value=180.0, value=-1.46)
            pitch = st.number_input('Pitch (°)', min_value=-180.0, max_value=180.0, value=25.45)
            distance = st.number_input('Distance (cm)', min_value=0.01, max_value=400.0, value=34.2)
            submitted = st.form_submit_button('Simpan log')
        if submitted:
            try:
                write_log(validate_log(dict(roll=roll, pitch=pitch, distance=distance)))
                st.success('Log tersimpan di Neon.')
            except Exception:
                st.error('Log gagal disimpan. Periksa koneksi dan tabel database.')


    @st.fragment(run_every=5 if refresh else None)
    def monitoring():
        if source == 'Demo lokal':
            st.session_state.demo_rows.insert(0, dict(roll=-1.46 + random.uniform(-4, 4),
                                                     pitch=25.45 + random.uniform(-6, 6),
                                                     distance=random.uniform(29, 90)))
            st.session_state.demo_rows = st.session_state.demo_rows[:1000]
            rows = st.session_state.demo_rows[:limit]
            st.info('DEMO · data simulasi, tidak disimpan ke database.')
        else:
            try:
                rows = read_logs(limit)
            except Exception:
                st.error('Log tidak dapat dimuat. Periksa koneksi database atau buat tabel terlebih dahulu.')
                return
        if not rows:
            st.info('Belum ada log sensor.')
            return
        for column, key, title in zip(st.columns(3), ('roll', 'pitch', 'distance'), ('Roll (°)', 'Pitch (°)', 'Distance (cm)')):
            column.metric(title, f'{rows[0][key]:.2f}')
        st.caption('Nilai dari log terbaru; log tidak menyimpan waktu pembacaan.')
        st.subheader('Distance trend')
        st.line_chart(pd.DataFrame(list(reversed(rows[:60])))[['distance']], y_label='Distance (cm)', x_label='Urutan pembacaan')
        st.subheader('Sensor log')
        st.caption('Riwayat sensor tersimpan; klasifikasi live ditampilkan di panel MQTT.')
        headers = {'roll': 'Roll (°)', 'pitch': 'Pitch (°)', 'distance': 'Distance (cm)'}
        frame = pd.DataFrame(rows, columns=list(headers)).rename(columns=headers)
        st.dataframe(frame, hide_index=True, width='stretch')
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(headers.values())
        writer.writerows([row[key] for key in headers] for row in rows)
        st.download_button('Export CSV', buffer.getvalue(), file_name='safestep-logs.csv', mime='text/csv')


    monitoring()
    st.caption('SafeStep AI · Prototype monitoring only. Pembacaan sensor bukan jaminan jalur aman.')


if __name__ == '__main__':
    main()
