const sectorPaceView = (() => {
  const namespace = 'http://www.w3.org/2000/svg';
  const sectors = ['S1', 'S2', 'S3'];
  const colors = ['#ffd64b', '#ff8897', '#86d2ff'];
  const tyres = {
    SOFT: ['Soft', '#f16b79'], MEDIUM: ['Medium', '#ffd64b'], HARD: ['Hard', '#e9edf6']
  };
  const dimensions = {width: 550, height: 242, left: 51, right: 16, top: 40, bottom: 200};
  let selectedLap = 0;

  function text(tag, content = '', className) {
    const node = document.createElement(tag);
    node.textContent = content;
    if (className) node.className = className;
    return node;
  }

  function svgNode(tag, attributes, content) {
    const node = document.createElementNS(namespace, tag);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
    if (content != null) node.textContent = content;
    return node;
  }

  function chart(code, points, plan, {min, max}, restartLap, onLap) {
    const {width, height, left, right, top, bottom} = dimensions;
    const distance = points.length;
    const plotWidth = width - left - right;
    const step = plotWidth / distance;
    const edge = lap => left + lap * step;
    const x = lap => edge(lap - 0.5);
    const y = seconds => bottom - (seconds - min) * (bottom - top) / (max - min);

    const figure = text('figure', '', 'strategy-sector-plot');
    const heading = text('div', '', 'sector-plot-header');
    const stintReadout = text('span', '', 'sector-stint');
    heading.append(text('strong', code), stintReadout);

    const readout = text('div', '', 'sector-readout');
    const values = sectors.map((sector, index) => {
      const cell = text('div', '', 'sector-reading');
      cell.style.setProperty('--sector-color', colors[index]);
      const value = text('output');
      value.setAttribute('aria-label', code + ' ' + sector + ' predicted time');
      cell.append(text('span', sector, 'label'), value);
      readout.append(cell);
      return value;
    });

    const svg = svgNode('svg', {viewBox: `0 0 ${width} ${height}`, role: 'img',
      'aria-label': code + ' predicted time by sector across race laps'});
    for (const lap of new Set(plan.windows.flat())) {
      svg.append(svgNode('rect', {x: edge(lap - 1), y: top, width: step, height: bottom - top,
        fill: '#8dc9ff', opacity: 0.14, class: 'sector-window', 'data-lap': lap}));
    }
    for (let i = 0; i <= 4; i++) {
      const tick = min + i * (max - min) / 4;
      svg.append(svgNode('line', {x1: left, x2: width - right, y1: y(tick), y2: y(tick),
        stroke: 'currentColor', opacity: i === 0 ? 0.45 : 0.19}),
      svgNode('text', {x: left - 8, y: y(tick) + 4, 'text-anchor': 'end', fill: 'currentColor'}, tick.toFixed(1)));
    }
    svg.append(svgNode('text', {x: 3, y: top - 7, fill: 'currentColor'}, 'Time (s)'));

    sectors.forEach((sector, index) => {
      let path = '', connected = false;
      for (const point of points) {
        const value = point.sector_times_s[index];
        if (value == null) {
          connected = false;
          continue;
        }
        path += `${connected && point.age !== 1 ? 'L' : 'M'}${x(point.lap).toFixed(2)},${y(value).toFixed(2)}`;
        connected = true;
      }
      svg.append(svgNode('path', {d: path, fill: 'none', stroke: colors[index], 'stroke-width': 2,
        'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'data-sector': sector,
        'vector-effect': 'non-scaling-stroke'}));
    });

    let previousStop = 0;
    const stintNames = [];
    [...plan.stops, distance].forEach((end, index) => {
      const [name, color] = tyres[plan.tyres[index]] || [plan.tyres[index], '#aab8d3'];
      const laneWidth = edge(end) - edge(previousStop);
      svg.append(svgNode('rect', {x: edge(previousStop) + 1, y: 7, width: Math.max(0, laneWidth - 2), height: 17,
        rx: 3, fill: color, opacity: 0.87}),
      svgNode('text', {x: (edge(previousStop) + edge(end)) / 2, y: 19, fill: '#0a1124',
        'text-anchor': 'middle', 'font-weight': 700}, laneWidth >= 48 ? name : name[0]));
      stintNames.push(`${name} L${previousStop + 1}–${end}`);
      previousStop = end;
    });
    plan.stops.forEach(lap => {
      const marker = svgNode('line', {x1: edge(lap), x2: edge(lap), y1: 25, y2: bottom,
        stroke: '#e9edf6', 'stroke-dasharray': '4 3', class: 'sector-stop', 'data-lap': lap});
      marker.append(svgNode('title', {}, `${lap === restartLap ? 'Restart' : 'Pit'} after lap ${lap}`));
      svg.append(marker, svgNode('text', {x: edge(lap), y: top - 3, 'text-anchor': 'middle', fill: '#e9edf6'}, 'L' + lap));
    });

    const tickStep = Math.max(5, Math.ceil(distance / 6 / 5) * 5);
    const ticks = [1, ...Array.from({length: Math.floor((distance - 3) / tickStep)}, (_, i) => (i + 1) * tickStep), distance];
    for (const lap of new Set(ticks)) {
      svg.append(svgNode('text', {x: x(lap), y: bottom + 16, fill: 'currentColor', 'text-anchor': 'middle'}, lap));
    }
    svg.append(svgNode('text', {x: (left + width - right) / 2, y: height - 8, fill: 'currentColor', 'text-anchor': 'middle'}, 'Race lap'));

    const cursor = svgNode('line', {y1: top, y2: bottom, stroke: '#c8d7f0', opacity: 0.6, class: 'sector-cursor'});
    const dots = colors.map(fill => svgNode('circle', {r: 4, fill, stroke: '#0e1930', 'stroke-width': 1.5}));
    svg.append(cursor, ...dots);
    const hit = svgNode('rect', {x: left, y: top, width: plotWidth, height: bottom - top, fill: 'transparent'});
    function inspectPointer(event) {
      const box = svg.getBoundingClientRect();
      if (box.width) {
        const position = (event.clientX - box.left) * width / box.width;
        onLap(Math.max(1, Math.min(distance, Math.floor((position - left) / step) + 1)));
      }
    }
    hit.addEventListener('pointermove', event => {
      if (event.pointerType === 'mouse') inspectPointer(event);
    });
    hit.addEventListener('click', inspectPointer);
    svg.append(hit);

    const stops = plan.stops.map(lap => `${lap === restartLap ? 'Restart' : 'Pit target'} L${lap}`);
    figure.append(heading, readout, svg, text('figcaption', [...stintNames, ...stops].join(' · '), 'sector-caption'));
    if (points.some(point => point.sector_times_s.some(value => value == null))) {
      figure.append(text('p', 'Gaps indicate unavailable sector estimates.', 'note'));
    }

    function showLap(lap) {
      const point = points[lap - 1];
      const compound = tyres[point.tyre]?.[0] || point.tyre;
      stintReadout.textContent = `Lap ${lap} · ${compound} · Tyre age ${point.age}`;
      cursor.setAttribute('x1', x(lap));
      cursor.setAttribute('x2', x(lap));
      point.sector_times_s.forEach((time, index) => {
        values[index].textContent = time == null ? '—' : time.toFixed(3) + ' s';
        dots[index].setAttribute('visibility', time == null ? 'hidden' : 'visible');
        if (time != null) {
          dots[index].setAttribute('cx', x(lap));
          dots[index].setAttribute('cy', y(time));
        }
      });
    }

    return {figure, showLap};
  }

  function render(container, planner, branch, scenario) {
    const curves = (scenario || branch).absolute_sector_curves;
    const plans = scenario ? scenario.plans : branch.base;
    if (!curves) {
      container.replaceChildren(text('p', 'Sector timing unavailable for this selection.', 'note'));
      return;
    }

    const timings = Object.values(curves).flatMap(points => points.flatMap(point => point.sector_times_s)).filter(Number.isFinite);
    const min = Math.floor(Math.min(...timings) / 5) * 5;
    const max = Math.max(min + 5, Math.ceil(Math.max(...timings) / 5) * 5);

    const distance = curves[planner.drivers[0]].length;
    const lapControl = text('label', '', 'sector-lap-control');
    const input = document.createElement('input');
    input.type = 'range';
    input.min = 1;
    input.max = distance;
    input.setAttribute('aria-label', 'Inspect race lap');
    const lapValue = text('output');
    lapControl.append(text('span', 'Inspect lap', 'label'), input, lapValue);
    const plots = text('div', '', 'sector-plots');
    const charts = planner.drivers.map(code => chart(code, curves[code], plans[code], {min, max}, scenario?.restart_lap, onLap));
    plots.append(...charts.map(item => item.figure));

    function onLap(lap) {
      selectedLap = lap;
      input.value = lap;
      lapValue.textContent = 'L' + lap;
      charts.forEach(item => item.showLap(lap));
    }

    input.addEventListener('input', () => onLap(Number(input.value)));
    onLap(Math.min(distance, selectedLap || plans[planner.drivers[0]].stops[0] || 1));
    const key = text('div', '', 'sector-key');
    for (const [style, label] of [['window', 'Pit window'], ['stop', 'Target stop']]) {
      const item = text('span');
      item.append(text('i', '', style), document.createTextNode(label));
      key.append(item);
    }
    container.replaceChildren(text('p', 'Predicted S1–S3 times for the selected tyre plan. Times reflect tyre age and race progress.'),
      lapControl, key, plots);
  }

  return {render};
})();
