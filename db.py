"""PostgreSQL storage for SafeStep telemetry."""
import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row


def connect():
    url = os.environ.get('DATABASE_URL')
    if not url:
        raise RuntimeError('DATABASE_URL is not configured')
    return psycopg.connect(url, connect_timeout=8, options='-c statement_timeout=8000', row_factory=dict_row)


def init_db():
    with connect() as conn:
        conn.execute(Path(__file__).with_name('schema.sql').read_text())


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
                            message='Database terhubung. Jalankan flask --app app init-db.')
        return dict(status='connected', connected=True, ready=True,
                    message='Database terhubung dan siap digunakan.')
    except Exception:
        return dict(status='disconnected', connected=False, ready=False,
                    message='Koneksi database gagal. Periksa konfigurasi dan jaringan server.')
