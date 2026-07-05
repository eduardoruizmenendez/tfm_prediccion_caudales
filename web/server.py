"""Servidor local de visualización del predictor de caudal del Urumea.

Uso:
    python3 web/server.py
    Abre http://localhost:5000 en el navegador.

Requiere:
    pip install flask boto3
    AWS credentials configuradas para eu-south-2.
"""
import json
import boto3
from flask import Flask, request, jsonify, render_template_string

FUNCTION_NAME = "tfm-caudales-predict"
REGION = "eu-south-2"
LAMBDA = boto3.client("lambda", region_name=REGION)

app = Flask(__name__)

HTML = r"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Urumea · Predicción de Nivel</title>
<style>
  /* ── Tokens ────────────────────────────────────────────── */
  :root {
    --ground:      #0B1929;
    --surface:     #122035;
    --border:      #1E3352;
    --text:        #DDE8F2;
    --muted:       #6B8BAE;
    --accent:      #E8A234;
    --green:       #3EC47A;
    --blue-xgb:    #4A9FD4;
    --purple-lstm: #A07EE8;
    --font-mono:   'Courier New', Courier, monospace;
    --font-ui:     system-ui, -apple-system, sans-serif;
  }

  *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }

  body {
    background: var(--ground);
    color: var(--text);
    font-family: var(--font-ui);
    font-size: 14px;
    line-height: 1.5;
    min-height: 100vh;
    display: grid;
    grid-template-rows: auto 1fr auto;
  }

  /* ── Header ────────────────────────────────────────────── */
  header {
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding: 14px 28px;
    display: flex;
    align-items: center;
    gap: 16px;
  }
  .logo-mark {
    width: 36px; height: 36px;
    background: var(--accent);
    border-radius: 2px;
    display: flex; align-items: center; justify-content: center;
    font-family: var(--font-mono);
    font-size: 11px;
    font-weight: 700;
    color: var(--ground);
    letter-spacing: 0.05em;
    flex-shrink: 0;
  }
  .header-title { display: flex; flex-direction: column; }
  .header-title strong {
    font-size: 15px;
    font-weight: 600;
    letter-spacing: 0.04em;
    text-transform: uppercase;
  }
  .header-title span {
    font-family: var(--font-mono);
    font-size: 11px;
    color: var(--muted);
    letter-spacing: 0.08em;
    text-transform: uppercase;
  }
  .header-badge {
    margin-left: auto;
    font-family: var(--font-mono);
    font-size: 11px;
    color: var(--muted);
    letter-spacing: 0.08em;
    display: flex; align-items: center; gap: 8px;
  }
  .status-dot {
    width: 7px; height: 7px;
    border-radius: 50%;
    background: var(--green);
    box-shadow: 0 0 6px var(--green);
    animation: pulse 2s ease-in-out infinite;
  }
  @keyframes pulse { 0%,100%{opacity:1} 50%{opacity:.4} }

  /* ── Main layout ───────────────────────────────────────── */
  main {
    display: grid;
    grid-template-columns: 300px 1fr;
    gap: 0;
    height: 100%;
  }

  /* ── Panel de parámetros ────────────────────────────────── */
  .params-panel {
    background: var(--surface);
    border-right: 1px solid var(--border);
    padding: 24px 20px;
    display: flex;
    flex-direction: column;
    gap: 20px;
    overflow-y: auto;
  }
  .panel-label {
    font-family: var(--font-mono);
    font-size: 10px;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    color: var(--muted);
    margin-bottom: 14px;
    display: flex; align-items: center; gap: 8px;
  }
  .panel-label::after {
    content: '';
    flex: 1;
    height: 1px;
    background: var(--border);
  }

  .param-row { display: flex; flex-direction: column; gap: 6px; }
  .param-row label {
    font-size: 12px;
    color: var(--muted);
    display: flex; justify-content: space-between; align-items: center;
  }
  .param-row label span {
    font-family: var(--font-mono);
    font-size: 13px;
    color: var(--text);
    min-width: 52px;
    text-align: right;
  }

  input[type="range"] {
    -webkit-appearance: none;
    appearance: none;
    width: 100%;
    height: 3px;
    background: var(--border);
    border-radius: 2px;
    outline: none;
    cursor: pointer;
  }
  input[type="range"]::-webkit-slider-thumb {
    -webkit-appearance: none;
    width: 14px; height: 14px;
    border-radius: 50%;
    background: var(--accent);
    cursor: pointer;
    transition: box-shadow .15s;
  }
  input[type="range"]::-webkit-slider-thumb:hover {
    box-shadow: 0 0 0 4px rgba(232,162,52,.25);
  }
  input[type="range"]:focus::-webkit-slider-thumb {
    box-shadow: 0 0 0 4px rgba(232,162,52,.35);
  }

  .btn-predict {
    width: 100%;
    padding: 11px;
    background: var(--accent);
    color: var(--ground);
    border: none;
    border-radius: 3px;
    font-family: var(--font-mono);
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0.1em;
    text-transform: uppercase;
    cursor: pointer;
    transition: opacity .15s, transform .1s;
    margin-top: 4px;
  }
  .btn-predict:hover { opacity: .88; }
  .btn-predict:active { transform: scale(.98); }
  .btn-predict:disabled { opacity: .45; cursor: not-allowed; }

  .btn-auto {
    width: 100%;
    padding: 9px;
    background: transparent;
    color: var(--muted);
    border: 1px solid var(--border);
    border-radius: 3px;
    font-family: var(--font-mono);
    font-size: 11px;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    cursor: pointer;
    transition: color .15s, border-color .15s;
  }
  .btn-auto:hover { color: var(--text); border-color: var(--muted); }

  /* ── Resultados ─────────────────────────────────────────── */
  .results-area {
    padding: 28px 32px;
    display: flex;
    flex-direction: column;
    gap: 28px;
    overflow-y: auto;
  }

  .results-header {
    display: flex;
    align-items: baseline;
    gap: 16px;
  }
  .results-title {
    font-family: var(--font-mono);
    font-size: 11px;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    color: var(--muted);
  }
  .results-ts {
    font-family: var(--font-mono);
    font-size: 11px;
    color: var(--border);
    margin-left: auto;
  }

  /* ── Gráfica de evolución del nivel ─────────────────────── */
  .chart-wrap {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 20px 22px 14px;
  }
  #levelChart {
    width: 100%;
    height: 300px;
    display: block;
    overflow: visible;
  }
  .chart-grid-line { stroke: var(--border); stroke-width: 1; }
  .chart-axis-label {
    fill: var(--muted);
    font-family: var(--font-mono);
    font-size: 11px;
  }
  .chart-band {
    fill: rgba(232,162,52,.10);
    stroke: none;
  }
  .chart-line {
    fill: none;
    stroke: var(--accent);
    stroke-width: 2.5;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
  .chart-dot {
    fill: var(--ground);
    stroke: var(--accent);
    stroke-width: 2.5;
  }
  .chart-dot-t0 { fill: var(--accent); stroke: var(--accent); }
  .chart-val-label {
    fill: var(--text);
    font-family: var(--font-mono);
    font-size: 12px;
    font-weight: 700;
    text-anchor: middle;
  }
  .chart-draw-line {
    stroke-dasharray: 2000;
    stroke-dashoffset: 2000;
    animation: drawLine 1.1s ease-out forwards;
  }
  @keyframes drawLine { to { stroke-dashoffset: 0; } }
  .chart-dot-pop { animation: dotPop .35s ease-out both; }
  @keyframes dotPop { from { opacity: 0; transform: scale(0); } to { opacity: 1; transform: scale(1); } }

  /* ── Horizons grid ──────────────────────────────────────── */
  .horizons-grid {
    display: grid;
    grid-template-columns: repeat(5, 1fr);
    gap: 12px;
  }

  .horizon-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 4px;
    padding: 16px 14px 14px;
    display: flex;
    flex-direction: column;
    gap: 10px;
    position: relative;
    overflow: hidden;
    transition: border-color .2s;
  }
  .horizon-card:hover { border-color: var(--muted); }
  .horizon-card::before {
    content: '';
    position: absolute;
    top: 0; left: 0; right: 0;
    height: 2px;
    background: var(--accent);
    opacity: 0;
    transition: opacity .2s;
  }
  .horizon-card:hover::before { opacity: 1; }

  .h-label {
    font-family: var(--font-mono);
    font-size: 10px;
    letter-spacing: 0.12em;
    text-transform: uppercase;
    color: var(--muted);
  }

  .h-tribunal {
    font-family: var(--font-mono);
    font-size: 28px;
    font-weight: 700;
    color: var(--text);
    line-height: 1;
    letter-spacing: -0.02em;
  }
  .h-tribunal span {
    font-size: 12px;
    font-weight: 400;
    color: var(--muted);
    letter-spacing: 0;
  }

  /* Uncertainty bar — el riesgo estético: muestra la brecha XGB/BiLSTM */
  .uncertainty-track {
    position: relative;
    height: 24px;
    background: var(--ground);
    border-radius: 2px;
    overflow: visible;
  }
  .uncertainty-range {
    position: absolute;
    top: 4px; bottom: 4px;
    border-radius: 2px;
    background: rgba(232,162,52,.18);
    border: 1px solid rgba(232,162,52,.35);
    transition: left .4s, width .4s;
  }
  .uncertainty-dot {
    position: absolute;
    top: 50%; transform: translateY(-50%);
    width: 10px; height: 10px;
    border-radius: 50%;
    background: var(--accent);
    box-shadow: 0 0 6px rgba(232,162,52,.5);
    transition: left .4s;
    z-index: 1;
  }
  .uncertainty-ends {
    position: absolute;
    top: 0; left: 0; right: 0; bottom: 0;
    display: flex; align-items: center;
    justify-content: space-between;
    padding: 0 2px;
    pointer-events: none;
  }
  .uncertainty-ends span {
    font-family: var(--font-mono);
    font-size: 9px;
    color: var(--muted);
    line-height: 1;
  }

  .h-models {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .h-model-row {
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 11px;
  }
  .h-model-name {
    font-family: var(--font-mono);
    font-size: 9px;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    padding: 2px 5px;
    border-radius: 2px;
  }
  .xgb-label { background: rgba(74,159,212,.12); color: var(--blue-xgb); }
  .lstm-label { background: rgba(160,126,232,.12); color: var(--purple-lstm); }
  .h-model-val {
    font-family: var(--font-mono);
    font-size: 12px;
    color: var(--muted);
  }

  /* ── Estado vacío / cargando ─────────────────────────────── */
  .empty-state {
    flex: 1;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 14px;
    color: var(--muted);
  }
  .empty-state .big-glyph {
    font-family: var(--font-mono);
    font-size: 48px;
    color: var(--border);
    line-height: 1;
  }
  .empty-state p {
    font-size: 13px;
    text-align: center;
    max-width: 240px;
    line-height: 1.6;
  }

  .loading-spinner {
    display: none;
    width: 20px; height: 20px;
    border: 2px solid var(--border);
    border-top-color: var(--accent);
    border-radius: 50%;
    animation: spin .8s linear infinite;
    margin: 0 auto;
  }
  @keyframes spin { to { transform: rotate(360deg); } }

  /* ── Metadata strip ─────────────────────────────────────── */
  .meta-strip {
    display: flex;
    gap: 24px;
    padding: 14px 0 0;
    border-top: 1px solid var(--border);
  }
  .meta-item { display: flex; flex-direction: column; gap: 2px; }
  .meta-key {
    font-family: var(--font-mono);
    font-size: 9px;
    letter-spacing: 0.12em;
    text-transform: uppercase;
    color: var(--muted);
  }
  .meta-val {
    font-family: var(--font-mono);
    font-size: 13px;
    color: var(--text);
  }

  /* ── Footer ─────────────────────────────────────────────── */
  footer {
    background: var(--surface);
    border-top: 1px solid var(--border);
    padding: 10px 28px;
    display: flex;
    align-items: center;
    gap: 12px;
  }
  footer span {
    font-family: var(--font-mono);
    font-size: 10px;
    letter-spacing: 0.1em;
    color: var(--border);
    text-transform: uppercase;
  }
  footer span b { color: var(--muted); font-weight: 600; }

  .error-msg {
    background: rgba(220,60,60,.1);
    border: 1px solid rgba(220,60,60,.3);
    border-radius: 3px;
    padding: 10px 14px;
    font-family: var(--font-mono);
    font-size: 12px;
    color: #f47;
    display: none;
  }

  @media (prefers-reduced-motion: reduce) {
    * { animation: none !important; transition: none !important; }
  }
</style>
</head>
<body>

<header>
  <div class="logo-mark">URU</div>
  <div class="header-title">
    <strong>Río Urumea</strong>
    <span>Sistema de Alerta Temprana · UNIR MIA TFM 2026</span>
  </div>
  <div class="header-badge">
    <div class="status-dot" id="statusDot"></div>
    <span id="statusText">SISTEMA ACTIVO</span>
  </div>
</header>

<main>
  <!-- ── Panel de parámetros ── -->
  <aside class="params-panel">
    <div>
      <div class="panel-label">Condiciones hidro</div>
      <div style="display:flex;flex-direction:column;gap:16px;">

        <div class="param-row">
          <label>Nivel del río (t₀) <span id="val-nivel">0.50 m</span></label>
          <input type="range" id="nivel_actual" min="0.4" max="2.5" step="0.01" value="0.5"
                 oninput="document.getElementById('val-nivel').textContent=parseFloat(this.value).toFixed(2)+' m'">
        </div>

      </div>
    </div>

    <div>
      <div class="panel-label">Meteorología actual</div>
      <div style="display:flex;flex-direction:column;gap:16px;">

        <div class="param-row">
          <label>Precipitación (tp) <span id="val-tp">0.0 mm/h</span></label>
          <input type="range" id="tp" min="0" max="16" step="0.1" value="0"
                 oninput="document.getElementById('val-tp').textContent=parseFloat(this.value).toFixed(1)+' mm/h'">
        </div>

        <div class="param-row">
          <label>Temperatura (t2m) <span id="val-t2m">14.5 °C</span></label>
          <input type="range" id="t2m" min="-5" max="40" step="0.5" value="14.5"
                 oninput="document.getElementById('val-t2m').textContent=parseFloat(this.value).toFixed(1)+' °C'">
        </div>

        <div class="param-row">
          <label>Acum. 12 h <span id="val-p12">0.0 mm</span></label>
          <input type="range" id="p_acum_12h" min="0" max="120" step="0.5" value="0"
                 oninput="document.getElementById('val-p12').textContent=parseFloat(this.value).toFixed(1)+' mm'">
        </div>

        <div class="param-row">
          <label>Acum. 24 h <span id="val-p24">0.0 mm</span></label>
          <input type="range" id="p_acum_24h" min="0" max="200" step="1" value="0"
                 oninput="document.getElementById('val-p24').textContent=parseFloat(this.value).toFixed(0)+' mm'">
        </div>

      </div>
    </div>

    <div style="display:flex;flex-direction:column;gap:8px;margin-top:auto;padding-top:8px;">
      <button class="btn-predict" id="btnPredict" onclick="predict()">▶ Predecir</button>
    </div>

    <div class="error-msg" id="errorMsg"></div>
  </aside>

  <!-- ── Área de resultados ── -->
  <section class="results-area" id="resultsArea">

    <div class="empty-state" id="emptyState">
      <div class="big-glyph">~</div>
      <p>Configura las condiciones y pulsa <strong style="color:var(--accent)">Predecir</strong> para ver el caudal esperado en los próximos horizontes.</p>
      <div class="loading-spinner" id="spinner"></div>
    </div>

    <div id="resultsContent" style="display:none;flex-direction:column;gap:24px;">

      <div class="results-header">
        <span class="results-title">Evolución prevista del nivel · Tribunal Cloud</span>
        <span class="results-ts" id="resultTs">—</span>
      </div>

      <div class="chart-wrap">
        <svg id="levelChart" viewBox="0 0 900 320" preserveAspectRatio="none" role="img"
             aria-label="Curva de evolución del nivel del río previsto en las próximas 24 horas"></svg>
      </div>

      <div class="horizons-grid" id="horizonsGrid"></div>

      <div class="meta-strip" id="metaStrip"></div>

    </div>

  </section>
</main>

<footer>
  <span>Tribunal Cloud &nbsp;·&nbsp; <b>XGBoost + BiLSTM</b> &nbsp;·&nbsp; Ensemble 50/50</span>
  <span style="margin-left:auto;">eu-south-2 &nbsp;·&nbsp; <b>tfm-caudales-predict</b></span>
</footer>

<script>
const HORIZONS = ['t+1','t+4','t+8','t+12','t+24'];

function getParams() {
  return {
    nivel_actual: parseFloat(document.getElementById('nivel_actual').value),
    tp:           parseFloat(document.getElementById('tp').value),
    t2m:          parseFloat(document.getElementById('t2m').value),
    p_acum_12h:   parseFloat(document.getElementById('p_acum_12h').value),
    p_acum_24h:   parseFloat(document.getElementById('p_acum_24h').value),
  };
}

function setLoading(on) {
  document.getElementById('btnPredict').disabled = on;
  document.getElementById('btnPredict').textContent = on ? '...' : '▶ Predecir';
  document.getElementById('spinner').style.display = on ? 'block' : 'none';
  document.getElementById('errorMsg').style.display = 'none';
}

function showError(msg) {
  const el = document.getElementById('errorMsg');
  el.textContent = msg;
  el.style.display = 'block';
}

async function callPredict(payload) {
  const resp = await fetch('/predict', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload),
  });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.json();
}

// Curva suave (Catmull-Rom → Bézier cúbico) que pasa por todos los puntos
function smoothPath(pts) {
  if (pts.length < 2) return pts.length ? `M ${pts[0].x} ${pts[0].y}` : '';
  let d = `M ${pts[0].x} ${pts[0].y}`;
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[i-1] || pts[i], p1 = pts[i], p2 = pts[i+1], p3 = pts[i+2] || p2;
    const cp1x = p1.x + (p2.x - p0.x) / 6, cp1y = p1.y + (p2.y - p0.y) / 6;
    const cp2x = p2.x - (p3.x - p1.x) / 6, cp2y = p2.y - (p3.y - p1.y) / 6;
    d += ` C ${cp1x.toFixed(1)} ${cp1y.toFixed(1)}, ${cp2x.toFixed(1)} ${cp2y.toFixed(1)}, ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`;
  }
  return d;
}

function renderChart(data) {
  const preds = data.predicciones;
  const W = 900, H = 320, mL = 52, mR = 30, mT = 24, mB = 38;
  const x0 = mL, x1 = W - mR, y0 = mT, y1 = H - mB;

  const HOURS  = [0, 1, 4, 8, 12, 24];
  const XLABEL = ['t₀', '+1h', '+4h', '+8h', '+12h', '+24h'];
  const trib = [data.nivel_sensor_t0, ...HORIZONS.map(h => preds[h].tribunal)];
  const hi   = [data.nivel_sensor_t0, ...HORIZONS.map(h => Math.max(preds[h].xgb, preds[h].bilstm))];
  const lo   = [data.nivel_sensor_t0, ...HORIZONS.map(h => Math.min(preds[h].xgb, preds[h].bilstm))];

  const ALERT = 1.5; // umbral de alerta del sistema temprano
  const allV = [...trib, ...hi, ...lo, ALERT];
  let vMin = Math.min(...allV), vMax = Math.max(...allV);
  const pad = Math.max((vMax - vMin) * 0.18, 0.08);
  vMin -= pad; vMax += pad;

  const sx = h => x0 + (h / 24) * (x1 - x0);
  const sy = v => y1 - ((v - vMin) / (vMax - vMin)) * (y1 - y0);

  const P  = HOURS.map((h, i) => ({ x: sx(h), y: sy(trib[i]) }));
  const PH = HOURS.map((h, i) => ({ x: sx(h), y: sy(hi[i]) }));
  const PL = HOURS.map((h, i) => ({ x: sx(h), y: sy(lo[i]) }));

  // Banda de incertidumbre = curva superior + curva inferior invertida
  const bandPath = smoothPath(PH) + ' L ' + PL.slice().reverse().map(p => `${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(' L ') + ' Z';

  // Grid horizontal (4 niveles de referencia)
  let grid = '';
  for (let k = 0; k <= 4; k++) {
    const v = vMin + (vMax - vMin) * (k / 4);
    const y = sy(v);
    grid += `<line class="chart-grid-line" x1="${x0}" y1="${y.toFixed(1)}" x2="${x1}" y2="${y.toFixed(1)}"/>`;
    grid += `<text class="chart-axis-label" x="${x0 - 10}" y="${(y + 4).toFixed(1)}" text-anchor="end">${v.toFixed(2)}</text>`;
  }

  // Etiquetas eje X
  let xlab = '';
  HOURS.forEach((h, i) => {
    xlab += `<text class="chart-axis-label" x="${sx(h).toFixed(1)}" y="${y1 + 24}" text-anchor="middle">${XLABEL[i]}</text>`;
  });

  // Línea de umbral de alerta
  const yAlert = sy(ALERT);
  const alertLine = (ALERT > vMin && ALERT < vMax)
    ? `<line x1="${x0}" y1="${yAlert.toFixed(1)}" x2="${x1}" y2="${yAlert.toFixed(1)}" stroke="#d65" stroke-width="1" stroke-dasharray="5 4" opacity="0.7"/>
       <text class="chart-axis-label" x="${x1}" y="${(yAlert - 6).toFixed(1)}" text-anchor="end" fill="#d65">alerta ${ALERT}m</text>`
    : '';

  // Puntos + etiquetas de valor
  let dots = '';
  P.forEach((p, i) => {
    const cls = i === 0 ? 'chart-dot chart-dot-t0' : 'chart-dot';
    const labY = p.y - 14 < y0 ? p.y + 22 : p.y - 12;
    dots += `<circle class="${cls} chart-dot-pop" cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="5.5" style="animation-delay:${(0.4 + i*0.1).toFixed(2)}s"><title>${XLABEL[i]}: ${trib[i].toFixed(3)} m</title></circle>`;
    dots += `<text class="chart-val-label" x="${p.x.toFixed(1)}" y="${labY.toFixed(1)}">${trib[i].toFixed(2)}</text>`;
  });

  document.getElementById('levelChart').innerHTML =
    grid + `<path class="chart-band" d="${bandPath}"/>` + alertLine +
    `<path class="chart-line chart-draw-line" d="${smoothPath(P)}"/>` + dots + xlab;
}

function renderResults(data) {
  const preds = data.predicciones;
  renderChart(data);

  // Calcular rango global para escalar las barras de incertidumbre
  let allVals = [];
  HORIZONS.forEach(h => {
    allVals.push(preds[h].xgb, preds[h].bilstm, preds[h].tribunal);
  });
  const globalMin = Math.min(...allVals) - 0.02;
  const globalMax = Math.max(...allVals) + 0.02;
  const globalRange = globalMax - globalMin || 0.01;

  function toPercent(v) {
    return Math.max(2, Math.min(98, ((v - globalMin) / globalRange) * 100));
  }

  const grid = document.getElementById('horizonsGrid');
  grid.innerHTML = '';

  HORIZONS.forEach(h => {
    const p = preds[h];
    const xgbPct = toPercent(p.xgb);
    const lstmPct = toPercent(p.bilstm);
    const tribPct = toPercent(p.tribunal);
    const leftPct  = Math.min(xgbPct, lstmPct);
    const widthPct = Math.abs(xgbPct - lstmPct);

    const card = document.createElement('div');
    card.className = 'horizon-card';
    card.innerHTML = `
      <div class="h-label">${h} horas</div>
      <div class="h-tribunal">${p.tribunal.toFixed(3)}<span> m</span></div>
      <div class="uncertainty-track" title="Rango XGBoost–BiLSTM: ${Math.abs(p.xgb - p.bilstm).toFixed(4)} m">
        <div class="uncertainty-range" style="left:${leftPct}%;width:${Math.max(widthPct,1.5)}%"></div>
        <div class="uncertainty-dot"  style="left:calc(${tribPct}% - 5px)"></div>
        <div class="uncertainty-ends">
          <span>${globalMin.toFixed(2)}</span>
          <span>${globalMax.toFixed(2)}</span>
        </div>
      </div>
      <div class="h-models">
        <div class="h-model-row">
          <span class="h-model-name xgb-label">XGBoost</span>
          <span class="h-model-val">${p.xgb.toFixed(3)} m</span>
        </div>
        <div class="h-model-row">
          <span class="h-model-name lstm-label">BiLSTM</span>
          <span class="h-model-val">${p.bilstm.toFixed(3)} m</span>
        </div>
      </div>`;
    grid.appendChild(card);
  });

  document.getElementById('resultTs').textContent = data.fecha_ejecucion + ' UTC';

  const strip = document.getElementById('metaStrip');
  strip.innerHTML = `
    <div class="meta-item">
      <span class="meta-key">Nivel t₀</span>
      <span class="meta-val">${data.nivel_sensor_t0.toFixed(3)} m</span>
    </div>
    <div class="meta-item">
      <span class="meta-key">Cuenca</span>
      <span class="meta-val">${data.cuenca}</span>
    </div>
    <div class="meta-item">
      <span class="meta-key">Incertidumbre máx.</span>
      <span class="meta-val">${Math.max(...HORIZONS.map(h => Math.abs(preds[h].xgb - preds[h].bilstm))).toFixed(4)} m</span>
    </div>`;

  document.getElementById('emptyState').style.display = 'none';
  const rc = document.getElementById('resultsContent');
  rc.style.display = 'flex';
}

async function predict() {
  setLoading(true);
  try {
    const data = await callPredict(getParams());
    renderResults(data);
  } catch(e) {
    showError('Error al invocar Lambda: ' + e.message);
  } finally {
    setLoading(false);
  }
}

async function predictAuto() {
  setLoading(true);
  try {
    const data = await callPredict({});
    // Actualizar sliders con los valores reales que usó la Lambda
    if (data.nivel_sensor_t0 !== undefined) {
      const s = document.getElementById('nivel_actual');
      s.value = Math.min(Math.max(data.nivel_sensor_t0, s.min), s.max);
      document.getElementById('val-nivel').textContent = parseFloat(s.value).toFixed(2) + ' m';
    }
    renderResults(data);
  } catch(e) {
    showError('Error al leer sensores: ' + e.message);
  } finally {
    setLoading(false);
  }
}
</script>
</body>
</html>"""

@app.route("/")
def index():
    return render_template_string(HTML)

@app.route("/predict", methods=["POST"])
def predict():
    payload = request.get_json(force=True) or {}

    response = LAMBDA.invoke(
        FunctionName=FUNCTION_NAME,
        InvocationType="RequestResponse",
        Payload=json.dumps(payload).encode(),
    )

    result = json.loads(response["Payload"].read())

    if "FunctionError" in response:
        return jsonify({"error": result.get("errorMessage", "Lambda error")}), 500

    return jsonify(result)


if __name__ == "__main__":
    print("🌊 Servidor Urumea arrancando en http://localhost:5000")
    app.run(debug=False, port=5000)
