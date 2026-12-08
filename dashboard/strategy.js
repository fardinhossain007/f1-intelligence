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

  function driverCard(code, data, grid) {
    const card = document.createElement('article');
    card.className = 'card';
    card.append(text('h2', code));
    if (grid) card.append(text('p', `Starting grid · P${grid}`));
    const main = text('div', '', 'strategy-plan');
    main.append(text('h3', 'Dry plan'), text('p', instructions(data.primary)));
    card.append(main);
    if (data.alternative) {
      const alternative = text('div', '', 'strategy-plan');
      const gap = data.gap_s;
      const delta = gap === 0 ? 'Same modeled race time.' : `${seconds(Math.abs(gap))} ${gap > 0 ? 'slower' : 'quicker'} over the race, with the teammate’s plan held fixed.`;
      alternative.append(text('h3', 'Alternative'), text('p', instructions(data.alternative)), text('p', delta));
      if (data.competitive) alternative.append(text('strong', 'Both plans competitive'));
      card.append(alternative);
    }
    const trigger = text('div', '', 'strategy-plan');
    trigger.append(text('h3', 'What would change the call?'), text('p', data.decision));
    card.append(trigger);
    return card;
  }

  function addSource(parent, label, url) {
    if (!url) return;
    const link = text('a', label);
    link.href = url;
    link.target = '_blank';
    link.rel = 'noopener';
    parent.append(link);
  }

  function renderForecast(data) {
    const forecast = data.strategy;
    const driverTeam = forecast.team;
    const first = driverTeam.priority;
    element('priority').textContent = first
      ? `${first} gets first call if windows overlap · ${driverTeam.priority_reason}`
      : 'First call is unconfirmed.';
    element('drivers').replaceChildren(...driverTeam.drivers.map(code =>
      driverCard(code, driverTeam.plans[code], driverTeam.grid_positions[code])));
    const weather = forecast.weather;
    const conditions = element('conditions');
    if (weather) {
      const details = [weather.rain_percent != null ? `${weather.rain_percent}% chance of rain` : null,
        weather.air_c ? `${weather.air_c.join('–')}°C air` : null,
        weather.track_c != null ? `near ${weather.track_c}°C track` : null].filter(Boolean);
      conditions.replaceChildren(text('h2', weather.surface), text('p', details.join(' · ')));
      addSource(conditions, `Forecast issued ${stamp(weather.issued_utc)}`, weather.source);
    } else {
      conditions.replaceChildren(text('h2', 'Historical weather context'), text('p',
        forecast.historical_track_c == null ? 'No pre-cutoff weather forecast or local track temperature available.'
          : `Median historical race track temperature ${forecast.historical_track_c}°C. Dry plan applies if the track is dry.`));
    }
    const fallbacks = document.createElement('details');
    fallbacks.append(text('summary', 'Mixed and wet conditions'),
      text('p', 'Mixed · Use intermediates if the track is damp. Switch to slicks when their sector times are consistently faster.'),
      text('p', 'Wet · Use full wets for standing water when race control allows running. Reassess for intermediates as the track drains.'),
      text('p', `${forecast.wet_laps} eligible wet or intermediate laps at this circuit. Crossover laps and wet race times are unscored.`));
    conditions.append(fallbacks);

    element('history-card').hidden = false;
    element('history-title').textContent = `${data.session.circuit_name} history`;
    element('history').replaceChildren(...forecast.history.map(year => {
      const row = document.createElement('tr');
      row.append(...[
        year.season, year.winner, year.grid ?? '—', year.stints.map(s => tyre(s.tyre)).join(' → ') || '—',
        year.stops.map(stop => `${stop.lap == null ? 'Unknown lap' : `L${stop.lap}`}${stop.flag ? ` (${stop.flag})` : ''}`).join(', ') || '—',
        year.stints.map(s => seconds(s.median_s)).join(' / ') || '—',
        year.wet ? 'Wet running' : year.weather_coverage ? 'Dry' : 'Weather unavailable',
      ].map(value => text('td', value)));
      return row;
    }));
    const evidence = element('evidence-content');
    const {validation} = forecast;
    evidence.replaceChildren(
      text('p', `Race training cutoff ${stamp(forecast.cutoff_utc)} · ${data.session.race_laps} laps · ${seconds(forecast.pit_loss.seconds)} green-flag loss per stop.`),
      text('p', `One fresh usable set per compound assumed. ${forecast.tyres ? Object.entries(forecast.tyres.allocation).map(([c, code]) => `${tyre(c)} ${code}`).join(' · ') + '. ' : ''}Supported maximum stint lengths ${Object.entries(forecast.stint_caps).map(([c, cap]) => `${tyre(c)} ${cap}`).join(' · ')} laps.`),
      text('p', `Pit windows are within ${forecast.window_s} modeled second of the displayed strategy, with the teammate’s target stops held fixed. Two-stop windows must be read as a pair.`),
      text('p', 'Sensitivity varies pit loss by ±3 seconds or one compound’s degradation by ±0.02 seconds per lap of tyre age.'),
      text('p', forecast.traffic_supported ? 'Rejoin cost uses historical same-lap spacing. Live traffic and starting positions are unknown.' : 'Historical timing is insufficient for a rejoin estimate. No traffic adjustment is applied.'),
      text('p', `${validation.selected_method === 'ridge' ? 'Ridge' : 'Median pace'} · ${validation.selected_weight}× weight on ${data.session.season} laps · ${forecast.training_laps.toLocaleString()} eligible race laps.`),
      text('p', 'Close rankings and exact pit windows are sensitive to tyre wear and pit loss. Pace validation measures lap-time error, while untried plans have no observed finish time.')
    );
    if (forecast.race_day_cutoff_utc) {
      evidence.append(text('p', `Weekend evidence cutoff ${stamp(forecast.race_day_cutoff_utc)}.`));
      for (const code of driverTeam.drivers) {
        const practice = driverTeam.practice[code];
        const changes = Object.entries(practice.adjustments_s_per_lap);
        evidence.append(text('p', changes.length
          ? `${code} · ${changes.map(([compound, delta]) => `${tyre(compound)} ${delta >= 0 ? '+' : '−'}${seconds(Math.abs(delta))}/lap vs Medium (${practice.matched_laps[compound]} matched laps)`).join(' · ')}`
          : `${code} · ${practice.sessions.length ? 'Practice checked. No sufficiently matched tyre runs to adjust pace.' : 'No eligible practice data available.'}`));
      }
    }
    const sources = document.createElement('div');
    sources.className = 'strategy-pickers';
    addSource(sources, 'Pit-loss estimate', forecast.pit_loss.source);
    addSource(sources, 'Championship standings', forecast.standings?.source);
    addSource(sources, 'Official starting grid', forecast.grid?.source);
    addSource(sources, 'Tyre allocation', forecast.tyres?.source);
    evidence.append(sources);
    element('evidence').hidden = false;
  }

  function renderObserved(data) {
    element('conditions').replaceChildren();
    element('priority').textContent = '';
    element('history-card').hidden = true;
    element('evidence').hidden = true;
    const drivers = data?.entrants?.filter(driver => driver.team_id === 'red_bull') || [];
    element('drivers').replaceChildren(...drivers.map(driver => {
      const card = text('article', '', 'card');
      const stops = data.pit_visits.filter(row => row.entrant_id === driver.entrant_id && row.entry_lap != null)
        .sort((a, b) => a.entry_lap - b.entry_lap);
      const stints = data.stints.filter(row => row.entrant_id === driver.entrant_id).sort((a, b) => a.stint - b.stint);
      card.append(text('h2', driver.driver_code), text('p', `Grid ${driver.grid_position ?? '—'} · Finish ${driver.finish_position ?? '—'}`),
        text('p', stints.map(s => `${tyre(s.compound)} · L${s.start_lap}–${s.end_lap} · ${seconds(s.median_lap_time_s)}`).join(' / ') || 'No stints recorded.'),
        text('p', `Recorded stops · ${stops.map(stop => `L${stop.entry_lap}`).join(', ') || '—'}`));
      return card;
    }));
  }

  function show(data) {
    if (data?.strategy?.team) renderForecast(data);
    else renderObserved(data);
  }
  return {show};
})();
