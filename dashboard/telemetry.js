const telemetryView = (() => {
  const byId = suffix => document.getElementById(`telemetry-${suffix}`);
  const sides = [
    {driver: byId('base-driver'), lap: byId('base-lap'), color: '#ffd64b'},
    {driver: byId('rival-driver'), lap: byId('rival-lap'), color: '#ff8c95'}
  ];
  const distance = byId('distance');
  const message = byId('message');
  const channels = [
    {key: 'speed', max: 400, step: false},
    {key: 'throttle', max: 100, step: false},
    {key: 'brake', max: 1, step: true},
    {key: 'gear', max: 8, step: true}
  ];
  const bundles = window.F1_TELEMETRY_BUNDLES = {};
  let currentRace = null;
  let loaded = null;
  let entry = null;
  let traces = [];
  let limit = 0;

  function loadRace(id) {
    return new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = `data/published/telemetry/${id}.js`;
      script.onload = async () => {
        try {
          const encoded = bundles[id];
          delete bundles[id];
          const bytes = Uint8Array.from(atob(encoded), char => char.charCodeAt(0));
          const data = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
          resolve(await new Response(data).json());
        } catch (error) {
          reject(error);
        } finally {
          script.remove();
        }
      };
      script.onerror = () => {
        script.remove();
        reject(new Error('Race telemetry export is unavailable'));
      };
      document.head.append(script);
    });
  }

  function setMessage(text) {
    message.textContent = text;
    message.hidden = !text;
  }

  function setOptions(select, options, preferred) {
    select.replaceChildren(...options);
    if (options.some(option => option.value === preferred)) select.value = preferred;
    select.disabled = options.length === 0;
  }

  function selectLaps(side, preserve = true) {
    const driver = side.driver.value;
    const laps = entry.laps.filter(lap => lap.entrant_id === side.entrants.get(driver)?.entrant_id
      && Object.hasOwn(loaded[driver] || {}, lap.lap));
    const fastest = laps.reduce((best, lap) => {
      if (!best || (lap.clean && !best.clean) || (lap.clean === best.clean && lap.lap_time_s < best.lap_time_s)) return lap;
      return best;
    }, null);
    const preferred = preserve && side.lap.value ? side.lap.value : String(fastest?.lap);
    setOptions(side.lap, laps.map(lap => new Option(
      `Lap ${lap.lap} · ${lap.lap_time_s.toFixed(3)} s`, String(lap.lap)
    )), preferred);
  }

  function resetPlots() {
    traces = [];
    limit = 0;
    distance.value = '0';
    draw();
  }

  function clearControls() {
    for (const side of sides) {
      setOptions(side.driver, []);
      setOptions(side.lap, []);
    }
    resetPlots();
  }

  async function show(data, baseTeam, rivalTeam) {
    entry = data;
    const id = data?.session?.session_id;
    if (!/^\d{4}-r\d{2}-race$/.test(id || '') || data.telemetry_available === false) {
      currentRace = null;
      clearControls();
      setMessage('Telemetry is unavailable for this race.');
      return;
    }
    if (id !== currentRace?.id) {
      currentRace = {id, promise: loadRace(id)};
      loaded = null;
      clearControls();
      setMessage('Loading telemetry…');
    }
    const request = currentRace;
    request.teams = [baseTeam, rivalTeam];
    try {
      const result = await request.promise;
      if (request !== currentRace) return;
      loaded = result;
      sides.forEach((side, index) => {
        const prior = side.driver.value;
        const entrants = entry.entrants.filter(driver =>
          driver.team_id === request.teams[index] && Object.hasOwn(loaded, driver.driver_number)
        );
        side.entrants = new Map(entrants.map(driver => [driver.driver_number, driver]));
        setOptions(side.driver, entrants.map(driver =>
          new Option(driver.driver_code || driver.driver_number, driver.driver_number)
        ), prior);
        selectLaps(side, side.driver.value === prior);
      });
      selectTraces();
    } catch (error) {
      if (request !== currentRace) return;
      currentRace = null;
      clearControls();
      setMessage('Telemetry files could not be loaded for this race.');
    }
  }

  function selectTraces() {
    traces = sides.flatMap(side => {
      const trace = loaded?.[side.driver.value]?.[side.lap.value];
      return trace ? [{trace, color: side.color}] : [];
    });
    limit = traces.length ? Math.floor(Math.min(...traces.map(({trace}) => trace.distance.at(-1)))) : 0;
    distance.max = String(limit);
    if (Number(distance.value) > limit) distance.value = String(limit);
    draw();
    setMessage(traces.length === 2 ? '' : 'No complete timed telemetry for one or both selected teams.');
  }

  function path(xs, ys, sx, sy, step = false) {
    let previous = null;
    return ys.map((y, i) => {
      if (y == null || xs[i] == null) { previous = null; return ''; }
      const x = sx(xs[i]).toFixed(1);
      const current = sy(y).toFixed(1);
      const command = previous === null ? `M${x} ${current}`
        : step ? `H${x}V${current}` : `L${x} ${current}`;
      previous = current;
      return command;
    }).join(' ');
  }

  function drawChannel(channel, cursor) {
    const plot = byId(channel.key);
    if (!limit || !traces.some(({trace}) => trace[channel.key].some(Number.isFinite))) {
      plot.innerHTML = '<span class="empty">Channel unavailable</span>';
      return;
    }
    const plotId = `telemetry-clip-${channel.key}`;
    const x = value => 34 + value / limit * 510;
    const y = value => 142 - value / channel.max * 128;
    const ticks = channel.key === 'brake' ? [0, 1] : [0, channel.max / 2, channel.max];
    plot.innerHTML = `<svg viewBox="0 0 560 160" preserveAspectRatio="none" role="img" aria-label="${channel.key} by lap distance">
      <defs><clipPath id="${plotId}"><rect x="34" y="12" width="510" height="132"/></clipPath></defs>
      ${ticks.map(value => `<text x="28" y="${y(value) + 3}" text-anchor="end" fill="#aab8d3" font-size="10">${value}</text>`).join('')}
      ${[0, 0.5, 1].map((fraction, i) => `<text x="${x(limit * fraction)}" y="157" text-anchor="${['start','middle','end'][i]}" fill="#aab8d3" font-size="10">${Math.round(limit * fraction)}</text>`).join('')}
      <g clip-path="url(#${plotId})">${traces.map(({trace, color}) =>
        `<path d="${path(trace.distance, trace[channel.key], x, y, channel.step)}" stroke="${color}" fill="none" stroke-width="1.7"/>`
      ).join('')}<line x1="${x(cursor)}" x2="${x(cursor)}" y1="12" y2="144" stroke="#e1e8f7" opacity=".7"/></g>
      </svg>`;
  }

  function interpolate(trace, key, cursor) {
    const right = trace.distance.findIndex(value => value >= cursor);
    if (right < 0 || trace[key][right] == null) return null;
    if (right === 0 || trace.distance[right] === cursor) return trace[key][right];
    const left = right - 1;
    if (trace[key][left] == null) return null;
    const fraction = (cursor - trace.distance[left]) / (trace.distance[right] - trace.distance[left]);
    return trace[key][left] + fraction * (trace[key][right] - trace[key][left]);
  }

  function drawMap(cursor) {
    const plot = byId('map');
    const points = traces.flatMap(({trace}) => trace.x.flatMap((x, i) =>
      x == null || trace.y[i] == null ? [] : [[x, trace.y[i]]]
    ));
    if (!points.length) {
      plot.innerHTML = '<span class="empty">Position unavailable</span>';
      return;
    }
    const xs = points.map(point => point[0]), ys = points.map(point => point[1]);
    const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
    const scale = Math.min(328 / (maxX - minX || 1), 192 / (maxY - minY || 1));
    const x = value => 180 + (value - (minX + maxX) / 2) * scale;
    const y = value => 110 - (value - (minY + maxY) / 2) * scale;
    plot.innerHTML = `<svg viewBox="0 0 360 220" role="img" aria-label="Selected laps on the circuit">
      ${traces.map(({trace, color}) => {
        const cx = interpolate(trace, 'x', cursor), cy = interpolate(trace, 'y', cursor);
        const dot = cx == null || cy == null ? '' : `<circle cx="${x(cx)}" cy="${y(cy)}" r="5" fill="${color}" stroke="#0a1124"/>`;
        return `<path d="${path(trace.x, trace.y, x, y)}" stroke="${color}" stroke-width="1.7" fill="none" opacity=".65"/>${dot}`;
      }).join('')}</svg>`;
  }

  function draw() {
    const cursor = Number(distance.value);
    distance.disabled = !limit;
    byId('distance-label').textContent = `${cursor} m`;
    channels.forEach(channel => drawChannel(channel, cursor));
    drawMap(cursor);
  }

  for (const side of sides) {
    side.driver.addEventListener('change', () => {
      selectLaps(side, false);
      selectTraces();
    });
    side.lap.addEventListener('change', selectTraces);
  }
  distance.addEventListener('input', draw);
  return {show};
})();
