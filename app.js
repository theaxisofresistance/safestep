'use strict';
const $ = id => document.getElementById(id), colors = { NORMAL: '#72dfbc', UNEVEN: '#f4cf68', STEP_DOWN: '#ffad70', HOLE: '#ff858b' }, descriptions = { NORMAL: 'Permukaan terklasifikasi normal', UNEVEN: 'Potensi permukaan tidak rata', STEP_DOWN: 'Potensi penurunan permukaan', HOLE: 'Potensi lubang / penurunan dalam' }; let logRows = [], generation = 0, readings = [], last = null, timer = null, client = null, source = 'offline', scenario = 'NORMAL', lastReceived = 0;
function state(s) { source = s; $('connection').textContent = '● ' + ({ demo: 'DEMO MODE', live: 'MQTT LIVE', offline: 'OFFLINE', connecting: 'CONNECTING', api: 'API MONITOR' }[s]); }
function ingest(d) { if (!d || !['roll', 'pitch', 'distance'].every(k => typeof d[k] === 'number' && Number.isFinite(d[k])) || d.distance <= 0 || !Object.hasOwn(colors, d.label)) return false; lastReceived = Date.now(); for (const k of ['distance', 'roll', 'pitch']) $(k).textContent = d[k].toFixed(2); $('hazard').textContent = d.label; $('hero').style.setProperty('--accent', colors[d.label]); $('desc').textContent = descriptions[d.label]; $('confidence').textContent = typeof d.confidence === 'number' && d.confidence >= 0 && d.confidence <= 1 ? (100 * d.confidence).toFixed(1) + '%' : '—'; $('updated').textContent = new Date().toLocaleTimeString('id-ID'); readings.push(d.distance); if (readings.length > 60) readings.shift(); logRows.unshift({roll: d.roll, pitch: d.pitch, distance: d.distance}); logRows = logRows.slice(0, 1000); renderHistory(); last = d.label; draw(); return true }
function draw() { const c = $('chart'), r = c.getBoundingClientRect(), dpr = window.devicePixelRatio || 1; c.width = r.width * dpr; c.height = r.height * dpr; const ctx = c.getContext('2d'); ctx.scale(dpr, dpr); const w = r.width, h = r.height, L = 38, R = w - 12, T = 12, B = h - 25; const max = Math.max(100, ...readings) * 1.05; ctx.font = '11px system-ui'; for (let i = 0; i <= 4; i++) { const y = B - (B - T) * i / 4; ctx.strokeStyle = '#28374c'; ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(R, y); ctx.stroke(); ctx.fillStyle = '#92a3bd'; ctx.fillText((max * i / 4).toFixed(0), 4, y + 4) } ctx.fillText('latest →', R - 48, h - 5); if (!readings.length) return; ctx.beginPath(); ctx.strokeStyle = '#69d4c6'; ctx.lineWidth = 2; readings.forEach((v, i) => { const x = L + (R - L) * i / Math.max(59, readings.length - 1), y = B - (B - T) * v / max; i ? ctx.lineTo(x, y) : ctx.moveTo(x, y) }); ctx.stroke(); }
function stop() { generation++; clearInterval(timer); timer = null; if (client) { client.end(true); client = null } state('offline'); $('updated').textContent = 'Data source stopped'; $('hazard').textContent = 'NO LIVE DATA'; $('desc').textContent = 'Pembacaan terakhir tidak lagi diperbarui'; $('confidence').textContent = '—'; $('hero').style.setProperty('--accent', '#a7b5cc'); }
function demoTick() { const bounds = { NORMAL: [29, 35.8], UNEVEN: [36, 47.9], STEP_DOWN: [48, 64.9], HOLE: [65, 90] }[scenario]; ingest({ roll: -1.46 + (Math.random() - .5) * 8, pitch: 25.45 + (Math.random() - .5) * 12, distance: bounds[0] + Math.random() * (bounds[1] - bounds[0]), label: scenario }) }
function reset() { logRows = []; readings = []; last = null; $('history').replaceChildren(); draw() }
$('demo').onclick = () => { stop(); reset(); state('demo'); demoTick(); timer = setInterval(demoTick, 900) }; $('stop').onclick = stop; $('clear').onclick = () => { logRows = []; renderHistory(); last = null }; document.querySelectorAll('[data-class]').forEach(b => b.onclick = () => { scenario = b.dataset.class; if (source !== 'demo') $('demo').click(); else demoTick() });
$('connect').onsubmit = e => { e.preventDefault(); if (!window.mqtt) { $('message').textContent = 'MQTT library gagal dimuat.'; return } const url = $('url').value.trim(), topic = $('topic').value.trim(); if (!url.startsWith('wss://')) { $('message').textContent = 'Gunakan URL wss://.'; return } stop(); reset(); state('connecting'); const current = window.mqtt.connect(url, { username: $('username').value || undefined, password: $('password').value || undefined, connectTimeout: 10000, reconnectPeriod: 2000 }); client = current; $('password').value = ''; current.on('connect', () => { if (client !== current) return; state('live'); current.subscribe(topic, err => { $('message').textContent = err ? 'Subscribe gagal: ' + err.message : 'Subscribed: ' + topic }) }); current.on('message', (_, payload) => { if (client !== current) return; try { if (!ingest(JSON.parse(payload.toString()))) $('message').textContent = 'Payload tidak valid.' } catch { $('message').textContent = 'Payload bukan JSON.' } }); current.on('error', err => { if (client === current) $('message').textContent = err.message }); current.on('offline', () => { if (client === current) state('connecting') }) };
setInterval(() => { if (source === 'live' && Date.now() - lastReceived > 5000) { $('hazard').textContent = 'STALE / WAITING'; $('desc').textContent = 'Tidak ada telemetry baru dalam 5 detik'; $('confidence').textContent = '—'; $('hero').style.setProperty('--accent', '#a7b5cc') } }, 1000); window.addEventListener('resize', draw); stop(); draw();

function renderHistory() {
  const body = $('history'); body.replaceChildren();
  for (const d of logRows.slice(0, 100)) {
    const tr = document.createElement('tr');
    for (const key of ['roll', 'pitch', 'distance']) {
      const td = document.createElement('td'); td.textContent = d[key].toFixed(2); tr.append(td);
    }
    body.append(tr);
  }
}
$('api-form').onsubmit = e => { e.preventDefault(); stop(); reset(); state('api'); const run = generation; let busy = false; async function poll() { if (busy || generation !== run) return; busy = true; try { const r = await fetch('/api/logs?limit=1000', { cache: 'no-store' }); if (!r.ok) throw Error('HTTP ' + r.status); const data = await r.json(); if (generation !== run) return; const rows = data.logs; logRows = rows; readings = rows.slice(0, 60).reverse().map(d => d.distance); if (rows.length) { const d = rows[0]; for (const k of ['distance', 'roll', 'pitch']) $(k).textContent = d[k].toFixed(2); $('updated').textContent = 'Log dimuat: ' + new Date().toLocaleTimeString('id-ID'); $('hazard').textContent = 'SENSOR LOG'; $('desc').textContent = 'Log hanya berisi roll, pitch, dan distance'; $('hero').style.setProperty('--accent', '#a7b5cc'); $('confidence').textContent = '—' } else { $('hazard').textContent = 'NO LOGS'; $('desc').textContent = 'Belum ada log perangkat'; $('confidence').textContent = '—' } renderHistory(); draw(); $('api-message').textContent = rows.length + ' log dimuat · refresh 5 detik'; } catch (err) { if (generation === run) { $('api-message').textContent = 'API gagal: ' + err.message; $('hazard').textContent = 'API UNAVAILABLE'; $('desc').textContent = 'Data tidak diperbarui'; $('confidence').textContent = '—'; $('hero').style.setProperty('--accent', '#a7b5cc') } } finally { busy = false } } poll(); timer = setInterval(poll, 5000) };
$('export').onclick = () => { const cols = ['roll', 'pitch', 'distance']; const csv = [['Roll (°)', 'Pitch (°)', 'Distance (cm)'].join(','), ...logRows.map(d => cols.map(k => '"' + String(d[k] ?? '').replaceAll('"', '""') + '"').join(','))].join('\n'); const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv' })); const a = document.createElement('a'); a.href = url; a.download = 'safestep-logs.csv'; a.click(); URL.revokeObjectURL(url) };


async function checkDatabase() {
  const button = $('check-database'), badge = $('database-status');
  if (button.disabled) return;
  button.disabled = true;
  badge.textContent = '● MEMERIKSA';
  badge.dataset.status = 'checking';
  $('database-message').textContent = 'Memeriksa koneksi database…';
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 15000);
  try {
    const response = await fetch('/api/database/status', {cache: 'no-store', signal: controller.signal});
    const data = await response.json();
    const labels = {connected: 'TERHUBUNG', disconnected: 'GAGAL TERHUBUNG', not_configured: 'BELUM DIKONFIGURASI', schema_missing: 'TABEL BELUM SIAP'};
    if (![200, 503].includes(response.status) || !Object.hasOwn(labels, data.status)) throw Error('Invalid status');
    badge.textContent = '● ' + labels[data.status];
    badge.dataset.status = data.status;
    $('database-message').textContent = data.message;
  } catch {
    badge.textContent = '● STATUS TIDAK TERSEDIA';
    badge.dataset.status = 'disconnected';
    $('database-message').textContent = 'Pengecekan gagal. Pastikan server Flask dapat diakses, lalu coba lagi.';
  } finally {
    clearTimeout(timeout);
    button.disabled = false;
    $('database-checked').textContent = 'Terakhir dicek: ' + new Date().toLocaleTimeString('id-ID');
  }
}
$('check-database').onclick = checkDatabase;
checkDatabase();
setInterval(checkDatabase, 30000);
