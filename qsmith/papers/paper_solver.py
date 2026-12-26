"""Offline combinatorial paper solver: blueprint slots x compact candidates.

Works with zero API key. Input candidates are plain dicts (compact-card shaped):

    {"id", "question_type", "tier" (1..4 or None), "roles" (iterable of names),
     "topic_ids", "point_codes", "association_group_id", "content_key",
     "usage_count"}

Hard constraints: question type, no repeated question / identical stem / same
association group, slot ``required_roles``. Soft objectives: tier distance to
the slot target, role minimums, topic and knowledge-point spread, low usage.

Algorithm: MRV greedy (fill the slot with the fewest eligible candidates first)
followed by bounded swap improvement, then up to two swap-safe alternatives per
slot. Deterministic for the same input. No database access, no model calls.
"""

from __future__ import annotations

from collections import Counter

from qsmith.papers.paper_blueprint import blueprint_slots


UNKNOWN_TIER_PENALTY = 2.0
TIER_WEIGHT = 3.0
ROLE_BONUS = 4.0
TOPIC_OVERLAP_PENALTY = 2.5
POINT_OVERLAP_PENALTY = 1.0
USAGE_WEIGHT = 0.1
MAX_IMPROVE_ROUNDS = 3
SLOT_POOL_SIZE = 40
SLOT_ROLE_EXTRA = 20


def _normalize(candidate: dict) -> dict:
    tier = candidate.get("tier")
    return {
        **candidate,
        "id": int(candidate["id"]),
        "tier": int(tier) if tier in (1, 2, 3, 4) else None,
        "roles": frozenset(candidate.get("roles") or ()),
        "topic_ids": frozenset(candidate.get("topic_ids") or ()),
        "point_codes": frozenset(candidate.get("point_codes") or ()),
        "association_group_id": str(candidate.get("association_group_id") or "").strip(),
        "content_key": str(candidate.get("content_key") or f"id:{candidate['id']}"),
        "usage_count": int(candidate.get("usage_count") or 0),
    }


def _eligible(slot, candidate):
    if candidate["question_type"] != slot["question_type"]:
        return False
    return all(role in candidate["roles"] for role in slot["required_roles"])


def _conflicts(candidate, chosen):
    for other in chosen:
        if other["id"] == candidate["id"] or other["content_key"] == candidate["content_key"]:
            return True
        group = candidate["association_group_id"]
        if group and group == other["association_group_id"]:
            return True
    return False


def _tier_cost(slot, candidate):
    target = slot["target_tier"]
    if target is None:
        return 0.0
    if candidate["tier"] is None:
        return UNKNOWN_TIER_PENALTY * TIER_WEIGHT / 2
    return abs(candidate["tier"] - target) * TIER_WEIGHT


def _slot_score(slot, candidate, chosen, role_needs, max_per_topic):
    score = -_tier_cost(slot, candidate)
    for role, need in role_needs.items():
        if need > 0 and role in candidate["roles"]:
            score += ROLE_BONUS
    topics = Counter(t for other in chosen for t in other["topic_ids"])
    for topic in candidate["topic_ids"]:
        if topics[topic] >= max_per_topic:
            score -= TOPIC_OVERLAP_PENALTY * 3
        score -= TOPIC_OVERLAP_PENALTY * topics[topic]
    points = Counter(p for other in chosen for p in other["point_codes"])
    score -= POINT_OVERLAP_PENALTY * sum(points[p] for p in candidate["point_codes"])
    score -= USAGE_WEIGHT * candidate["usage_count"]
    return score


def _paper_score(slots, assignment, role_minimums, max_per_topic):
    chosen = [c for c in assignment.values() if c is not None]
    total = -sum(_tier_cost(slots[i], c) for i, c in assignment.items() if c is not None)
    total -= 100.0 * sum(1 for c in assignment.values() if c is None)
    roles = Counter(r for c in chosen for r in c["roles"])
    total -= ROLE_BONUS * sum(max(0, need - roles[r]) for r, need in role_minimums.items())
    topics = Counter(t for c in chosen for t in c["topic_ids"])
    total -= TOPIC_OVERLAP_PENALTY * sum(max(0, n - 1) for n in topics.values())
    total -= TOPIC_OVERLAP_PENALTY * 3 * sum(max(0, n - max_per_topic) for n in topics.values())
    points = Counter(p for c in chosen for p in c["point_codes"])
    total -= POINT_OVERLAP_PENALTY * sum(max(0, n - 1) for n in points.values())
    total -= USAGE_WEIGHT * sum(c["usage_count"] for c in chosen)
    return total


def _valid_assignment(assignment):
    chosen = [c for c in assignment.values() if c is not None]
    for index, candidate in enumerate(chosen):
        if _conflicts(candidate, chosen[:index]):
            return False
    return True


def _bounded(options, slot, role_minimums):
    """Keep each slot's search space bounded for 10k+ libraries."""
    ranked = sorted(options, key=lambda c: (_tier_cost(slot, c), c["usage_count"], c["id"]))
    kept = ranked[:SLOT_POOL_SIZE]
    seen = {c["id"] for c in kept}
    wanted = set(role_minimums)
    extra = [c for c in ranked[SLOT_POOL_SIZE:] if c["roles"] & wanted][:SLOT_ROLE_EXTRA]
    return kept + [c for c in extra if c["id"] not in seen]


def solve_paper(blueprint: dict, candidates: list[dict], *, excluded_ids=()) -> dict:
    """Assign one candidate per blueprint slot and report alternatives/diagnostics."""
    slots = blueprint_slots(blueprint)
    excluded = {int(qid) for qid in excluded_ids}
    pool = [_normalize(c) for c in candidates if int(c["id"]) not in excluded]
    pool.sort(key=lambda c: c["id"])
    role_minimums = dict(blueprint.get("role_minimums") or {})
    max_per_topic = int(blueprint.get("max_per_topic") or 2)
    eligible = {
        s["slot_index"]: _bounded([c for c in pool if _eligible(s, c)], s, role_minimums)
        for s in slots
    }

    assignment = {s["slot_index"]: None for s in slots}
    remaining = set(assignment)
    while remaining:
        chosen = [c for c in assignment.values() if c is not None]
        # MRV: the slot with the fewest still-usable candidates goes first.
        options = {
            i: [c for c in eligible[i] if not _conflicts(c, chosen)] for i in remaining
        }
        index = min(remaining, key=lambda i: (len(options[i]), i))
        remaining.discard(index)
        if not options[index]:
            continue
        roles = Counter(r for c in chosen for r in c["roles"])
        needs = {r: n - roles[r] for r, n in role_minimums.items()}
        assignment[index] = max(
            options[index],
            key=lambda c: (_slot_score(slots[index], c, chosen, needs, max_per_topic), -c["id"]),
        )

    # Bounded improvement: replace one slot or swap two same-type slots when
    # the whole-paper objective strictly improves.
    best = _paper_score(slots, assignment, role_minimums, max_per_topic)
    for _ in range(MAX_IMPROVE_ROUNDS):
        improved = False
        for i in assignment:
            used = {c["id"] for c in assignment.values() if c is not None}
            for candidate in eligible[i]:
                if candidate["id"] in used:
                    continue
                trial = dict(assignment)
                trial[i] = candidate
                if not _valid_assignment(trial):
                    continue
                score = _paper_score(slots, trial, role_minimums, max_per_topic)
                if score > best + 1e-9:
                    assignment, best, improved = trial, score, True
                    used = {c["id"] for c in assignment.values() if c is not None}
            for j in assignment:
                if j <= i or slots[i]["question_type"] != slots[j]["question_type"]:
                    continue
                a, b = assignment[i], assignment[j]
                if a is None or b is None or not _eligible(slots[i], b) or not _eligible(slots[j], a):
                    continue
                trial = dict(assignment)
                trial[i], trial[j] = b, a
                score = _paper_score(slots, trial, role_minimums, max_per_topic)
                if score > best + 1e-9:
                    assignment, best, improved = trial, score, True
        if not improved:
            break

    chosen = [c for c in assignment.values() if c is not None]
    used = {c["id"] for c in chosen}
    items = []
    for slot in slots:
        candidate = assignment[slot["slot_index"]]
        others = [c for c in chosen if candidate is None or c["id"] != candidate["id"]]
        alternatives = sorted(
            (c for c in eligible[slot["slot_index"]] if c["id"] not in used and not _conflicts(c, others)),
            key=lambda c: (_tier_cost(slot, c), c["usage_count"], c["id"]),
        )[:2]
        items.append({
            **{k: slot[k] for k in ("slot_index", "section_label", "question_type", "target_tier", "score")},
            "question_id": candidate["id"] if candidate else None,
            "tier": candidate["tier"] if candidate else None,
            "roles": sorted(candidate["roles"]) if candidate else [],
            "alternatives": [c["id"] for c in alternatives],
        })
    roles = Counter(r for c in chosen for r in c["roles"])
    return {
        "blueprint_id": blueprint.get("id"),
        "items": items,
        "selected_ids": [item["question_id"] for item in items if item["question_id"] is not None],
        "diagnostics": {
            "requested": len(slots),
            "filled": len(chosen),
            "shortfall_slots": [item["slot_index"] for item in items if item["question_id"] is None],
            "tier_distribution": dict(Counter(str(c["tier"] or "unknown") for c in chosen)),
            "role_counts": dict(roles),
            "role_shortfalls": {
                r: n - roles[r] for r, n in role_minimums.items() if roles[r] < n
            },
            "unknown_tier_count": sum(1 for c in chosen if c["tier"] is None),
            "objective": round(best, 3),
        },
    }
