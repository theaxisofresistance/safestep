"""SafeStep dashboard and telemetry API."""
import json
import math
import os
from pathlib import Path
from db import database_status, init_db, read_logs, write_log

from flask import Flask, jsonify, request, send_from_directory

ROOT = Path(__file__).resolve().parent
app = Flask(__name__, static_folder=None)
app.config['MAX_CONTENT_LENGTH'] = 4096
@app.cli.command('init-db')
def initialize_database():
    """Create the PostgreSQL tables before serving telemetry."""
    init_db()
    print('Database initialized.')


@app.get('/api/database/status')
def check_database():
    status = database_status()
    return jsonify(status), 200 if status['ready'] else 503


@app.get('/')
def dashboard():
    return send_from_directory(ROOT, 'index.html')


@app.get('/app.js')
@app.get('/style.css')
def assets():
    return send_from_directory(ROOT, request.path.lstrip('/'))


@app.after_request
def no_cache(response):
    if request.path.startswith('/api/'):
        response.headers['Cache-Control'] = 'no-store'
    return response


@app.errorhandler(413)
def too_large(_error):
    return jsonify(error='Payload too large'), 413


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


@app.route('/api/logs', methods=['GET', 'POST'])
def logs():
    if request.method == 'GET':
        try:
            limit = int(request.args.get('limit') or 100)
            if not 1 <= limit <= 1000:
                raise ValueError
        except ValueError:
            return jsonify(error='limit must be 1–1000'), 400
        try:
            return jsonify(logs=read_logs(limit), retention=10000)
        except Exception:
            return jsonify(error='Storage unavailable'), 503

    raw = request.get_data()
    if len(raw) > 4096:
        return jsonify(error='Payload too large'), 413
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return jsonify(error='Invalid JSON'), 400
    if (not isinstance(data, dict)
            or not all(number(data.get(k)) for k in ('roll', 'pitch', 'distance'))
            or abs(data['roll']) > 180 or abs(data['pitch']) > 180
            or not 0 < data['distance'] <= 400):
        return jsonify(error='Invalid telemetry'), 400
    log = {k: data[k] for k in ('roll', 'pitch', 'distance')}
    try:
        write_log(log)
        return jsonify(ok=True), 201
    except Exception:
        return jsonify(error='Storage unavailable'), 503


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
