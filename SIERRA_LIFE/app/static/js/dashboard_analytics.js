/* Home analytics. Local SVG renderer; no CDN, polling, or extra data requests. */
(() => {
  'use strict';
  const root = document.getElementById('smartHomeRoot');
  if (!root || root.dataset.analyticsInitialized === '1') return;
  root.dataset.analyticsInitialized = '1';
  const NS = 'http://www.w3.org/2000/svg';
  const keys = ['primary', 'secondary', 'tertiary', 'quaternary', 'quinary', ...Array.from({length: 27}, (_, i) => `series_${i + 5}`)];
  const palette = ['#5145ed', '#f59e0b', '#10b981', '#0ea5e9', '#f45d83', '#8b5cf6', '#14b8a6', '#e87924', '#64748b', '#c75cc9'];
  const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
  const instances = new Map();
  const counters = new Map();
  const number = value => Number.isFinite(Number(value)) ? Number(value) : 0;
  const format = (value, digits = 2) => number(value).toLocaleString('en-US', {maximumFractionDigits: digits});
  const compact = value => number(value).toLocaleString('en-US', {notation: 'compact', maximumFractionDigits: 1});
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const mix = (a, b, t) => a + (b - a) * t;
  const svgNode = (tag, attrs = {}, text) => {
    const node = document.createElementNS(NS, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, String(value));
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const element = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  // Legacy categories without a server color still keep their color when reordered.
  const stableColor = identity => {
    let hash = 2166136261;
    for (const letter of String(identity)) hash = Math.imul(hash ^ letter.codePointAt(0), 16777619);
    return palette[(hash >>> 0) % palette.length];
  };
  const suppliedColor = value => /^#[0-9a-f]{6}$/i.test(String(value)) ? value : null;
  const niceStep = range => {
    const raw = Math.max(range, 1e-9) / 4;
    const power = Math.pow(10, Math.floor(Math.log10(raw)));
    return [1, 2, 2.5, 5, 10].find(v => v * power >= raw) * power;
  };
  function arc(cx, cy, radius, inner, start, span) {
    if (span <= 0.000001) return '';
    const angle = a => [cx + radius * Math.cos(a), cy + radius * Math.sin(a)];
    const inside = a => [cx + inner * Math.cos(a), cy + inner * Math.sin(a)];
    // Two arcs also represent a complete circle when only one parameter is visible.
    const mid = start + span / 2, end = start + span;
    return `M ${angle(start)} A ${radius} ${radius} 0 0 1 ${angle(mid)} A ${radius} ${radius} 0 0 1 ${angle(end)} L ${inside(end)} A ${inner} ${inner} 0 0 0 ${inside(mid)} A ${inner} ${inner} 0 0 0 ${inside(start)} Z`;
  }

  class AnalyticsChart {
    constructor(host, previous) {
      this.host = host;
      this.data = JSON.parse(host.querySelector('[data-analytics-data]').textContent);
      this.points = (this.data.points || []).map(p => ({...p, label: String(p.label ?? '')}));
      this.type = this.data.type || 'BAR';
      this.donut = ['DONUT', 'PIE'].includes(this.type);
      this.horizontal = ['HORIZONTAL_BAR', 'RANKING'].includes(this.type);
      this.line = ['LINE', 'MULTI_LINE'].includes(this.type);
      this.stacked = ['STACKED_BAR', 'PERCENT_STACKED_BAR'].includes(this.type);
      this.percent = this.type === 'PERCENT_STACKED_BAR';
      this.series = keys.filter((key, index) => index === 0 || this.points.some(p => Object.hasOwn(p, key)));
      this.labels = this.series.map(key => String(this.data.series?.[keys.indexOf(key)] || (key === 'primary' ? 'Quantity' : `Series ${keys.indexOf(key) + 1}`)));
      this.byPoint = this.donut || this.series.length === 1;
      this.parameters = this.byPoint ? this.points.map(p => p.label) : this.labels;
      const occurrences = new Map();
      this.ids = this.parameters.map((label, index) => {
        const identity = this.byPoint ? this.points[index].metric_key || label : this.data.series_keys?.[keys.indexOf(this.series[index])] || label;
        const count = occurrences.get(identity) || 0;
        occurrences.set(identity, count + 1);
        return `${this.byPoint ? 'point' : 'series'}:${identity}:${count}`;
      });
      this.selected = this.ids.map(id => previous?.has(id) ? previous.get(id) : true);
      this.stage = host.querySelector('[data-chart-stage]');
      this.controls = host.querySelector('[data-chart-controls]');
      this.status = host.querySelector('[data-chart-selection-status]');
      this.abort = new AbortController();
      this.stage.replaceChildren();
      this.svg = svgNode('svg', {class: 'smart-chart-svg', role: 'img', 'aria-label': this.data.title});
      this.stage.append(this.svg);
      this.empty = element('div', 'smart-chart-empty');
      this.empty.hidden = true;
      this.stage.append(this.empty);
      this.tooltip = element('div', 'smart-chart-tooltip');
      this.tooltip.setAttribute('role', 'status');
      this.tooltip.hidden = true;
      this.stage.append(this.tooltip);
      this.stage.tabIndex = 0;
      this.stage.setAttribute('aria-label', `${this.data.title}. Use arrow keys to inspect values. Escape closes the tooltip.`);
      this.stage.addEventListener('pointermove', e => this.pointer(e), {signal: this.abort.signal});
      // A touch pointer leaves on finger lift. Keep that value available
      // until the user inspects another mark, changes focus or taps away.
      this.stage.addEventListener('pointerup', e => { if(e.pointerType==='touch') this.pointer(e); }, {signal: this.abort.signal});
      this.stage.addEventListener('pointerleave', e => { if(e.pointerType!=='touch') this.hideTooltip(); }, {signal: this.abort.signal});
      this.stage.addEventListener('focusout', () => this.hideTooltip(), {signal: this.abort.signal});
      this.stage.addEventListener('keydown', e => this.keyboard(e), {signal: this.abort.signal});
      this.buildControls();
      this.host.querySelector('[data-chart-select-all]').addEventListener('click', () => this.select(true), {signal: this.abort.signal});
      this.host.querySelector('[data-chart-select-none]').addEventListener('click', () => this.select(false), {signal: this.abort.signal});
      this.target = this.targetState();
      this.state = {...this.target, values: this.target.values.map(row => row.map(() => 0)), reveal: 0};
      this.resize();
      this.updateControls();
      if ('ResizeObserver' in window) {
        this.observer = new ResizeObserver(() => {
          const {width, height} = this.stage.getBoundingClientRect();
          if (Math.abs(width - this.width) < 1 && Math.abs(height - this.height) < 1) return;
          cancelAnimationFrame(this.resizeFrame);
          this.resizeFrame = requestAnimationFrame(() => this.resize());
        });
        this.observer.observe(this.stage);
      }
      if ('IntersectionObserver' in window) {
        this.visibleObserver = new IntersectionObserver(entries => {
          if (entries.some(e => e.isIntersecting)) { this.visibleObserver.disconnect(); this.start(); }
        }, {threshold: 0.08});
        this.visibleObserver.observe(host);
      } else this.start();
    }
    snapshot() { return new Map(this.ids.map((id, i) => [id, this.selected[i]])); }
    seriesColor(index) {
      const sourceIndex = keys.indexOf(this.series[index]);
      return suppliedColor(this.data.series_colors?.[sourceIndex]) || stableColor(this.data.series_keys?.[sourceIndex] || this.labels[index]);
    }
    pointColor(index) {
      const point = this.points[index];
      // A one-series dated line represents one metric, so its marks match its path.
      if (this.line) return this.seriesColor(0);
      return suppliedColor(point?.color) || stableColor(point?.metric_key || point?.label);
    }
    parameterColor(index) { return this.byPoint ? this.pointColor(index) : this.seriesColor(index); }
    isSelected(point, series) { return this.selected[this.byPoint ? point : series]; }
    targetState() {
      const values = this.points.map((p, i) => this.series.map((key, s) => this.isSelected(i, s) ? (this.donut ? Math.max(0, number(p[key])) : number(p[key])) : 0));
      const weights = this.selected.map(v => v ? 1 : 0);
      let low = 0, high = 0;
      values.forEach(row => {
        if (this.stacked) {
          low = Math.min(low, row.reduce((sum, v) => sum + Math.min(0, v), 0));
          high = Math.max(high, row.reduce((sum, v) => sum + Math.max(0, v), 0));
        } else { low = Math.min(low, ...row); high = Math.max(high, ...row); }
      });
      if (this.percent) { low = low < 0 ? -100 : 0; high = 100; }
      else {
        const step = niceStep(high - low || 1);
        low = Math.floor(low / step) * step;
        high = Math.ceil(high / step) * step;
        if (high === low) high = low + 1;
      }
      return {values, weights, low, high, reveal: 1};
    }
    buildControls() {
      this.buttons = this.parameters.map((label, index) => {
        const button = element('button', 'smart-chart-parameter');
        button.type = 'button';
        button.dataset.chartParameter = String(index);
        button.style.setProperty('--parameter-color', this.parameterColor(index));
        const swatch = element('span', 'smart-chart-swatch');
        swatch.setAttribute('aria-hidden', 'true');
        button.append(swatch, element('span', 'smart-chart-parameter-name', label));
        if (this.donut) {
          button.append(element('span', 'smart-chart-parameter-value', format(Math.max(0, number(this.points[index].primary)))));
          button.append(element('span', 'smart-chart-parameter-share'));
        }
        button.addEventListener('click', () => { this.selected[index] = !this.selected[index]; this.changed(); }, {signal: this.abort.signal});
        this.controls.append(button);
        return button;
      });
      this.controls.classList.toggle('is-distribution', this.donut);
    }
    updateControls() {
      const count = this.selected.filter(Boolean).length;
      this.host.dataset.selectedCount = String(count);
      const total = this.donut ? this.points.reduce((sum, p, i) => sum + (this.selected[i] ? Math.max(0, number(p.primary)) : 0), 0) : 0;
      this.buttons.forEach((button, i) => {
        button.setAttribute('aria-pressed', String(this.selected[i]));
        button.title = `${this.selected[i] ? 'Hide' : 'Show'} ${this.parameters[i]}`;
        if (this.donut) button.querySelector('.smart-chart-parameter-share').textContent = this.selected[i] && total > 0 ? `${format(Math.max(0, number(this.points[i].primary)) / total * 100, 1)}%` : '—';
      });
      this.status.textContent = `${count} of ${this.selected.length} selected · Click to show or hide`;
      this.host.querySelector('[data-chart-select-all]').disabled = count === this.selected.length;
      this.host.querySelector('[data-chart-select-none]').disabled = count === 0;
      this.empty.textContent = count === 0 ? 'No parameters selected. Choose a legend item or All.' : 'No values for the selected parameters.';
      const nonzero = this.target.values.some(row => row.some(v => v !== 0));
      this.empty.hidden = count > 0 && nonzero;
      this.svg.setAttribute('aria-label', `${this.data.title}. ${count} of ${this.selected.length} parameters selected${this.donut ? `. Selected total ${format(total)} ${this.data.unit || ''}` : ''}.`);
    }
    select(value) { this.selected.fill(value); this.changed(); }
    changed() {
      this.hideTooltip();
      this.target = this.targetState();
      this.updateControls();
      this.animate(420);
    }
    start() {
      if (this.started) return;
      this.started = true;
      this.animate(1050);
    }
    animate(duration) {
      cancelAnimationFrame(this.frame);
      const from = this.state, to = this.target, start = performance.now();
      this.host.dataset.animating = 'true';
      const tick = now => {
        if (!this.host.isConnected) return;
        const progress = motion.matches ? 1 : clamp((now - start) / duration, 0, 1);
        const t = 1 - Math.pow(1 - progress, 3);
        this.state = {
          values: to.values.map((row, i) => row.map((v, s) => mix(from.values[i][s], v, t))),
          weights: to.weights.map((v, i) => mix(from.weights[i], v, t)),
          low: mix(from.low, to.low, t), high: mix(from.high, to.high, t), reveal: mix(from.reveal, 1, t)
        };
        this.draw();
        if (progress < 1) this.frame = requestAnimationFrame(tick);
        else this.host.dataset.animating = 'false';
      };
      this.frame = requestAnimationFrame(tick);
    }
    resize() {
      if (!this.host.isConnected) return;
      const rect = this.stage.getBoundingClientRect();
      this.width = Math.max(180, rect.width); this.height = Math.max(180, rect.height);
      this.svg.setAttribute('viewBox', `0 0 ${this.width} ${this.height}`);
      this.svg.replaceChildren(svgNode('title', {}, this.data.title));
      if (this.donut) this.buildDonut(); else this.buildPlot();
      this.draw();
    }
    buildDonut() {
      const cx = this.width / 2, cy = this.height / 2;
      const radius = Math.min(this.width / 2 - 14, this.height / 2 - 12, 170);
      this.ring = {cx, cy, radius, inner: this.type === 'PIE' ? 0 : radius * 0.62};
      this.svg.append(svgNode('circle', {cx, cy, r: radius, class: 'smart-chart-ring-track'}));
      this.marks = this.points.map((p, i) => {
        const path = svgNode('path', {fill: this.pointColor(i), class: 'smart-chart-mark smart-chart-sector', 'data-point': i, 'data-series': 0});
        this.svg.append(path); return path;
      });
      if (this.type !== 'PIE') {
        this.svg.append(svgNode('circle', {cx, cy, r: this.ring.inner, class: 'smart-chart-ring-hole'}));
        this.svg.append(svgNode('text', {x: cx, y: cy - 17, 'text-anchor': 'middle', class: 'smart-chart-total-caption'}, 'SELECTED TOTAL'));
        this.totalNode = svgNode('text', {x: cx, y: cy + 14, 'text-anchor': 'middle', class: 'smart-chart-total'}, '0');
        this.svg.append(this.totalNode);
        this.svg.append(svgNode('text', {x: cx, y: cy + 36, 'text-anchor': 'middle', class: 'smart-chart-unit'}, this.data.unit || this.labels[0]));
      }
    }
    buildPlot() {
      const w = this.width, h = this.height;
      this.plot = {left: this.horizontal ? clamp(w * 0.28, 80, 160) : 52, right: w - 14, top: 18, bottom: h - (this.horizontal ? 28 : 46)};
      const {left, right, top, bottom} = this.plot;
      this.axis = Array.from({length: 5}, () => {
        const line = svgNode('line', {class: 'smart-chart-gridline'});
        const label = svgNode('text', {class: 'smart-chart-axis-label', 'text-anchor': this.horizontal ? 'middle' : 'end'});
        this.svg.append(line, label); return {line, label};
      });
      this.svg.append(svgNode('text', {x: left, y: 10, class: 'smart-chart-unit'}, this.percent ? '% of selected quantity' : this.data.unit || ''));
      this.labelEvery = Math.max(1, Math.ceil(this.points.length / Math.max(1, Math.floor((right - left) / 70))));
      this.categoryLabels = this.points.map((p, i) => {
        const available = this.horizontal ? left - 15 : (right - left) / Math.max(1, this.points.length) * this.labelEvery - 5;
        const maxChars = Math.max(4, Math.floor(available / 6));
        const visible = p.label.length > maxChars ? p.label.slice(0, maxChars - 1) + '…' : p.label;
        const label = svgNode('text', {'data-point': i, class: 'smart-chart-axis-label smart-chart-category', 'text-anchor': this.horizontal ? 'end' : 'middle'}, visible);
        label.append(svgNode('title', {}, p.label));
        this.svg.append(label); return label;
      });
      this.paths = this.line ? this.series.map((_, s) => {
        const path = svgNode('path', {fill: 'none', stroke: this.seriesColor(s), 'stroke-width': 2.5, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', class: 'smart-chart-line'});
        this.svg.append(path); return path;
      }) : [];
      this.marks = this.points.map((p, i) => this.series.map((_, s) => {
        const mark = svgNode(this.line ? 'circle' : 'rect', {fill: this.byPoint ? this.pointColor(i) : this.seriesColor(s), class: 'smart-chart-mark', 'data-point': i, 'data-series': s, ...(this.line ? {r: 4} : {rx: this.stacked ? 1 : 4})});
        this.svg.append(mark); return mark;
      }));
    }
    draw() {
      if (!this.state) return;
      const state = this.state;
      if (this.donut) {
        const values = state.values.map(row => row[0]);
        const total = values.reduce((a, b) => a + b, 0);
        const {cx, cy, radius, inner} = this.ring;
        let start = -Math.PI / 2;
        this.marks.forEach((path, i) => {
          const span = total > 0 ? values[i] / total * Math.PI * 2 * state.reveal : 0;
          const gap = values.filter(v => v > 0.001).length > 1 ? Math.min(0.009, span / 5) : 0;
          path.setAttribute('d', arc(cx, cy, radius, inner, start + gap / 2, Math.max(0, span - gap)));
          path.style.pointerEvents = this.selected[i] ? '' : 'none';
          start += span;
        });
        if (this.totalNode) {
          this.totalNode.textContent = total >= 1e8 ? compact(total) : format(total, 0);
          this.totalNode.setAttribute('font-size', String(Math.min(30, this.ring.inner * 1.5 / Math.max(1, this.totalNode.textContent.length) * 1.6)));
        }
        this.host.dataset.visibleTotal = String(total);
        return;
      }
      const {left, right, top, bottom} = this.plot;
      const range = state.high - state.low || 1;
      const x = v => left + (v - state.low) / range * (right - left);
      const y = v => bottom - (v - state.low) / range * (bottom - top);
      this.axis.forEach(({line, label}, i) => {
        const value = state.low + range * i / 4;
        if (this.horizontal) {
          line.setAttribute('x1', x(value)); line.setAttribute('x2', x(value)); line.setAttribute('y1', top); line.setAttribute('y2', bottom);
          label.setAttribute('x', x(value)); label.setAttribute('y', bottom + 20);
        } else {
          line.setAttribute('x1', left); line.setAttribute('x2', right); line.setAttribute('y1', y(value)); line.setAttribute('y2', y(value));
          label.setAttribute('x', left - 9); label.setAttribute('y', y(value) + 4);
        }
        label.textContent = this.percent ? `${format(value, 0)}%` : (Math.abs(value) >= 10000 ? compact(value) : format(value, range < 1 ? 3 : range < 10 ? 2 : 1));
      });
      const group = (this.horizontal ? bottom - top : right - left) / Math.max(1, this.points.length);
      const seriesWeights = this.byPoint ? this.series.map(() => 1) : state.weights;
      const seriesWidth = seriesWeights.reduce((a, b) => a + b, 0) || 1;
      const breadth = Math.min(this.horizontal ? 32 : 52, group * 0.7 / (this.stacked ? 1 : seriesWidth));
      const paths = this.series.map(() => []);
      this.points.forEach((p, i) => {
        const center = (this.horizontal ? top : left) + group * (i + 0.5);
        const label = this.categoryLabels[i];
        label.setAttribute('x', this.horizontal ? left - 10 : center);
        label.setAttribute('y', this.horizontal ? center + 4 : bottom + 22);
        label.style.opacity = this.byPoint ? String(0.35 + 0.65 * state.weights[i]) : '1';
        label.style.visibility = !this.horizontal && i % this.labelEvery !== 0 ? 'hidden' : '';
        const denominator = this.percent ? state.values[i].reduce((sum, v) => sum + Math.abs(v), 0) : 1;
        let positive = 0, negative = 0, preceding = 0;
        this.series.forEach((key, s) => {
          let value = state.values[i][s];
          if (this.percent) value = denominator ? value / denominator * 100 * state.reveal : 0;
          const mark = this.marks[i][s], weight = state.weights[this.byPoint ? i : s];
          const offset = this.stacked ? 0 : (preceding + seriesWeights[s] / 2 - seriesWidth / 2) * breadth;
          preceding += seriesWeights[s];
          const base = this.stacked ? (value >= 0 ? positive : negative) : 0;
          const end = base + value;
          if (value >= 0) positive = end; else negative = end;
          if (this.line) {
            mark.setAttribute('cx', center); mark.setAttribute('cy', y(value));
            paths[s].push(`${i === 0 ? 'M' : 'L'} ${center} ${y(value)}`);
          } else if (this.horizontal) {
            mark.setAttribute('x', Math.min(x(base), x(end))); mark.setAttribute('y', center + offset - breadth * 0.43);
            mark.setAttribute('width', Math.abs(x(end) - x(base))); mark.setAttribute('height', breadth * 0.86);
          } else {
            mark.setAttribute('x', center + offset - breadth * 0.43); mark.setAttribute('y', Math.min(y(base), y(end)));
            mark.setAttribute('width', breadth * 0.86); mark.setAttribute('height', Math.abs(y(base) - y(end)));
          }
          mark.style.opacity = String(weight);
          mark.style.pointerEvents = this.isSelected(i, s) ? '' : 'none';
        });
      });
      this.paths.forEach((path, s) => {
        // A hidden category is a gap, never a fabricated zero on a line chart.
        if (this.byPoint) {
          let penDown = false;
          const d = this.points.map((_, i) => {
            if (!this.selected[i]) { penDown = false; return ''; }
            const command = `${penDown ? 'L' : 'M'} ${left + group * (i + 0.5)} ${y(state.values[i][s])}`;
            penDown = true; return command;
          }).join(' ');
          path.setAttribute('d', d);
        } else path.setAttribute('d', paths[s].join(' '));
        path.style.opacity = String(this.byPoint ? 1 : state.weights[s]);
      });
      this.host.dataset.axisMax = String(state.high);
    }
    pointer(event) {
      const target = event.target.closest('[data-point]');
      if (!target) return this.hideTooltip();
      const i = Number(target.dataset.point), s = target.dataset.series === undefined ? null : Number(target.dataset.series);
      const box = this.stage.getBoundingClientRect();
      this.showTooltip(i, s, event.clientX - box.left, event.clientY - box.top);
    }
    keyboard(event) {
      if (event.key === 'Escape') return this.hideTooltip();
      if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key)) return;
      event.preventDefault();
      const available = this.points.map((_, i) => i).filter(i => this.series.some((_, s) => this.isSelected(i, s)));
      if (!available.length) return;
      const dir = ['ArrowLeft', 'ArrowUp'].includes(event.key) ? -1 : 1;
      const current = available.indexOf(this.keyboardPoint);
      this.keyboardPoint = available[(current + dir + available.length) % available.length];
      this.showTooltip(this.keyboardPoint, null, this.width / 2, 30);
    }
    showTooltip(i, seriesIndex, px, py) {
      const point = this.points[i];
      if (!point) return;
      this.tooltip.replaceChildren(element('strong', '', point.label));
      let count = 0;
      this.series.forEach((key, s) => {
        if (!this.isSelected(i, s) || (seriesIndex !== null && seriesIndex !== s) || (this.donut && s > 0)) return;
        const row = element('div', 'smart-chart-tooltip-row');
        const swatch = element('i'); swatch.style.backgroundColor = this.byPoint ? this.pointColor(i) : this.seriesColor(s);
        row.append(swatch, element('span', '', this.labels[s]), element('b', '', point[key] === null ? 'Not Set' : `${format(point[key])}${this.data.unit ? ` ${this.data.unit}` : ''}`));
        this.tooltip.append(row); count++;
      });
      if (!count) return this.hideTooltip();
      if (this.donut) {
        const total = this.target.values.reduce((sum, row) => sum + row[0], 0);
        this.tooltip.append(element('small', '', `${total ? format(Math.max(0, number(point.primary)) / total * 100, 1) : '0'}% of selected total`));
      }
      this.tooltip.hidden = false;
      const tw = this.tooltip.offsetWidth, th = this.tooltip.offsetHeight;
      this.tooltip.style.left = `${clamp(px + 14, 4, Math.max(4, this.width - tw - 4))}px`;
      this.tooltip.style.top = `${clamp(py - th - 12, 4, Math.max(4, this.height - th - 4))}px`;
    }
    hideTooltip() { this.tooltip.hidden = true; }
    destroy() {
      cancelAnimationFrame(this.frame); cancelAnimationFrame(this.resizeFrame);
      this.observer?.disconnect(); this.visibleObserver?.disconnect(); this.abort.abort();
    }
  }

  function mountCounters(scope) {
    scope.querySelectorAll('[data-analytics-counter]').forEach(node => {
      if (counters.has(node)) return;
      const value = number(node.dataset.analyticsCounter), original = node.textContent;
      const prefix = /^SAR\s/.test(original) ? 'SAR ' : '';
      const digits = node.dataset.counterDecimals === '0' ? 0 : 2;
      node.setAttribute('aria-label', original);
      const state = {frame: 0, observer: null};
      counters.set(node, state);
      node.textContent = prefix + '0';
      const start = () => {
        const started = performance.now();
        const tick = now => {
          if (!node.isConnected) return;
          const t = motion.matches ? 1 : clamp((now - started) / 1050, 0, 1);
          node.textContent = prefix + format(value * (1 - Math.pow(1 - t, 3)), digits);
          if (t < 1) state.frame = requestAnimationFrame(tick); else node.textContent = original;
        };
        state.frame = requestAnimationFrame(tick);
      };
      if ('IntersectionObserver' in window) {
        state.observer = new IntersectionObserver(entries => {
          if (entries.some(e => e.isIntersecting)) { state.observer.disconnect(); start(); }
        });
        state.observer.observe(node);
      } else start();
    });
  }
  const mount = (scope = root, previous) => {
    scope.querySelectorAll('[data-analytics-chart]').forEach(host => {
      if (instances.has(host)) return;
      try { instances.set(host, new AnalyticsChart(host, previous)); }
      catch (error) {
        host.querySelector('[data-chart-stage]').textContent = 'Chart unavailable. Refresh this widget to retry.';
        console.error('Home chart initialization failed', error);
      }
    });
    mountCounters(scope);
  };
  const unmount = scope => {
    let previous;
    for (const [host, chart] of instances) {
      if (scope.contains(host)) { previous = chart.snapshot(); chart.destroy(); instances.delete(host); }
    }
    for (const [node, state] of counters) {
      if (scope.contains(node)) { cancelAnimationFrame(state.frame); state.observer?.disconnect(); counters.delete(node); }
    }
    return previous;
  };
  window.APEX_ANALYTICS = Object.freeze({mount, unmount});
  mount();
})();
