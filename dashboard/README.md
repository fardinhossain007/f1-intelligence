# F1 Intelligence dashboard

The dashboard reads one HDFS release containing observed race data, Weekend Briefing, Strategy and Telemetry. The publication job reads the race archive, reducer outputs, and dated target metadata from HDFS. Python joins the tables, builds the forecast, and resamples telemetry before publishing the browser files back to HDFS. The release manifest records the input paths and a checksum for each browser file.

## Open the dashboard

Open [preview.html](preview.html) in Chrome from a downloaded or cloned copy of the repository. The data under `data/published/` is already prepared, including lap telemetry. Select **Strategy → Austin → 2026 forecast** to see the Red Bull strategy. The dashboard also works offline.

## Refresh the data from HDFS

The [Strategy guide](STRATEGY.md) records the commands, VM environment and HDFS paths used to build the bundled release. To update the local dashboard from an already published release, run this from the repository root. Set `F1_HADOOP_SSH_PORT` and `F1_HADOOP_SSH_IDENTITY` if your VM uses a forwarded port or a specific key.

```sh
bash scripts/refresh_archive_dashboard.sh pull /f1/dashboard/releases/planner-absolute-20261210 YOUR_VM_SSH_HOST
```

The command verifies the release manifest and replaces the local `data/published/` directory. Use a new HDFS release path for each new publication.

## Telemetry

In **Telemetry**, use the shared circuit, race edition, and team filters, then select a driver and lap for each side. The distance slider moves the cursor on all four charts and the position markers on the circuit trace. A brake value of 1 means the brake was applied.

Each telemetry bundle is built from the Parquet telemetry and lap records in the HDFS archive. The page loads one race bundle at a time. The exporter estimates lap distance by integrating recorded speed, then samples every 20 meters. Overlays use the distance shared by both laps. Laps with incomplete speed coverage are skipped. Position gaps are visible on the map.

## Filters and states

The circuit selector is shared. Observed race views remember their race edition separately from the Strategy Replay target, so opening a replay preserves the historical briefing. When switching circuits, restore the last selection for that circuit and view type. Otherwise preserve the selected observed year if there is an edition in that year. When it does not, select the latest usable edition and show the selected year explicitly. If a venue hosts multiple events in one year, show the Grand Prix name next to the year, as with Austria and Styria at Spielberg in 2021. The catalog should cover every circuit and edition in the chosen seasons and record which feeds are available for each. Compare the calendar with the cache inventory so missing editions and incomplete feeds can be surfaced. Session defaults to Race and becomes selectable as coverage expands. Choose two teams independently, then optionally narrow either team to a driver. Apply compound filters only where tire data matters. Strategy uses a target race and cutoff. Telemetry uses a specific driver and lap on each side. Scope changes should reset incompatible selections, and missing options should show why they are unavailable.

Show distinct states for an empty selection, an unavailable source field, and too few comparable laps. Each pace chart should state eligibility rules and show baseline and rival lap counts. In the MVP, a clean race lap has valid timing, is accurate and has no deletion flag, excludes lap one and pit-in/out laps, and has green track status throughout. Keep the source flags and exclusion reasons so the user can inspect the decision. For tire-age charts, additionally require known compound and tire age. Keep poor or missing coverage visible.

## Metric and presentation decisions

- Calculate pace as median eligible lap duration. Use a shared eligible race-lap range when comparing rivals and show each side’s counts. Give the gap as rival minus baseline in seconds per lap so positive means the rival was slower. When comparing teams, compute each team’s median pace for each shared race lap, then take the median across those laps. Use lap-time interquartile range for consistency and label the statistic.
- Show sector splits from comparable laps, with missing sectors omitted from that sector's denominator. Plot pace by tire age within compound, with sample count and a warning where age coverage is sparse. Treat apparent degradation as a pace pattern that can reflect fuel, traffic, or conditions.
- Show pit entry laps and observed pit-lane elapsed time when entry and exit can be paired. Strategy uses a separate estimated race-time loss from pitting. Keep unknown compounds, visits, and gaps visible.
- Each strategy card should explain its rank, pit window, and the input most likely to change the choice. Only calculate windows inside supported tire-age ranges and show closely ranked options. Compare with actual pit laps and modeled error on the observed plan in the replay review.
- Publish compact lap, stint, stop, and conditions tables first. Export selected-lap telemetry separately and keep its chart and circuit view tied to the identical lap selections.

## Class demo

Open the Austin 2026 forecast and compare the two Red Bull drivers’ pit windows. In Weekend Briefing, switch between available practice and qualifying sessions. With the full archive bundle loaded, select Singapore 2026 to demonstrate observed stints and race pace.

## Visual references

The preview uses a navy, red, and yellow palette inspired by Oracle Red Bull Racing. The logos link to their respective organizations. This is an independent coursework project.

[Oracle Red Bull Racing logo](https://www.redbullracing.com/_next/static/media/ORBR_logo_2026.4059dac5.svg) · [Formula 1 logo](https://media.formula1.com/image/upload/v1677237319/etc/designs/fom-website/images/f1_logo.svg) · [FIA logo](https://www.fia.com/sites/all/themes/penceo_theme/images/fia-footer-logo.png)
