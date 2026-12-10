"""Simulate dry tyre plans and coordinate the two cars on one pit box."""

from collections import Counter, defaultdict
from itertools import combinations, permutations, product


MIN_STINT = 8
WINDOW_S = 1.0
PAIR_TOLERANCE_S = 0.5
PIT_SWING_S = 3.0
DEG_SWING = 0.02
TRAFFIC_COST_S = 2.0


def traffic_profile(metrics, race_ids, pit_loss, grid=None, band=None):
    samples, blocked = defaultdict(int), defaultdict(int)
    for row in metrics:
        if row["metric_type"] != "strategy_rejoin" or row["session_id"] not in race_ids:
            continue
        lap = row["lap"]
        arrivals = row["arrivals"]
        if len(arrivals) < 8:
            continue
        for driver, end, clean in arrivals:
            if clean and (band is None or grid.get((row["session_id"], driver)) in band):
                samples[lap] += 1
                blocked[lap] += any(other != driver and 0 < end + pit_loss - clock <= 2
                                   for other, clock, _ in arrivals)
    profile = {}
    for lap in samples:
        neighborhood = range(lap - 3, lap + 4)
        count = sum(samples.get(n, 0) for n in neighborhood)
        if count >= 12:
            profile[lap] = sum(blocked.get(n, 0) for n in neighborhood) / count
    return profile


def candidates(predict, reference, team, circuit, distance, caps, pit_loss, traffic, adjustments=None,
               *, inventory=None, mandatory=(), opening=None):
    keys = [(compound, lap, age) for compound, limit in sorted(caps.items())
            for lap in range(1, distance + 1) for age in range(1, min(lap, limit) + 1)]
    predictions = predict([{"compound": compound, "age": age, "progress": lap / distance,
                            "team_id": team, "circuit": circuit} for compound, lap, age in keys])
    sums = {}
    for (compound, lap, age), value in zip(keys, predictions):
        amounts = sums.setdefault((compound, lap - age), [0.0])
        amounts.append(amounts[-1] + reference + float(value) + (adjustments or {}).get(compound, 0.0))
    result = []
    for stops in (1, 2):
        if inventory is None:
            orders = tuple(permutations(caps, stops + 1))
        else:
            orders = tuple(
                order for order in product(caps, repeat=stops + 1)
                if len(set(order)) >= 2 and set(order).intersection(mandatory)
                and (opening is None or order[0] == opening)
                and all(count <= inventory.get(tyre, 0) for tyre, count in Counter(order).items())
            )
        for splits in combinations(range(MIN_STINT, distance - MIN_STINT + 1), stops):
            edges = (0, *splits, distance)
            lengths = [end - start for start, end in zip(edges, edges[1:])]
            if min(lengths) < MIN_STINT:
                continue
            for tyres in orders:
                if any(length > caps[tyre] for tyre, length in zip(tyres, lengths)):
                    continue
                running = sum(sums[tyre, start][length] for tyre, start, length in zip(tyres, edges, lengths))
                penalty = TRAFFIC_COST_S * sum(traffic.get(lap, 0.0) for lap in splits)
                result.append({
                    "tyres": tyres, "stops": splits, "seconds": running + pit_loss * stops + penalty,
                    "degradation": {
                        tyre: sum(length * (length - 1) / 2 for compound, length in zip(tyres, lengths)
                                  if compound == tyre) for tyre in set(tyres)
                    },
                })
    return sorted(result, key=lambda plan: (plan["seconds"], plan["stops"], plan["tyres"]))


def unstacked(plan, other, shared_lap=None):
    return not (set(plan["stops"]).intersection(other["stops"]) - {shared_lap})


def allocate(plans, teammate_plans=None, *, shared_lap=None):
    """Give the first-call driver the best slot within the team's time tolerance."""
    teammate_plans = plans if teammate_plans is None else teammate_plans
    if not plans or not teammate_plans:
        return None
    best_pair, best_total = None, float("inf")
    legal = []
    for first in plans:
        if first["seconds"] + teammate_plans[0]["seconds"] > best_total + PAIR_TOLERANCE_S:
            break
        second = next((plan for plan in teammate_plans if unstacked(first, plan, shared_lap)), None)
        if second is None:
            continue
        total = first["seconds"] + second["seconds"]
        best_total = min(best_total, total)
        legal.append((first, second, total))
    for first, second, total in legal:
        if total <= best_total + PAIR_TOLERANCE_S:
            best_pair = first, second
            break
    return best_pair


def plan_laps(plan, distance):
    """Yield the compound and its age for each lap, changing tyres after a stop."""
    start = 0
    for tyre, end in zip(plan["tyres"], [*plan["stops"], distance], strict=True):
        for lap in range(start + 1, end + 1):
            yield lap, tyre, lap - start
        start = end


def summarize(plan, available, other, *, shared_lap=None):
    near = [p for p in available if p["tyres"] == plan["tyres"] and p["seconds"] <= plan["seconds"] + WINDOW_S
            and unstacked(p, other, shared_lap)]
    return {"tyres": plan["tyres"], "stops": plan["stops"],
            "windows": [sorted({row["stops"][index] for row in near}) for index in range(len(plan["stops"]))],
            "seconds": round(plan["seconds"], 3)}


def sensitivity(preferred, alternate, available):
    def minima(pit_delta, compound, slope_delta):
        return [min(p["seconds"] + len(p["stops"]) * pit_delta + p["degradation"].get(compound, 0) * slope_delta
                    for p in available if p["tyres"] == reference["tyres"])
                for reference in (preferred, alternate)]
    for field, changes in (
        ("pit loss", [(delta, "", 0) for delta in (-PIT_SWING_S, PIT_SWING_S)]),
        ("tyre degradation", [(0, compound, delta) for compound in set(preferred["tyres"] + alternate["tyres"])
                              for delta in (-DEG_SWING, DEG_SWING)]),
    ):
        if any((pair := minima(*change))[1] < pair[0] for change in changes):
            return field
    return None


def driver_plan(plan, other, plans, traffic, first_call):
    available = [p for p in plans if unstacked(p, other)]
    alternative = next((p for p in available if p["tyres"] != plan["tyres"]), None)
    reversal = sensitivity(plan, alternative, available) if alternative else None
    traffic_at_stop = [traffic[lap] for lap in plan["stops"] if lap in traffic]
    if plan["stops"] != plans[0]["stops"] and not first_call:
        explanation = "The teammate’s stop takes the preferred slot. If they stay out, recheck your earlier or later window."
    elif traffic_at_stop and max(traffic_at_stop) >= 0.25:
        explanation = "This stop has historical traffic risk. Extend a lap if the projected pit exit puts you close behind another car."
    elif reversal:
        explanation = f"A small change in {reversal} reverses this tyre order. Recheck it as the stint develops."
    else:
        explanation = "A Safety Car near the window can make an earlier stop worthwhile if the next stint still fits."
    return {
        "primary": summarize(plan, available, other),
        "alternative": summarize(alternative, available, other) if alternative else None,
        "gap_s": round(alternative["seconds"] - plan["seconds"], 3) if alternative else None,
        "competitive": bool(reversal or (alternative and abs(alternative["seconds"] - plan["seconds"]) <= WINDOW_S)),
        "ranking_reversal": reversal,
        "decision": explanation,
    }
