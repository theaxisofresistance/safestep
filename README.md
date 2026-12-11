# SafeStep AI — one-file Streamlit application

`app.py` contains the dashboard, MQTT live monitoring, sensor validation, database schema, and manual Neon PostgreSQL logging. There is no separate bridge process. Deploy `app.py` and `requirements.txt`; the machine-learning folder is not required for this dashboard.

## Local run

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Set DATABASE_URL to your Neon connection string, including sslmode=require.
streamlit run app.py
```

Open http://localhost:8501 and click **Buat tabel database** once if the table has not been created. This is safe to run again and leaves existing data intact. MQTT starts automatically (live monitoring also works without DATABASE_URL), reconnects after connection loss, and resubscribes. The MQTT panel shows connection status and counts of received and invalid messages. Background callbacks never call Streamlit APIs.

## Streamlit Community Cloud

1. Push `app.py` and `requirements.txt` to your GitHub repository.
2. Create a Streamlit Community Cloud app and select `app.py` as the entrypoint.
3. Add the following in the app's Secrets settings:

```toml
DATABASE_URL = "postgresql://USER:PASSWORD@YOUR-NEON-HOST/DBNAME?sslmode=require"
MQTT_HOST = "broker.hivemq.com"
MQTT_PORT = 8883
MQTT_TOPIC = "safestep/telemetry"
```

4. Open the app, then click **Buat tabel database** if the database status reports a missing table.
5. Send sensor data from ESP32 to the same MQTT host, TLS port, and topic.

Streamlit Secrets or environment variables can also set MQTT_USERNAME and MQTT_PASSWORD for brokers that need authentication. The default public broker does not need credentials. Keep DATABASE_URL private.

## Sending sensor data

```json
{"roll": -1.46, "pitch": 25.45, "distance": 34.2}
```

ESP32 → public MQTT broker → receiver inside `app.py` → live Streamlit monitoring. MQTT data is never inserted into Neon. Use the manual sensor form for database logging.

Default: `broker.hivemq.com:8883`, TLS with system CA verification, topic `safestep/telemetry`. The firmware `examples/telemetry-baseline.ino` now publishes MQTT directly to the same host, TLS port, and topic. Fill WIFI_SSID and WIFI_PASSWORD before uploading, install PubSubClient through Arduino Library Manager, and place the generated `safestep_normal_xgb.h` beside the sketch. An Amazon Root CA 1 certificate is embedded; NTP synchronizes the device clock before TLS connections. Networking runs in a separate low-priority FreeRTOS task, while local sensing, inference, Serial output, and LED updates stay in the sensor loop. Actual compilation and hardware/broker testing have not been performed here; Arduino CLI and the generated model header are unavailable in this workspace.

The topic is public: anyone can read or publish data. Change its project suffix on both the app and device if sharing this code. Broker details: https://www.hivemq.com/mqtt/public-mqtt-broker/ . Use test sensor readings only.

## Dashboard behavior

- MQTT uses one cached receiver per running app process, shared across browser sessions and reruns. Run one application instance per topic to avoid duplicate inserts; do not also run an old bridge.
- Logs and CSV contain only Roll (°), Pitch (°), and Distance (cm), with an internal database sequence for ordering. The `sensor_logs` table retains 10,000 rows; existing legacy `telemetry_logs` data is untouched.
- Database mode refreshes up to 1,000 readings every five seconds and charts the latest 60. The database connection check runs every 30 seconds and can be triggered manually.
- Demo readings remain in the browser session; a manual input form saves readings to Neon.
- MQTT readings stay in memory (latest reading and 60 chart samples), with the live panel refreshing every second. No MQTT readings are saved to Neon or exported in CSV. Counters reset on restart. Messages arriving while the app is stopped, restarting, or sleeping are not collected.
- Community Cloud apps without traffic sleep after 12 hours. The integrated MQTT receiver cannot collect data while the hosting process is asleep. For continuous unattended collection, use an always-running host. See https://docs.streamlit.io/deploy/streamlit-community-cloud/manage-your-app .
- There are no Flask HTTP endpoints.

Run `python -m unittest -v` for validation, database-status, MQTT lifecycle, live message counters, and Streamlit UI tests.

## Baseline firmware format

`examples/telemetry-baseline.ino` prints at baud 115200, every 100 ms:

```text
Roll:-1.46 Pitch:25.45 Yaw:0.00 Distance:34.20 LED:0 Flag:NORMAL
```

The receiver supports these Serial lines (including the original tab separators) forwarded through MQTT, and JSON using lower-case or firmware-style capitalized field names. It shows the firmware's Flag, Yaw, LED, and live Roll/Pitch/Distance; it does not recreate the model prediction. Supported flags are NORMAL, UNEVEN, STEP_DOWN, HOLE, UNCERTAIN, and SENSOR_ERROR. The dashboard marks readings stale after five seconds without an arrival; this is a network status, separate from the firmware's 100/250 ms sensor freshness checks.

The firmware uses Distance=-1 for ultrasonic failures. SENSOR_ERROR or out-of-range readings remain visible in live monitoring, with gaps in the live chart. MQTT never writes to Neon; only readings submitted through the manual form are stored and exported; valid baseline distance is 2–400 cm. A Serial-format checker in the dashboard validates pasted lines without saving them. At a 100 ms publishing rate, the 10,000-row retention spans approximately 16.7 minutes; throttle forwarded messages if longer retention is needed.

Realtime MQTT is independent of Neon configuration: the live panel works even without DATABASE_URL. Database history and its CSV export remain separate from the live MQTT panel.

## ESP32 MQTT setup

- Set WIFI_SSID and WIFI_PASSWORD in `examples/telemetry-baseline.ino`.
- Use an ESP32 board with the Arduino ESP32 core and the PubSubClient library. Copy the generated `safestep_normal_xgb.h` into the sketch folder. Keep the `.ino` file in an Arduino sketch folder with the same basename.
- Defaults match Streamlit: broker.hivemq.com, TLS port 8883, topic safestep/telemetry. Synchronize any custom topic changes on both ends.
- Firmware sends roll, pitch, yaw, distance, led, and flag as JSON every 250 ms. Serial output stays at 100 ms. Invalid sensors publish SENSOR_ERROR (including distance=-1 for ultrasonic timeout), so the dashboard can show failures live.
- The one-slot snapshot queue overwrites old readings. MQTT publishes QoS 0, non-retained, and drops queued readings older than one second. There is no replay or database logging of MQTT data.
- Wi-Fi retries every 10 seconds; MQTT retries every five seconds. TLS checks remain enabled. NTP must be reachable for initial certificate verification. The model input order remains predictTerrain(pitch, roll, distance).
