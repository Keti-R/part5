/* Small dependency-free canvas charts: line (dual axis, zoom, tooltip), scatter, horizontal bars. */
const Charts = (() => {
  const GRID = '#243047', TEXT = '#8a99b3';
  const fmt = v => v == null ? '–' : v.toLocaleString('en-US', { maximumFractionDigits: Math.abs(v) < 100 ? 1 : 0 });

  function setup(el, height) {
    el.innerHTML = '';
    el.classList.add('chart');
    const canvas = document.createElement('canvas');
    const tip = document.createElement('div');
    tip.className = 'tip';
    el.append(canvas, tip);
    const width = el.clientWidth || 600, dpr = window.devicePixelRatio || 1;
    canvas.width = width * dpr;
    canvas.height = height * dpr;
    canvas.style.height = height + 'px';
    const ctx = canvas.getContext('2d');
    ctx.scale(dpr, dpr);
    ctx.font = '11px system-ui, sans-serif';
    return { canvas, ctx, tip, width, height };
  }

  function range(values) {
    const v = values.filter(x => x != null);
    if (!v.length) return [0, 1];
    let lo = Math.min(...v), hi = Math.max(...v);
    const pad = (hi - lo) * 0.08 || 1;
    return [lo - pad, hi + pad];
  }

  function yAxis(ctx, [lo, hi], box, right, unit) {
    ctx.fillStyle = TEXT;
    ctx.textAlign = right ? 'left' : 'right';
    ctx.textBaseline = 'middle';
    for (let i = 0; i <= 4; i++) {
      const y = box.b - (box.b - box.t) * i / 4;
      ctx.fillText(fmt(lo + (hi - lo) * i / 4), right ? box.r + 7 : box.l - 7, y);
      if (!right) { ctx.strokeStyle = GRID; ctx.beginPath(); ctx.moveTo(box.l, y); ctx.lineTo(box.r, y); ctx.stroke(); }
    }
    if (unit) ctx.fillText(unit, right ? box.r + 7 : box.l - 7, box.t - 12);
  }

  /* opts: {labels, series:[{name,color,data,dash,right}], unit, rightUnit, height, zoom} */
  function line(el, opts) {
    const n = opts.labels.length;
    let from = 0, to = n - 1, drag = null;
    const api = {};

    function draw(hover) {
      const s = setup(el, opts.height || 300);
      const { ctx, width, height, canvas, tip } = s;
      const hasRight = opts.series.some(x => x.right);
      const box = { l: 56, r: width - (hasRight ? 40 : 12), t: 24, b: height - 26 };
      const slice = x => x.data.slice(from, to + 1);
      const left = range(opts.series.filter(x => !x.right).flatMap(slice));
      const right = range(opts.series.filter(x => x.right).flatMap(slice));
      const xAt = i => to === from ? (box.l + box.r) / 2 : box.l + (box.r - box.l) * (i - from) / (to - from);
      const yAt = (v, r) => { const [lo, hi] = r ? right : left; return box.b - (box.b - box.t) * (v - lo) / (hi - lo); };

      yAxis(ctx, left, box, false, opts.unit);
      if (hasRight) yAxis(ctx, right, box, true, opts.rightUnit);

      const ticks = Math.min(Math.max(2, Math.floor(width / 130)), to - from + 1);
      ctx.fillStyle = TEXT; ctx.textBaseline = 'top';
      for (let k = 0; k < ticks; k++) {
        const i = ticks === 1 ? from : Math.round(from + (to - from) * k / (ticks - 1));
        ctx.textAlign = k === 0 ? 'left' : k === ticks - 1 ? 'right' : 'center';
        const label = opts.labels[i];
        const short = label.length > 10 ? (to - from < 96 ? label.slice(5) : label.slice(5, 10)) : label;
        ctx.fillText(short, xAt(i), box.b + 8);
      }

      for (const series of opts.series) {
        ctx.strokeStyle = series.color; ctx.lineWidth = series.right ? 1 : 1.6;
        ctx.globalAlpha = series.right ? 0.6 : 1;
        ctx.setLineDash(series.dash ? [5, 4] : []);
        ctx.beginPath();
        let pen = false;
        for (let i = from; i <= to; i++) {
          const v = series.data[i];
          if (v == null) { pen = false; continue; }
          pen ? ctx.lineTo(xAt(i), yAt(v, series.right)) : ctx.moveTo(xAt(i), yAt(v, series.right));
          pen = true;
        }
        ctx.stroke();
        // dots for short series, so single points stay visible
        if (to - from < 45) for (let i = from; i <= to; i++) {
          if (series.data[i] == null) continue;
          ctx.fillStyle = series.color; ctx.beginPath();
          ctx.arc(xAt(i), yAt(series.data[i], series.right), 2.5, 0, 7); ctx.fill();
        }
        ctx.globalAlpha = 1; ctx.setLineDash([]); ctx.lineWidth = 1;
      }

      const index = e => {
        const x = e.clientX - canvas.getBoundingClientRect().left;
        return Math.max(from, Math.min(to, Math.round(from + (x - box.l) / (box.r - box.l) * (to - from))));
      };
      const base = ctx.getImageData(0, 0, canvas.width, canvas.height);
      canvas.onpointermove = e => {
        const i = index(e);
        ctx.putImageData(base, 0, 0);
        if (drag != null) {
          ctx.fillStyle = 'rgba(45,212,191,.15)';
          ctx.fillRect(xAt(drag), box.t, xAt(i) - xAt(drag), box.b - box.t);
        }
        ctx.strokeStyle = TEXT; ctx.beginPath(); ctx.moveTo(xAt(i), box.t); ctx.lineTo(xAt(i), box.b); ctx.stroke();
        tip.replaceChildren(...[opts.labels[i], ...opts.series.map(x =>
          `${x.name}: ${fmt(x.data[i])} ${x.right ? opts.rightUnit || '' : opts.unit || ''}`)].map((t, k) => {
          const d = document.createElement('div');
          d.textContent = t;
          if (k) d.style.color = opts.series[k - 1].color;
          return d;
        }));
        tip.style.display = 'block';
        tip.style.left = Math.max(0, xAt(i) + (xAt(i) > width / 2 ? -tip.offsetWidth - 12 : 12)) + 'px';
        tip.style.top = box.t + 'px';
      };
      canvas.onpointerleave = () => { ctx.putImageData(base, 0, 0); tip.style.display = 'none'; drag = null; };
      if (opts.zoom) {
        canvas.onpointerdown = e => { drag = index(e); };
        canvas.onpointerup = e => {
          const i = index(e), a = drag;
          drag = null;
          if (a != null && Math.abs(i - a) >= 2) { from = Math.min(a, i); to = Math.max(a, i); draw(); }
        };
      }
    }
    api.zoomIn = () => {
      const q = Math.floor((to - from) / 4);
      if (q >= 1) { from += q; to -= q; draw(); }
    };
    api.reset = () => { from = 0; to = n - 1; draw(); };
    api.redraw = draw;
    draw();
    return api;
  }

  function scatter(el, points, { height = 260, xUnit, yUnit, color }) {
    const { ctx, width } = setup(el, height);
    const box = { l: 56, r: width - 12, t: 24, b: height - 26 };
    const xr = range(points.map(p => p[0])), yr = range(points.map(p => p[1]));
    yAxis(ctx, yr, box, false, yUnit);
    ctx.fillStyle = TEXT; ctx.textAlign = 'center'; ctx.textBaseline = 'top';
    for (let i = 0; i <= 4; i++) {
      ctx.fillText(fmt(xr[0] + (xr[1] - xr[0]) * i / 4) + (i === 4 ? ' ' + xUnit : ''),
        box.l + (box.r - box.l - 16) * i / 4 + (i ? 0 : 8), box.b + 8);
    }
    ctx.fillStyle = color; ctx.globalAlpha = 0.45;
    for (const [x, y] of points) {
      ctx.beginPath();
      ctx.arc(box.l + (box.r - box.l) * (x - xr[0]) / (xr[1] - xr[0]),
        box.b - (box.b - box.t) * (y - yr[0]) / (yr[1] - yr[0]), 2.5, 0, 7);
      ctx.fill();
    }
  }

  /* Download one image containing every chart currently on the page. */
  function exportPNG(root, name) {
    const parts = [...root.querySelectorAll('canvas')];
    if (!parts.length) return;
    const dpr = window.devicePixelRatio || 1, pad = 24 * dpr, head = 34 * dpr;
    const out = document.createElement('canvas');
    out.width = Math.max(...parts.map(c => c.width)) + pad * 2;
    out.height = parts.reduce((s, c) => s + c.height + head, pad * 2);
    const ctx = out.getContext('2d');
    ctx.fillStyle = '#0a0f1a'; ctx.fillRect(0, 0, out.width, out.height);
    let y = pad;
    for (const c of parts) {
      ctx.fillStyle = '#e6edf7'; ctx.font = `${14 * dpr}px system-ui, sans-serif`;
      ctx.fillText(c.closest('[data-title]')?.dataset.title || '', pad, y + 16 * dpr);
      ctx.drawImage(c, pad, y + head);
      y += c.height + head;
    }
    const a = document.createElement('a');
    a.href = out.toDataURL('image/png');
    a.download = name;
    a.click();
  }

  return { line, scatter, exportPNG, fmt };
})();
