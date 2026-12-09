const $ = s => document.querySelector(s);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const num = (v, d = 0) => v == null ? '–' : v.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
const sum = a => a.reduce((s, v) => s + (v || 0), 0);
const mean = a => { const v = a.filter(x => x != null); return v.length ? sum(v) / v.length : null; };
const signed = v => (v > 0 ? '+' : '') + num(v, 2);

const PAGES = {
  overview: ['PORTFOLIO MONITOR', 'Overview', 'Monitor system demand and forecast accuracy across the supply portfolio.'],
  analysis: ['DEMAND FORECASTING', 'Forecast Analysis', 'Compare measured demand against forecasts and inspect weather effects.'],
  models: ['VALIDATION BENCHMARK', 'Model Performance', 'Benchmark validation accuracy across both forecasting models.'],
  data: ['DATA PIPELINE', 'Data Management', 'Upload, validate, and review electricity consumption datasets.'],
  config: ['FORECAST OPERATIONS', 'Forecast Configuration', 'Set the model, evaluation window, and forecast output for a new run.'],
  settings: ['WORKSPACE ADMIN', 'Settings', 'Manage workspace preferences and alert settings.'],
};

let S = { dataset: null, uploads: [], job: { status: 'idle' }, xgboost: true };
let R = null;              // latest forecast result
let resolution = 'hourly'; // analysis view
let period = 'forecast';   // analysis view
let showTemp = true;
let previewSheet = 'hourly';
let polling = false;

const store = {
  get() {
    const d = { name: 'Analyst', notifyDone: true, notifyFail: true };
    try { return { ...d, ...JSON.parse(localStorage.getItem('energycast') || '{}') }; } catch { return d; }
  },
  set(v) { try { localStorage.setItem('energycast', JSON.stringify(v)); } catch { /* storage blocked */ } },
};

function toast(message, bad) {
  const t = $('#toast');
  t.textContent = message;
  t.className = bad ? 'bad' : '';
  t.style.display = 'block';
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.style.display = 'none'), 6000);
}

async function api(url, options = {}) {
  const res = await fetch(url, { ...options, headers: { 'X-EnergyCast': '1', ...options.headers } });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.error || `Request failed (${res.status})`);
  return body;
}

async function refresh() {
  try {
    S = await api('/api/state');
    R = S.has_result ? (R && R.run_id === S.run_id ? R : await api('/api/result')) : null;
    $('#serverStatus').textContent = '● Systems operational';
    $('#serverStatus').className = 'ok';
  } catch {
    $('#serverStatus').textContent = '● Server unreachable';
    $('#serverStatus').className = 'down';
  }
}

/* ---------- shared pieces ---------- */
const kpi = (label, value, unit, note = '') =>
  `<div class="card kpi"><div class="label">${label}</div><div class="value">${value}<em>${unit}</em></div><div class="note">${note}</div></div>`;

const chartCard = (id, title, sub, series = [], tools = '') => `
  <div class="card" data-title="${esc(title)}">
    <div class="row between card-head">
      <div><h2>${title}</h2><div class="sub">${sub}</div></div>
      <div class="row">${series.length ? `<div class="legend">${series.map(s => `<span><i style="background:${s.color}"></i>${s.name}</span>`).join('')}</div>` : ''}${tools}</div>
    </div>
    <div id="${id}"></div>
  </div>`;

const COLORS = { actual: '#60a5fa', forecast: '#2dd4bf', alt: '#f59e0b', temp: '#f87171' };
const day = s => s.slice(0, 10);
const span = dates => dates.length ? `${day(dates[0])} → ${day(dates[dates.length - 1])}` : '';
const toMWh = a => a.map(v => v == null ? null : v / 1000);

function emptyState() {
  const has = S.dataset;
  return `<div class="card empty">
    <h2>${has ? 'Dataset ready, no forecast yet' : 'No data uploaded'}</h2>
    <p>${has ? 'Run a forecast to see results here.' : 'Add an Excel workbook with Hourly and Customer sheets.'}</p>
    <a class="btn primary" href="#${has ? 'config' : 'data'}">${has ? 'Configure forecast' : 'Upload data'}</a>
  </div>`;
}

function daily(dates, values, how = sum) {
  const groups = new Map();
  dates.forEach((d, i) => {
    if (!groups.has(day(d))) groups.set(day(d), []);
    groups.get(day(d)).push(values[i]);
  });
  return { labels: [...groups.keys()], values: [...groups.values()].map(v => v.every(x => x == null) ? null : how(v)) };
}

/* ---------- pages ---------- */
const views = {
  overview() {
    if (!R) return [emptyState()];
    const v = R.validation, f = R.forecast, m = R.metrics[R.selected];
    const fp = f.pred[R.selected] || [];
    const series = [{ name: 'Actual', color: COLORS.actual }, { name: 'Forecast', color: COLORS.forecast }];
    const html = `
      <div class="grid g4">
        ${kpi('Total forecasted consumption', fp.length ? num(sum(fp) / 1e6, 1) : '–', 'GWh', fp.length ? span(f.dates) : 'No future rows in dataset')}
        ${kpi('Actual consumption', num(sum(v.actual) / 1e6, 1), 'GWh', 'Validation ' + span(v.dates))}
        ${kpi('Forecast MAPE', num(m.mape, 2), '%', R.selected + ' on validation')}
        ${kpi('Total volume error', signed(m.volume_error), '%', Math.abs(m.volume_error) <= 2 ? 'Within ±2% tolerance' : 'Outside ±2% tolerance')}
      </div>
      ${chartCard('c1', 'Actual vs forecasted consumption', 'Hourly load in MWh · validation period', series, '<a class="btn" href="#analysis">View analysis</a>')}
      <div class="grid g2">
        ${chartCard('c2', 'Daily consumption', 'Actual and forecast energy · MWh', series)}
        ${chartCard('c3', 'Hourly consumption', 'Average load by hour of day · MWh', series)}
        ${chartCard('c4', 'Temperature vs consumption', 'Daily peak load (MWh) by mean temperature (°C)')}
        <div class="card"><h2>Model comparison</h2><div class="sub">Validation MAPE</div>
          <dl>${Object.entries(R.metrics).map(([n, x]) => `<dt>${n}${n === R.best ? ' · <span class="badge">Best</span>' : ''}</dt><dd>${num(x.mape, 2)}%</dd>`).join('')}</dl>
          <h2 style="margin-top:26px">Latest forecast</h2>
          <dl><dt>Run</dt><dd>${esc(R.run_id)} <span class="badge">Complete</span></dd>
          <dt>Completed</dt><dd>${esc(R.completed)}</dd><dt>Dataset</dt><dd>${esc(R.dataset)}</dd>
          <dt>Window</dt><dd>${span(f.dates) || 'Validation only'}</dd></dl>
        </div>
      </div>`;
    const mount = () => {
      const pred = v.pred[R.selected];
      const lines = (a, p) => [{ name: 'Actual', color: COLORS.actual, data: a }, { name: 'Forecast', color: COLORS.forecast, data: p, dash: true }];
      Charts.line($('#c1'), { labels: v.dates, series: lines(toMWh(v.actual), toMWh(pred)), unit: 'MWh' });
      const da = daily(v.dates, v.actual), dp = daily(v.dates, pred);
      Charts.line($('#c2'), { labels: da.labels, series: lines(toMWh(da.values), toMWh(dp.values)), unit: 'MWh', height: 260 });
      const hours = [...Array(24).keys()];
      const byHour = a => hours.map(h => mean(a.filter((_, i) => +v.dates[i].slice(11, 13) === h)));
      Charts.line($('#c3'), { labels: hours.map(h => String(h).padStart(2, '0') + ':00'), series: lines(toMWh(byHour(v.actual)), toMWh(byHour(pred))), unit: 'MWh', height: 260 });
      Charts.scatter($('#c4'), R.history.scatter.map(([t, p]) => [t, p / 1000]), { xUnit: '°C', yUnit: 'MWh', color: COLORS.forecast });
    };
    return [html, mount];
  },

  analysis() {
    if (!R) return [emptyState()];
    const hasFuture = R.forecast.dates.length > 0;
    const p = hasFuture ? period : 'validation';
    const block = R[p], pred = block.pred[R.selected];
    const peak = Math.max(...pred);
    const seg = (name, current, items) => `<div class="seg" data-seg="${name}">${items.map(([k, l]) => `<button data-v="${k}" class="${k === current ? 'on' : ''}">${l}</button>`).join('')}</div>`;

    let labels, actual = null, forecast, temp = null, unit = 'MWh';
    if (resolution === 'hourly') {
      labels = block.dates; forecast = toMWh(pred); temp = block.temp;
      if (p === 'validation') actual = toMWh(block.actual);
    } else if (resolution === 'daily') {
      const d = daily(block.dates, pred);
      labels = d.labels; forecast = toMWh(d.values); temp = daily(block.dates, block.temp, mean).values;
      if (p === 'validation') actual = toMWh(daily(block.dates, block.actual).values);
    } else {
      // Monthly: full actual history, with validation and forecast months overlaid.
      unit = 'GWh';
      const byMonth = (dates, vals) => dates.reduce((m, d, i) => m.set(d.slice(0, 7), (m.get(d.slice(0, 7)) || 0) + vals[i]), new Map());
      const fc = new Map([...byMonth(R.validation.dates, R.validation.pred[R.selected]), ...byMonth(R.forecast.dates, R.forecast.pred[R.selected] || [])]);
      labels = [...new Set([...R.history.months, ...fc.keys()])].sort();
      const act = new Map(R.history.months.map((m, i) => [m, R.history.monthly_actual[i]]));
      actual = labels.map(m => act.has(m) ? act.get(m) / 1e6 : null);
      forecast = labels.map(m => fc.has(m) ? fc.get(m) / 1e6 : null);
    }
    const series = [];
    if (actual) series.push({ name: 'Actual', color: COLORS.actual, data: actual });
    series.push({ name: 'Predicted', color: COLORS.forecast, data: forecast, dash: !!actual });
    if (temp && showTemp) series.push({ name: 'Temperature', color: COLORS.temp, data: temp, right: true });

    const exportRes = resolution === 'hourly' ? 'hourly' : 'daily';
    const html = `
      <div class="row between card-head">
        <div class="row">
          ${hasFuture ? seg('period', p, [['forecast', 'Forecast'], ['validation', 'Validation']]) : ''}
          ${seg('resolution', resolution, [['hourly', 'Hourly'], ['daily', 'Daily'], ['monthly', 'Monthly']])}
        </div>
        <div class="row">
          <a class="btn" href="/api/export.xlsx?resolution=${exportRes}">Download Excel</a>
          <button id="exportBtn">Export charts</button>
        </div>
      </div>
      <div class="grid g3">
        ${kpi(p === 'forecast' ? 'Total forecasted consumption' : 'Predicted consumption', num(sum(pred) / 1e6, 1), 'GWh', span(block.dates))}
        ${kpi('Peak system load', num(peak / 1000, 1), 'MWh/h', block.dates[pred.indexOf(peak)])}
        ${kpi('Mean temperature', num(mean(block.temp), 1), '°C', p === 'forecast' ? 'Weather forecast' : 'Measured')}
      </div>
      ${chartCard('main', actual ? 'Actual vs predicted demand' : 'Forecasted demand',
        `${R.selected} · ${unit}${resolution === 'monthly' ? '' : ' · drag across the chart to zoom'}`, series,
        `${temp ? `<button id="tempBtn">Temperature ${showTemp ? 'on' : 'off'}</button>` : ''}<button id="zoomBtn">Zoom in</button><button id="resetBtn">Reset zoom</button>`)}`;

    const mount = () => {
      const chart = Charts.line($('#main'), { labels, series, unit, rightUnit: '°C', height: 420, zoom: true });
      $('#zoomBtn').onclick = chart.zoomIn;
      $('#resetBtn').onclick = chart.reset;
      if ($('#tempBtn')) $('#tempBtn').onclick = () => { showTemp = !showTemp; render(); };
      $('#exportBtn').onclick = () => Charts.exportPNG($('#view'), `forecast_${R.run_id}.png`);
      document.querySelectorAll('[data-seg] button').forEach(b => b.onclick = () => {
        if (b.parentElement.dataset.seg === 'period') period = b.dataset.v; else resolution = b.dataset.v;
        render();
      });
    };
    return [html, mount];
  },

  models() {
    if (!R) return [emptyState()];
    const names = Object.keys(R.metrics), v = R.validation;
    const others = names.filter(n => n !== R.best);
    const lead = others.length ? `${num(R.metrics[others[0]].mape - R.metrics[R.best].mape, 2)} percentage points ahead of ${others[0]}` : 'Only one model was run';
    const rows = [['MAPE', 'mape', x => num(x, 2) + '%'], ['MAE', 'mae', x => num(x) + ' kWh'], ['RMSE', 'rmse', x => num(x) + ' kWh'], ['Total volume error', 'volume_error', x => signed(x) + '%']];
    const color = { XGBoost: COLORS.forecast, HistGradientBoosting: COLORS.alt };
    const series = [{ name: 'Actual', color: COLORS.actual, data: toMWh(v.actual) },
      ...names.map(n => ({ name: n, color: color[n], data: toMWh(v.pred[n]), dash: true }))];
    const html = `
      <div class="card banner"><span class="badge">Best model</span>
        <h2 style="margin-top:10px">${R.best} leads validation</h2>
        <div class="sub">${num(R.metrics[R.best].mape, 2)}% MAPE · ${lead}</div></div>
      <div class="card scroll"><h2>Validation scorecard</h2>
        <div class="sub">Lower error is better · matched training and validation windows</div>
        <table><thead><tr><th>Metric</th>${names.map(n => `<th>${n}</th>`).join('')}</tr></thead>
        <tbody>${rows.map(([label, key, f]) => `<tr><td>${label}</td>${names.map(n => `<td>${f(R.metrics[n][key])}</td>`).join('')}</tr>`).join('')}</tbody></table>
        <dl><dt>Training period</dt><dd>${span([R.training.start, R.training.end])}</dd>
        <dt>Validation period</dt><dd>${span(v.dates)}</dd>
        ${R.params ? `<dt>XGBoost parameters</dt><dd>estimators ${R.params.n_estimators} · learning rate ${R.params.learning_rate} · depth ${R.params.max_depth}</dd>` : ''}</dl>
        ${R.notes.length ? `<ul class="warn">${R.notes.map(n => `<li>${esc(n)}</li>`).join('')}</ul>` : ''}
      </div>
      ${chartCard('mc', 'Actual vs predicted demand', 'Validation period · MWh · drag to zoom', series, '<button id="resetBtn">Reset zoom</button>')}`;
    const mount = () => {
      const chart = Charts.line($('#mc'), { labels: v.dates, series, unit: 'MWh', height: 340, zoom: true });
      $('#resetBtn').onclick = chart.reset;
    };
    return [html, mount];
  },

  data() {
    const d = S.dataset;
    const running = S.job.status === 'running';
    const preview = d && (previewSheet === 'hourly'
      ? `<tr><th>Timestamp</th><th>Consumption (kWh)</th><th>Temp. (°C)</th></tr>${d.preview_hourly.map(r => `<tr><td>${r.date}</td><td>${num(r.consumption_kwh, 1)}</td><td>${num(r.temp, 1)}</td></tr>`).join('')}`
      : `<tr><th>Date</th><th>Customers</th></tr>${d.preview_customer.map(r => `<tr><td>${day(r.date)}</td><td>${num(r.cust)}</td></tr>`).join('')}`);
    const html = `
      <div class="card"><div class="row between"><h2>Upload consumption data</h2>
        ${d ? `<button class="danger" id="deleteDataset" ${running ? 'disabled' : ''}>Delete uploaded file</button>` : ''}
        </div>
        <div class="sub">Excel (.xlsx) · Two required sheets: Hourly (date, temp, consumption_kwh) and Customer (date, cust)</div>
        <div class="drop" id="drop" style="margin-top:14px">
          <p>Drag and drop your Excel workbook</p>
          <div class="row" style="justify-content:center">
            <button class="primary" id="browse">Browse files</button>
            <button id="sample">Try sample data</button>
          </div>
          <input type="file" id="file" accept=".xlsx" hidden>
        </div>
      </div>
      ${d ? `<div class="grid g2">
        <div class="card"><div class="row between"><h2>Data quality</h2><span class="badge">Passed</span></div>
          <div class="sub">${esc(d.name)} · ${num(d.size / 1048576, 1)} MB · Uploaded ${esc(d.uploaded)}</div>
          <dl><dt>Date coverage</dt><dd>${span([d.start, d.end])}</dd>
          <dt>Hourly records</dt><dd>${num(d.rows)}</dd>
          <dt>Actual hours</dt><dd>${num(d.known_rows)}</dd>
          <dt>Hours to forecast</dt><dd>${num(d.future_rows)}</dd>
          <dt>Missing hours</dt><dd>${num(d.missing_hours)}</dd></dl>
          ${d.warnings.length ? `<ul class="warn">${d.warnings.map(w => `<li>${esc(w)}</li>`).join('')}</ul>` : ''}
        </div>
        <div class="card scroll"><div class="row between"><div><h2>Data preview</h2><div class="sub">First 5 rows</div></div>
          <div class="seg">${['hourly', 'customer'].map(k => `<button data-sheet="${k}" class="${k === previewSheet ? 'on' : ''}">${k[0].toUpperCase() + k.slice(1)}</button>`).join('')}</div></div>
          <table>${preview}</table>
        </div></div>` : ''}
      <div class="card scroll"><div class="row between"><div><h2>Upload history</h2><div class="sub">Most recent imports</div></div>
        ${S.uploads.length ? '<button class="danger" id="clearUploadHistory">Clear history</button>' : ''}
        </div>
        <table><tr><th>Workbook</th><th>Uploaded</th><th>Status</th></tr>
        ${S.uploads.map(u => `<tr><td>${esc(u.name)}</td><td>${esc(u.time)}</td><td><span class="badge ${u.status === 'Passed' ? '' : 'fail'}">${esc(u.status)}</span></td></tr>`).join('') || '<tr><td colspan="3">Nothing uploaded yet.</td></tr>'}
        </table></div>`;

    const send = async (url, body) => {
      $('#browse').disabled = $('#sample').disabled = true;
      if ($('#deleteDataset')) $('#deleteDataset').disabled = true;
      $('#drop p').textContent = 'Reading and validating… large files can take a minute.';
      try {
        await api(url, { method: 'POST', body });
        toast('Dataset validated and ready.');
      } catch (e) {
        if (store.get().notifyFail) toast(e.message, true);
      }
      await refresh();
      render();
    };
    const mount = () => {
      const drop = $('#drop'), input = $('#file');
      const upload = file => {
        if (!file) return;
        const form = new FormData();
        form.append('file', file);
        send('/api/upload', form);
      };
      $('#browse').onclick = () => input.click();
      $('#sample').onclick = () => send('/api/sample');
      input.onchange = () => { const file = input.files[0]; input.value = ''; upload(file); };
      const deleteButton = $('#deleteDataset');
      if (deleteButton) deleteButton.onclick = async () => {
        if (!window.confirm('Delete the uploaded workbook and its latest forecast? Upload history will be kept.')) return;
        $('#browse').disabled = $('#sample').disabled = deleteButton.disabled = true;
        try {
          await api('/api/delete', { method: 'POST' });
          toast('Uploaded file and forecast deleted.');
        } catch (e) {
          toast(e.message, true);
        }
        await refresh();
        render();
      };
      const clearHistoryButton = $('#clearUploadHistory');
      if (clearHistoryButton) clearHistoryButton.onclick = async () => {
        if (!window.confirm('Clear all upload history? The active workbook and forecast will be kept.')) return;
        clearHistoryButton.disabled = true;
        try {
          await api('/api/history/clear', { method: 'POST' });
          toast('Upload history cleared.');
        } catch (e) {
          toast(e.message, true);
        }
        await refresh();
        render();
      };
      drop.ondragover = e => { e.preventDefault(); drop.classList.add('over'); };
      drop.ondragleave = () => drop.classList.remove('over');
      drop.ondrop = e => { e.preventDefault(); drop.classList.remove('over'); upload(e.dataTransfer.files[0]); };
      document.querySelectorAll('[data-sheet]').forEach(b => b.onclick = () => { previewSheet = b.dataset.sheet; render(); });
    };
    return [html, mount];
  },

  config() {
    const d = S.dataset;
    if (!d) return [emptyState()];
    const running = S.job.status === 'running';
    const html = `
      <form id="form">
        <div class="grid g2">
          <div class="card"><h2>Model &amp; forecast window</h2><div class="sub">Choose the estimator and output resolution</div>
            <label for="model">Forecast model</label>
            <select id="model" name="model"><option value="auto">Auto (lowest validation MAPE)</option>
              ${S.xgboost ? '<option>XGBoost</option>' : ''}<option>HistGradientBoosting</option></select>
            <label for="res">Excel output resolution</label>
            <select id="res" name="resolution"><option value="hourly">Hourly</option><option value="daily">Daily</option></select>
            <label for="val">Validation starts (training uses everything before it)</label>
            <input id="val" name="validation_start" type="date" value="${d.default_validation_start}" min="${day(d.start)}" max="${day(d.last_known)}">
            <dl><dt>Forecast window</dt><dd>${d.future_rows ? `${d.future_rows} hours after ${d.last_known} → ${d.end}` : 'No future rows'}</dd></dl>
          </div>
          <div class="card"><h2>XGBoost parameters</h2><div class="sub">Settings used for the next training run</div>
            <label class="check"><input type="checkbox" id="auto" name="auto_tune" checked> Auto-tune with grid search (slower)</label>
            <label for="lr">Learning rate</label><input id="lr" name="learning_rate" type="number" step="0.01" min="0.001" max="1" value="0.05" disabled>
            <label for="depth">Maximum depth</label><input id="depth" name="max_depth" type="number" min="1" max="15" value="5" disabled>
            <label for="est">Number of estimators</label><input id="est" name="n_estimators" type="number" min="10" max="3000" value="600" disabled>
          </div>
        </div>
        <div class="card row between">
          <div><h2>${running ? 'Forecast processing' : 'Ready to run'}</h2><div class="sub">${esc(d.name)}</div></div>
          <button class="primary" ${running ? 'disabled' : ''}>Run Forecast</button>
        </div>
      </form>`;
    const mount = () => {
      $('#auto').onchange = e => ['#lr', '#depth', '#est'].forEach(s => ($(s).disabled = e.target.checked));
      $('#form').onsubmit = async e => {
        e.preventDefault();
        const config = Object.fromEntries(new FormData(e.target));
        config.auto_tune = $('#auto').checked;
        try {
          await api('/api/run', { method: 'POST', body: JSON.stringify(config), headers: { 'Content-Type': 'application/json' } });
          e.target.querySelector('button').disabled = true;
          poll();
        } catch (err) { toast(err.message, true); }
      };
    };
    return [html, mount];
  },

  settings() {
    const p = store.get();
    const html = `
      <div class="grid g2">
        <div class="card"><h2>Profile</h2><div class="sub">Saved in this browser</div>
          <label for="name">Display name</label><input id="name" value="${esc(p.name)}" maxlength="60">
        </div>
        <div class="card"><h2>Notifications</h2><div class="sub">On-screen messages while the app is open</div>
          <label class="check"><input type="checkbox" id="nDone" ${p.notifyDone ? 'checked' : ''}> Forecast completion</label>
          <label class="check"><input type="checkbox" id="nFail" ${p.notifyFail ? 'checked' : ''}> Data validation failure</label>
        </div>
      </div>
      <div class="card"><h2>Workspace information</h2>
        <dl><dt>Workspace</dt><dd>Grid Operations</dd><dt>Energy units</dt><dd>kWh / MWh / GWh</dd>
        <dt>Timestamps</dt><dd>As written in your workbook</dd><dt>Holiday calendar</dt><dd>Georgia, incl. Orthodox Easter</dd>
        <dt>XGBoost</dt><dd>${S.xgboost ? 'Available' : 'Not installed'}</dd></dl></div>`;
    const mount = () => {
      const save = () => {
        store.set({ name: $('#name').value.trim() || 'Analyst', notifyDone: $('#nDone').checked, notifyFail: $('#nFail').checked });
        $('#userName').textContent = store.get().name;
      };
      document.querySelectorAll('#view input').forEach(i => (i.oninput = save));
    };
    return [html, mount];
  },
};

/* ---------- router ---------- */
function render() {
  const page = views[location.hash.slice(1)] ? location.hash.slice(1) : 'overview';
  const [crumb, title, subtitle] = PAGES[page];
  $('#crumb').textContent = 'ENERGYCAST / ' + crumb;
  $('#title').textContent = title;
  $('#subtitle').textContent = subtitle;
  $('#period').textContent = R ? span(R.forecast.dates.length ? R.forecast.dates : R.validation.dates) : '';
  document.querySelectorAll('#nav a').forEach(a => a.classList.toggle('active', a.hash === '#' + page));
  const [html, mount] = views[page]();
  $('#view').innerHTML = html;
  if (mount) mount();
}

async function poll() {
  if (polling) return;
  polling = true;
  const bar = $('#jobBar');
  for (;;) {
    await refresh();
    const j = S.job;
    if (j.status !== 'running') break;
    bar.hidden = false;
    $('#jobText').textContent = j.message;
    $('#jobPct').textContent = `Running · ${j.progress}%`;
    $('#jobFill').style.width = j.progress + '%';
    await new Promise(r => setTimeout(r, 800));
  }
  polling = false;
  bar.hidden = true;
  if (S.job.status === 'error') toast(S.job.error, true);
  else if (S.job.status === 'done' && store.get().notifyDone) toast('Forecast complete.');
  if (S.job.status === 'done' && location.hash === '#config') location.hash = '#analysis';
  else render();
}

let resizeTimer, lastWidth = window.innerWidth;
window.addEventListener('resize', () => {
  if (window.innerWidth === lastWidth) return;
  lastWidth = window.innerWidth;
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(render, 200);
});
window.addEventListener('hashchange', render);

(async () => {
  $('#userName').textContent = store.get().name;
  await refresh();
  render();
  if (S.job.status === 'running') poll();
})();
