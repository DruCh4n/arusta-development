// Charts for the dashboard and reports. Each <div data-chart="ID"> reads its data from <script type="application/json" id="ID">.
// One series per chart in the brand violet; recessive hairline grid; values in text colours; a tooltip on every mark.
// Every chart also has a table view in the page (a <details> under it), so nothing depends on seeing the colours.
(function () {
  const C = {
    brand: '#6236f5', wash: 'rgba(98, 54, 245, 0.10)', text: '#0f172a', muted: '#64748b', grid: '#e2e8f0', surface: '#ffffff',
    ramp: ['#f3f0ff', '#d4caff', '#b5a2fe', '#9070fb', '#6236f5', '#4420b1', '#22105a'],  // brand 50 → 950, light → dark
  };
  const FONT = '"Inter Variable", Inter, system-ui, sans-serif';
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  function money(lang) {
    const full = new Intl.NumberFormat('id-ID');
    const units = lang === 'en' ? [[1e9, 'B'], [1e6, 'M'], [1e3, 'K']] : [[1e9, ' M'], [1e6, ' jt'], [1e3, ' rb']];
    return {
      full: (v) => 'Rp ' + full.format(Math.round(v || 0)),
      short: (v) => {
        for (const [n, u] of units) if (Math.abs(v) >= n) return (v / n).toLocaleString('id-ID', { maximumFractionDigits: 1 }) + u;
        return full.format(v);
      },
    };
  }

  const tooltip = {
    backgroundColor: C.surface, borderColor: C.grid, borderWidth: 1, padding: [8, 12],
    textStyle: { color: C.text, fontFamily: FONT, fontSize: 13 }, extraCssText: 'border-radius:12px;box-shadow:0 8px 24px rgb(15 23 42 / .08);',
  };
  const axisText = { color: C.muted, fontFamily: FONT, fontSize: 12 };

  function option(d) {
    const m = money(d.lang);
    // Tooltips are HTML: names come from the shop's own data (branch, product), so they are always escaped.
    const tip = (label, value, extra) => `<div style="font-weight:600">${esc(label)}</div><div>${m.full(value)}</div>` + (extra ? `<div style="color:${C.muted}">${esc(extra)}</div>` : '');
    if (d.type === 'heatmap') {
      const max = Math.max(1, ...d.data.map((x) => x[2]));
      return {
        tooltip: { ...tooltip, formatter: (p) => tip(d.y[p.value[1]] + ' · ' + d.x[p.value[0]], p.value[2]) },
        grid: { left: 44, right: 8, top: 8, bottom: 56, containLabel: false },
        xAxis: { type: 'category', data: d.x, axisLine: { show: false }, axisTick: { show: false }, axisLabel: { ...axisText, interval: 1 }, splitArea: { show: false } },
        yAxis: { type: 'category', data: d.y, inverse: true, axisLine: { show: false }, axisTick: { show: false }, axisLabel: axisText },
        visualMap: { min: 0, max, calculable: false, orient: 'horizontal', left: 'center', bottom: 0, itemWidth: 12, itemHeight: 120,
          inRange: { color: C.ramp }, text: [m.short(max), '0'], textStyle: axisText },
        series: [{ type: 'heatmap', data: d.data, itemStyle: { borderColor: C.surface, borderWidth: 2, borderRadius: 4 },
          emphasis: { itemStyle: { borderColor: C.text, borderWidth: 1 } } }],
      };
    }
    const horizontal = !!d.horizontal;
    const cat = { type: 'category', data: d.labels, axisTick: { show: false }, axisLine: { lineStyle: { color: C.grid } },
      axisLabel: { ...axisText, hideOverlap: true } };
    const val = { type: 'value', splitLine: { lineStyle: { color: C.grid, width: 1 } }, axisLabel: { ...axisText, formatter: m.short } };
    const extra = (i) => (d.counts ? d.counts[i] + ' ' + d.count_label : '');
    const base = {
      grid: { left: 8, right: horizontal ? 64 : 12, top: 16, bottom: 8, containLabel: true },
      tooltip: { ...tooltip, trigger: 'axis', axisPointer: { type: d.type === 'line' ? 'line' : 'shadow', lineStyle: { color: C.muted },
        shadowStyle: { color: 'rgba(98,54,245,0.06)' } },
        formatter: (ps) => tip(ps[0].name, ps[0].value, extra(ps[0].dataIndex)) },
      // horizontal bars carry direct value labels, so their value axis shows only the grid
      xAxis: horizontal ? { ...val, axisLabel: { show: false } } : cat, yAxis: horizontal ? { ...cat, inverse: true } : val,
    };
    if (d.type === 'line') {
      return { ...base, series: [{ type: 'line', data: d.values, smooth: false, symbol: 'circle', symbolSize: 8, showSymbol: false,
        lineStyle: { width: 2, color: C.brand }, itemStyle: { color: C.brand, borderColor: C.surface, borderWidth: 2 },
        areaStyle: { color: C.wash }, emphasis: { focus: 'none' } }] };
    }
    return { ...base, series: [{ type: 'bar', data: d.values, barMaxWidth: 24, itemStyle: { color: C.brand,
      borderRadius: horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0] },
      label: horizontal ? { show: true, position: 'right', color: C.text, fontFamily: FONT, fontSize: 12, formatter: (p) => m.short(p.value) } : { show: false },
      emphasis: { itemStyle: { color: '#4420b1' } } }] };
  }

  function draw(el) {
    const src = document.getElementById(el.dataset.chart);
    if (!src || !window.echarts) return;
    const d = JSON.parse(src.textContent);
    const chart = window.echarts.init(el, null, { renderer: 'svg' });
    chart.setOption(option(d));
    new ResizeObserver(() => chart.resize()).observe(el);
  }
  function all() { document.querySelectorAll('[data-chart]').forEach(draw); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', all); else all();
})();
