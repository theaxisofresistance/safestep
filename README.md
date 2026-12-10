# SafeStep AI — Flask monitoring

Run with Python 3.10 or newer:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Set DATABASE_URL to your Neon PostgreSQL connection string in .env.
flask --app app init-db
flask --app app run --debug
```

Open http://127.0.0.1:5000. Flask serves the dashboard and `/api/logs`. Demo and MQTT work without a database; persistent logs require `DATABASE_URL`. Create a Neon PostgreSQL database, copy its connection string (including `sslmode=require`) into `.env`, and run `flask --app app init-db` once before starting the server. This command creates the table in `schema.sql` and can be run again safely. The Flask CLI loads `.env` through python-dotenv. Keep the database connection string on the server.

For production, set environment variables and run `gunicorn app:app --bind 0.0.0.0:8000` behind your HTTPS hosting service.

POST /api/logs: JSON body containing roll/pitch (degrees) and distance (cm) only. Additional fields are ignored. Returns 201 on success. GET /api/logs?limit=1000: newest first, maximum 1000 records per request. PostgreSQL retains the latest 10,000 global logs; each insert and retention cleanup runs in one transaction. Dashboard loads latest 1000, displays 100, graphs latest 60, polls every 5 seconds, supports CSV export with Roll (°), Pitch (°), and Distance (cm). Clear view never deletes database rows. Demo and direct MQTT data are local only and not persisted. For persistent logs send HTTPS POST directly from device (or an external MQTT bridge). No user identity/location is collected. The log endpoints are public: anyone with the URL can read logs and submit telemetry. Avoid excessive write frequency: send every 5 seconds or on class change, independent of local safety inference. With continuous 5-second logging, 10,000 rows cover ~13.9 hours for one device. Review provider quotas and retention before use.

Dashboard starts offline. Click Load live logs in Connect monitoring API; no API key is required. Test using:
```bash
curl -X POST http://127.0.0.1:5000/api/logs -H 'Content-Type: application/json' -d '{"roll":-1.46,"pitch":25.45,"distance":34.2}'
curl 'http://127.0.0.1:5000/api/logs?limit=10'
```
Run `python -m unittest -v` for Flask route and mocked storage tests. ESP32 snippet in examples/telemetry.ino is an integration helper, not full inference firmware. Supply verified TLS root CA for deployed endpoint, Wi-Fi connection and actual sensor/model results. Never disable certificate verification. Run upload in a separate low-priority task/queue so network failures do not delay local haptic warning. No hardware/cloud deployment has been tested.

Dashboard mengecek koneksi Neon saat dibuka dan setiap 30 detik; tombol **Cek koneksi** menjalankan pemeriksaan manual. Endpoint `GET /api/database/status` memeriksa koneksi dan akses tabel: `connected` (HTTP 200), `not_configured`, `schema_missing`, atau `disconnected` (HTTP 503). Respons tidak memuat kredensial database.

Log sensor memakai tabel `sensor_logs` dengan tiga nilai sensor dan nomor urut internal. Setelah memperbarui aplikasi, jalankan `flask --app app init-db` untuk membuat tabel ini. Tabel lama `telemetry_logs` tidak dihapus atau ditampilkan. Demo dan MQTT tetap menampilkan klasifikasi di monitoring utama; riwayat dan CSV hanya memuat tiga nilai sensor.
