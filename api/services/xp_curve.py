"""Pure XP economy math (#1828).

The level curve and the within-day effort weighting live here as pure
functions — no DB, no settings, no imports beyond ``math`` — so both the
gamification engine (which passes the effective, config-resolved constants
in) and ``scripts/xp_economy_sim.py`` (which runs the *same* math against
simulated personas) share one implementation. Changing the pacing of the
economy means changing constants here/​in system_config, never two copies.

Curve shape: geometric growth — the XP cost of level ``l → l+1`` grows by a
constant ratio every level. ``DEFAULT_CURVE_GROWTH = 2 ** 0.1`` is chosen so
the cumulative cost of reaching level 90 is ~50% of reaching level 100
(±10%): the last ten levels hold about half of the total journey, which
keeps early levels fast (dopamine) and the endgame long (prestige).
"""

import math

MAX_LEVEL = 100

# XP required for the level 1 → 2 transition. Scales the whole economy:
# cumulative_xp_for_level(100) ≈ base * 13237.
DEFAULT_CURVE_BASE_XP = 2.5

# Geometric ratio between consecutive level costs — 2 ** 0.1 gives
# cumulative(L90) / cumulative(L100) ≈ 0.503.
DEFAULT_CURVE_GROWTH = 2**0.1

# Within-day diminishing returns: the n-th award of the same event type on
# one logical day is multiplied by ``decay_factor ** (n - 1)`` (rounded
# half-up). Events beyond ``decay_free_after`` occurrences award nothing —
# the daily per-type income is therefore bounded (~base * 1/(1-decay)),
# which is what lets a power user's ceiling stay within ~2x of a median
# user's day while raw activity differs by an order of magnitude.
DEFAULT_DECAY_FACTOR = 0.65
DEFAULT_DECAY_FREE_AFTER = 12

# Substance floors (#1828): content shorter than this never mints XP, and a
# content edit whose length delta is below this is not a meaningful edit.
DEFAULT_MIN_NOTE_CHARS = 12
DEFAULT_MIN_EDIT_DELTA_CHARS = 50


def xp_for_level(level: int, base: float = DEFAULT_CURVE_BASE_XP, growth: float = DEFAULT_CURVE_GROWTH) -> float:
    """XP cost of the ``level → level+1`` transition (geometric)."""
    if level < 1:
        raise ValueError(f"level must be >= 1, got {level}")
    return base * growth ** (level - 1)


def cumulative_xp_for_level(
    level: int, base: float = DEFAULT_CURVE_BASE_XP, growth: float = DEFAULT_CURVE_GROWTH
) -> float:
    """Total XP required to *reach* ``level`` (level 1 costs 0)."""
    if level <= 1:
        return 0.0
    return base * (growth ** (level - 1) - 1.0) / (growth - 1.0)


def level_for_xp(
    total_xp: float,
    base: float = DEFAULT_CURVE_BASE_XP,
    growth: float = DEFAULT_CURVE_GROWTH,
    max_level: int = MAX_LEVEL,
) -> int:
    """Highest level whose cumulative cost is <= ``total_xp`` (1..max_level)."""
    if total_xp <= 0:
        return 1
    # cumulative(l) = base * (g^(l-1) - 1) / (g - 1) <= xp
    #   ⇒ g^(l-1) <= 1 + xp * (g - 1) / base
    #   ⇒ l <= 1 + ln(1 + xp * (g - 1) / base) / ln(g)
    level = int(math.log1p(total_xp * (growth - 1.0) / base) / math.log(growth)) + 1
    # Guard both float edges: cumulative is monotonic, so a boundary value one
    # ulp off must not sit a level too high or too low.
    while level > 1 and cumulative_xp_for_level(level, base, growth) > total_xp:
        level -= 1
    while cumulative_xp_for_level(level + 1, base, growth) <= total_xp:
        level += 1
    return min(level, max_level)


def xp_to_next_level(
    total_xp: float,
    base: float = DEFAULT_CURVE_BASE_XP,
    growth: float = DEFAULT_CURVE_GROWTH,
    max_level: int = MAX_LEVEL,
) -> int | None:
    """XP still needed for the next level; ``None`` at ``max_level``."""
    level = level_for_xp(total_xp, base, growth, max_level)
    if level >= max_level:
        return None
    return max(0, math.ceil(cumulative_xp_for_level(level + 1, base, growth) - total_xp))


def level_progress(
    total_xp: float,
    base: float = DEFAULT_CURVE_BASE_XP,
    growth: float = DEFAULT_CURVE_GROWTH,
    max_level: int = MAX_LEVEL,
) -> float:
    """Fraction (0.0–1.0) of the current level already completed."""
    level = level_for_xp(total_xp, base, growth, max_level)
    if level >= max_level:
        return 1.0
    floor = cumulative_xp_for_level(level, base, growth)
    span = cumulative_xp_for_level(level + 1, base, growth) - floor
    if span <= 0:
        return 0.0
    return min(1.0, max(0.0, (total_xp - floor) / span))


def weighted_xp(
    base_xp: int,
    occurrence: int,
    decay_factor: float = DEFAULT_DECAY_FACTOR,
    free_after: int = DEFAULT_DECAY_FREE_AFTER,
) -> int:
    """Effective XP for the ``occurrence``-th (1-based) same-type award of a day.

    First award is always full price; each further same-type award is
    multiplied by ``decay_factor`` — a bonus for variety, not a penalty for
    volume. Past ``free_after`` occurrences the type stops paying for the
    day, capping per-type daily income.
    """
    if base_xp <= 0 or free_after <= 0 or occurrence > free_after:
        return 0
    if occurrence <= 1:
        return base_xp
    return int(base_xp * decay_factor ** (occurrence - 1) + 0.5)
