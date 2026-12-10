"""Score planned dry laps with a frozen circuit-specific absolute sector fit."""

from datetime import datetime
from hashlib import sha256
import json
from math import isfinite

from compound_wear import CODES
from forecast_plans import plan_laps

SECTORS = ("S1", "S2", "S3")
FEATURE_ORDER = ("intercept", "centered_race_progress", "centered_race_progress_squared", *CODES, "red_bull")


def predict(coefficients, slopes, compound, age, lap, distance, team):
    """Apply the experiment's model_core.predict design to a single planned lap."""
    phase = lap / distance - 0.5
    design = (1.0, phase, phase * phase, *(float(compound == code) for code in CODES), float(team == "red_bull"))
    return [sum(value * weight for value, weight in zip(design, coefficients[sector], strict=True))
            + slopes[sector][compound] * (age - 8) for sector in SECTORS]


def attach_absolute_curves(planner, event, sessions, path, name, source_path):
    contents = path.read_bytes()
    frozen = json.loads(contents)
    cutoff = datetime.fromisoformat(event["training_cutoff_utc"])
    evidence_cutoff = datetime.fromisoformat(event["cutoff_utc"])
    if (frozen["target"] != event["session_id"]
            or datetime.fromisoformat(frozen["race_training_cutoff_utc"]) != cutoff
            or datetime.fromisoformat(frozen["race_day_cutoff_utc"]) != evidence_cutoff):
        raise ValueError(f"Frozen sector fit {path.name} does not match the forecast target and cutoffs")
    training = set(frozen["historical_races"]) | set(frozen["season_training_races"]) | set(frozen["development_races"])
    earlier = {row["session_id"] for row in sessions if row["session_type"] == "Race"
               and datetime.fromisoformat(row["scheduled_start_utc"]) < cutoff}
    if event["session_id"] in training or not training <= earlier:
        raise ValueError(f"Frozen sector fit {path.name} includes unverified races or races after the training cutoff")
    fit = frozen["models"][name]
    coefficients, slopes = fit["coefficients"], fit["wear_s_per_age_lap"]
    allocation, distance = event["allocation"], event["race_laps"]
    for sector in SECTORS:
        if len(coefficients[sector]) != len(FEATURE_ORDER) or not all(map(isfinite, coefficients[sector])):
            raise ValueError(f"Invalid {sector} coefficients in {path.name}")
        if any(not isfinite(slopes[sector].get(code, float("nan"))) for code in allocation.values()):
            raise ValueError(f"Missing {sector} wear for a nominated compound in {path.name}")

    def curve(plan):
        points = []
        for lap, tyre, age in plan_laps(plan, distance):
            code = allocation[tyre]
            times = predict(coefficients, slopes, code, age, lap, distance, "red_bull")
            if not all(isfinite(value) and value > 0 for value in times):
                raise ValueError(f"Invalid absolute sector prediction on lap {lap} ({code})")
            points.append({"lap": lap, "tyre": tyre, "physical_compound": code, "age": age,
                           "sector_times_s": [round(value, 4) for value in times]})
        return points

    for branch in planner["branches"].values():
        branch["absolute_sector_curves"] = {driver: curve(plan) for driver, plan in branch["base"].items()}
        for scenario in branch["scenarios"].values():
            if scenario["plans"]:
                scenario["absolute_sector_curves"] = {driver: curve(plan) for driver, plan in scenario["plans"].items()}

    planner["absolute_sector_pace"] = {
        "model": name, "source": source_path, "sha256": sha256(contents).hexdigest(),
        "target": frozen["target"], "training_cutoff_utc": cutoff.isoformat(), "race_day_cutoff_utc": evidence_cutoff.isoformat(),
        "historical_races": frozen["historical_races"], "season_training_races": frozen["season_training_races"],
        "fitted_briefing_sha256": frozen["briefing_sha256"], "practice_level_weight": frozen["practice_level_weight"],
        "practice_wear_weight": frozen["practice_wear_weight"], "sector_order": SECTORS, "units": "seconds",
        "scope": "Dry, clean race pace for planned fresh-set stints. Sector times exclude pit, flag and traffic penalties.",
    }
