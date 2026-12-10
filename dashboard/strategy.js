const strategyView = (() => {
  const element = id => document.getElementById(`strategy-${id}`);

  function text(tag, value, className) {
    const node = document.createElement(tag);
    node.textContent = value;
    if (className) node.className = className;
    return node;
  }

  const tyre = value => value ? value[0] + value.slice(1).toLowerCase() : '—';
  const seconds = value => value == null ? '—' : `${Number(value).toFixed(2)} s`;
  const stamp = value => `${value.slice(0, 16).replace('T', ' ')} UTC`;

  function ranges(laps) {
    const spans = [];
    for (const lap of laps) {
      const last = spans.at(-1);
      if (last && last[1] + 1 === lap) last[1] = lap;
      else spans.push([lap, lap]);
    }
    return spans.map(([first, last]) => first === last ? String(first) : `${first}–${last}`).join(', ');
  }

  function instructions(plan) {
    return `Start on ${tyre(plan.tyres[0])}. ${plan.stops.map((lap, index) => {
      const fit = tyre(plan.tyres[index + 1]);
      const window = ranges(plan.windows[index]);
      return `Pit during ${window === String(lap) ? 'lap' : 'laps'} ${window || lap} (target L${lap}) for ${fit}${index === plan.stops.length - 1 ? ' and finish on it' : ''}.`;
    }).join(' ')}`;
  }

  function addSource(parent, label, url) {
    if (!url) return;
    const link = text('a', label);
    link.href = url;
    link.target = '_blank';
    link.rel = 'noopener';
    parent.append(link);
  }

  function renderHistory(circuit, history) {
    element('history-card').hidden = !history.length;
    element('history-title').textContent = `${circuit} history`;
    element('history').replaceChildren(...history.map(year => {
      const row = document.createElement('tr');
      row.append(...[
        year.season, year.winner, year.grid ?? '—', year.stints.map(s => tyre(s.tyre)).join(' → ') || '—',
        year.stops.map(stop => `${stop.lap == null ? 'Unknown lap' : `L${stop.lap}`}${stop.flag ? ` (${stop.flag})` : ''}`).join(', ') || '—',
        year.stints.map(s => seconds(s.median_s)).join(' / ') || '—',
        year.wet ? 'Wet running' : year.weather_coverage ? 'Dry' : 'Weather unavailable',
      ].map(value => text('td', value)));
      return row;
    }));
  }

  function selector(label, entries, value, change) {
    const field = text('label', label, 'filter');
    const input = document.createElement('select');
    input.setAttribute('aria-label', label);
    input.replaceChildren(...entries.map(([key, name]) => new Option(name, key)));
    input.value = value;
    input.onchange = () => change(input.value);
    field.append(input);
    return field;
  }

  let edition;
  let openingKey;
  let scenarioKey = 'dry';

  function tyreWindowComparison(plan) {
    const model = plan.windows.map(window => 'laps ' + ranges(window)).join(' / ');
    const published = plan.pirelli_windows?.map(ref => ref.windows.map(window =>
      'laps ' + window.join('–')).join(' / ')).join(' or ');
    return text('p', 'Model window · ' + model + ' | Pirelli reference · ' +
      (published || 'No published window for this sequence.'), 'note strategy-window-comparison');
  }

  function renderPirelli(planner) {
    const panel = element('pirelli');
    const data = planner.pirelli;
    if (!data) {
      panel.replaceChildren(text('p', 'No verified race-day Pirelli data in this release.'));
      return;
    }
    const compounds = Object.keys(data.allocation);
    panel.replaceChildren(text('p', compounds.map(compound => data.allocation[compound] + ' ' + tyre(compound)).join(' · ')));
    addSource(panel, 'Compound nomination', data.allocation_source);
    const table = document.createElement('table');
    const header = document.createElement('thead');
    const body = document.createElement('tbody');
    function row(values, tag) {
      const entry = document.createElement('tr');
      entry.append(...values.map(value => text(tag, value)));
      return entry;
    }
    header.append(row(['Sets after qualifying', ...compounds.map(tyre)], 'th'));
    for (const code of planner.drivers) {
      const sets = data.sets[code] || {};
      body.append(row([code, ...compounds.map(compound =>
        (sets.fresh?.[compound] ?? 'Unknown') + ' fresh / ' + (sets.used?.[compound] ?? 'unknown') + ' used')], 'td'));
    }
    table.append(header, body);
    panel.append(table);
    addSource(panel, 'Published set sheet' + (data.sets_issued_utc ? ' · ' + stamp(data.sets_issued_utc) : ''), data.sets_source);
    panel.append(text('h3', 'Published strategy windows'));
    for (const reference of data.references) {
      const window = reference.windows.map(laps => 'laps ' + laps.join('–')).join(' / ');
      const item = text('p', reference.tyres.map(tyre).join(' → ') + ' · ' + (window || 'Window unavailable') +
        ' · ' + reference.basis + ' · ');
      addSource(item, 'Published ' + stamp(reference.issued_utc), reference.source);
      panel.append(item);
    }
  }

  function renderPlanner(planner, refresh) {
    const branch = planner.branches[openingKey];
    const scenario = branch.scenarios[scenarioKey];
    const opening = openingKey.split('/');
    const conditions = element('conditions');
    const weather = planner.weather;
    conditions.replaceChildren(text('h2', planner.mode), text('p', weather
      ? [weather.surface, weather.rain_percent == null ? '' : weather.rain_percent + '% published chance of rain',
        weather.air_c ? weather.air_c.join('–') + '°C air' : '', weather.track_c == null ? '' : 'near ' + weather.track_c + '°C track'].filter(Boolean).join(' · ')
      : 'No dated pre-race weather forecast available.'));
    if (weather) addSource(conditions, 'Weather issued ' + stamp(weather.issued_utc), weather.source);
    const controls = text('div', '', 'strategy-pickers');
    planner.drivers.forEach((code, index) => {
      const choices = Object.keys(planner.branches).map(key => key.split('/'))
        .filter(pair => pair[1 - index] === opening[1 - index]).map(pair => [pair[index], tyre(pair[index])]);
      controls.append(selector(code + ' opening tyre', choices, opening[index], value => {
        opening[index] = value;
        openingKey = opening.join('/');
        refresh();
      }));
    });
    controls.append(selector('What changes the call?', [['dry', 'Dry base plan'],
      ...Object.entries(branch.scenarios).map(([key, value]) => [key, value.label])], scenarioKey, value => {
      scenarioKey = value;
      refresh();
    }));
    conditions.append(controls);
    if (scenario) conditions.append(text('p', scenario.detail));
    renderPirelli(planner);
    sectorPaceView.render(element('sector'), planner, branch, scenario);
    element('priority').textContent = planner.drivers[0] + ' has first call based on the supplied grid order.';
    element('drivers').replaceChildren(...planner.drivers.map(code => {
      const card = text('article', '', 'card');
      const grid = planner.entries[code].grid;
      card.append(text('h2', code), text('p', 'Starting grid · ' + (typeof grid === 'number' ? 'P' + grid : grid)),
        text('h3', 'Base plan'), text('p', instructions(branch.base[code])));
      if (planner.pirelli) card.append(tyreWindowComparison(branch.base[code]));
      if (scenario) {
        card.append(text('h3', 'Scenario result'));
        const plan = scenario.plans?.[code];
        if (plan && scenario.restart_lap) {
          card.append(text('p', 'Restart after lap ' + scenario.restart_lap + ' on ' + tyre(plan.tyres[1]) + '.'));
          for (let index = 1; index < plan.stops.length; index++) {
            card.append(text('p', 'Pit for ' + tyre(plan.tyres[index + 1]) + ' during laps '
              + ranges(plan.windows[index]) + ' (target L' + plan.stops[index] + ').'));
          }
        } else {
          card.append(text('p', plan ? instructions(plan) : 'No timed result for this scenario.'));
          if (plan && planner.pirelli) card.append(tyreWindowComparison(plan));
        }
        if (scenario.explanations?.[code]) card.append(text('p', scenario.explanations[code]));
        const comparison = scenario.comparisons?.[code];
        if (comparison) card.append(text('p', 'Extending faster in ' + comparison.extend_faster_percent + '% of modeled draws · '
          + comparison.observations + ' historical observations at the target lap.'));
      }
      return card;
    }));
  }

  function renderObserved(data) {
    element('conditions').replaceChildren(...(data ? [text('h2', 'Observed race strategy')] : []));
    element('priority').textContent = '';
    element('history-card').hidden = true;
    element('pirelli-card').hidden = true;
    element('sector-card').hidden = true;
    element('drivers').replaceChildren(...(data?.observed_drivers || []).map(driver => {
      const card = text('article', '', 'card');
      card.append(text('h2', driver.code), text('p', 'Grid ' + (driver.grid ?? '—') + ' · Finish ' + (driver.finish ?? '—')),
        text('p', driver.stints.map(s => tyre(s.tyre) + ' · L' + s.start + '–L' + s.end + ' · ' + seconds(s.median_s))
          .join(' / ') || 'No stints recorded.'),
        text('p', 'Recorded stops · ' + (driver.stops.map(stop => 'L' + stop).join(', ') || '—')));
      return card;
    }));
  }

  function show(data) {
    const forecast = data?.strategy;
    if (!forecast) {
      renderObserved(data);
      return;
    }
    const planner = forecast.planner;
    if (!planner) {
      renderObserved(null);
      element('conditions').append(text('p', forecast.planner_unavailable
        || 'The Experimental planner is unavailable for this edition.'));
      return;
    }
    if (edition !== data.session.session_id) {
      edition = data.session.session_id;
      openingKey = planner.default;
      scenarioKey = 'dry';
    }
    renderHistory(data.session.circuit_name, planner.historical_weather || []);
    element('pirelli-card').hidden = false;
    element('sector-card').hidden = false;
    renderPlanner(planner, () => show(data));
  }
  return {show};
})();
