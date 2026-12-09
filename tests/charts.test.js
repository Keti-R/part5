const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function loadCharts() {
  const calls = { arcs: 0, strokes: 0, downloads: [] };
  const context = {
    scale() {},
    fillText() {},
    beginPath() {},
    moveTo() {},
    lineTo() {},
    stroke() { calls.strokes++; },
    setLineDash() {},
    arc() { calls.arcs++; },
    fill() {},
    fillRect() {},
    getImageData() { return {}; },
    putImageData() {},
    drawImage() {},
  };
  let lastAnchor;
  const document = {
    createElement(tag) {
      if (tag === 'canvas') {
        return {
          width: 0,
          height: 0,
          style: {},
          getContext: () => context,
          getBoundingClientRect: () => ({ left: 0 }),
          toDataURL: () => 'data:image/png;base64,test',
        };
      }
      if (tag === 'a') {
        lastAnchor = {
          click() { calls.downloads.push({ name: this.download, href: this.href }); },
        };
        return lastAnchor;
      }
      return {
        style: {},
        offsetWidth: 50,
        replaceChildren(...children) { this.children = children; },
      };
    },
  };
  const sandbox = { document, window: { devicePixelRatio: 1 } };
  const source = fs.readFileSync(path.join(__dirname, '..', 'static', 'charts.js'), 'utf8');
  vm.runInNewContext(`${source}\nglobalThis.Charts = Charts;`, sandbox);
  return { Charts: sandbox.Charts, calls, document, get lastAnchor() { return lastAnchor; } };
}

function makeElement() {
  const children = [];
  return {
    clientWidth: 600,
    classList: { add() {} },
    append(...elements) { children.push(...elements); },
    get children() { return children; },
    set innerHTML(value) { if (value === '') children.length = 0; },
  };
}

test('fmt handles null and formats values for chart labels', () => {
  const { Charts } = loadCharts();

  assert.equal(Charts.fmt(null), '\u2013');
  assert.equal(Charts.fmt(12.34), '12.3');
  assert.equal(Charts.fmt(1200), '1,200');
});

test('line chart draws, shows a tooltip, zooms, and resets', () => {
  const { Charts, calls } = loadCharts();
  const element = makeElement();
  const labels = Array.from({ length: 9 }, (_, i) => `2026-01-${String(i + 1).padStart(2, '0')}`);
  const chart = Charts.line(element, {
    labels,
    series: [
      { name: 'Demand', color: '#60a5fa', data: [10, 11, null, 13, 14, 15, 16, 17, 18] },
      { name: 'Temperature', color: '#f87171', data: [1, 2, 3, 4, 5, 6, 7, 8, 9], right: true },
    ],
    unit: 'kWh',
    rightUnit: 'C',
    zoom: true,
  });
  let [canvas, tip] = element.children;

  canvas.onpointermove({ clientX: 56 });
  assert.equal(tip.style.display, 'block');
  assert.equal(tip.children[0].textContent, labels[0]);
  assert.equal(tip.children[1].textContent, 'Demand: 10 kWh');

  const strokesBeforeZoom = calls.strokes;
  chart.zoomIn();
  assert.ok(calls.strokes > strokesBeforeZoom);
  [canvas] = element.children;
  canvas.onpointerdown({ clientX: 56 });
  canvas.onpointerup({ clientX: 588 });
  chart.reset();
  assert.ok(calls.strokes > strokesBeforeZoom);
});

test('scatter chart draws each point', () => {
  const { Charts, calls } = loadCharts();

  Charts.scatter(makeElement(), [[1, 2], [3, 4], [5, 6]], {
    xUnit: 'C',
    yUnit: 'kWh',
    color: '#60a5fa',
  });

  assert.equal(calls.arcs, 3);
});

test('PNG export downloads a combined chart image', () => {
  const { Charts, calls } = loadCharts();
  const canvas = {
    width: 600,
    height: 300,
    closest: () => ({ dataset: { title: 'Demand' } }),
  };

  Charts.exportPNG({ querySelectorAll: () => [canvas] }, 'forecast.png');

  assert.deepEqual(calls.downloads, [{
    name: 'forecast.png',
    href: 'data:image/png;base64,test',
  }]);
});
