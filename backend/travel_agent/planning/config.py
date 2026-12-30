"""All tunable constants of Planning v2 in one place.

Values that are project choices (weights, speeds,
default windows) are marked as such so they can be calibrated later.
"""
from __future__ import annotations

from pathlib import Path

from travel_agent.paths import BACKEND_ROOT, HCM_BOUNDARIES, POI_CATALOGUE, WORKSPACE_ROOT


PACKAGE = Path(__file__).resolve().parent
PROJECT = BACKEND_ROOT
ROOT = WORKSPACE_ROOT
DATA_FILE = POI_CATALOGUE
AREA_BOUNDARIES_FILE = HCM_BOUNDARIES
STATE_DIR = PACKAGE / 'state'                 # travel matrix
TRAVEL_MATRIX_FILE = STATE_DIR / 'travel_matrix.json'
DEFAULT_OUT = PACKAGE / 'results'

WEEKDAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')
WEEKDAY_VI = {'monday': 'Thứ Hai', 'tuesday': 'Thứ Ba', 'wednesday': 'Thứ Tư', 'thursday': 'Thứ Năm',
              'friday': 'Thứ Sáu', 'saturday': 'Thứ Bảy', 'sunday': 'Chủ Nhật'}

# Trip defaults (project choices, reported as assumptions when used).
DEFAULT_DAY_START = 9 * 60
DEFAULT_DAY_END = 21 * 60
DEFAULT_WEEKDAY = 'saturday'
DEFAULT_ADULTS = 2
PACE_MAX_VISITS = {'relaxed': 3, 'normal': 4, 'packed': 6}
MAX_CONTINUOUS_ACTIVITY_MINUTES = 300     # comfort rule: a meal or the hotel must break longer stretches

# Meals: start window [lo, hi) and eating duration, minutes from midnight.
def allows_onsite(requirements, day, meal):
    """No dish evidence is attached to generic meals inside a sight."""
    import re
    for req in requirements:
        params = req.get('params') or {}
        scope = params.get('scope') or {}
        if (scope.get('days') and day not in scope['days']) or params.get('day') not in (None, day):
            continue
        if (scope.get('meals') and meal not in scope['meals']) or params.get('meal') not in (None, meal):
            continue
        if req['template'] == 'custom':
            expr = params.get('expr', '')
            if re.search(r'\bmeals\b', expr) and re.search(r'\b(label|name)\s*\(', expr):
                return False
        if params.get('target') != 'meal':
            continue
        flt = params.get('filter') or {}
        if params.get('name') or any(flt.get(k) for k in ('dishes', 'tags', 'new_tags', 'names')):
            return False
    return True


MEALS = {'breakfast': (6 * 60, 9 * 60, 30), 'lunch': (11 * 60, 13 * 60 + 30, 60), 'dinner': (17 * 60, 19 * 60 + 30, 60)}
ACCESS_MINUTES = 7                         # parking, ticket queue, walking to the entrance (sightseeing only)
MEAL_RETURN_MARGIN = 30                    # a meal is required only if it ends at least this long before the day ends

# Travel model used when no precomputed matrix exists (project estimates for HCMC by car).
ROAD_FACTOR = 1.35                         # road distance / straight-line distance
SPEED_KMH = {'morning': 22.0, 'midday': 25.0, 'evening_peak': 16.0, 'night': 28.0, 'average': 22.0}
PICKUP_MINUTES = 4                         # waiting for a ride-hailing car
BUCKETS = (('morning', 6 * 60, 11 * 60), ('midday', 11 * 60, 16 * 60), ('evening_peak', 16 * 60, 19 * 60),
           ('night', 19 * 60, 24 * 60))

# GrabCar-like fare per leg (VND), from the project's reference table.
FARES = {4: (28_473, 9_818), 6: (33_382, 12_764)}   # seats: (first 2 km, per extra km)

# Candidate pool sizes.
MAX_SIGHT_CANDIDATES = 45
MAX_FOOD_CANDIDATES = 40
MAX_HOTEL_CANDIDATES = 5      # hotel is a decision of the solver among the top-K
MAX_HOTEL_CANDIDATES_RELAXED = 8   # when no hotel meets every requirement: options mixing the ways to break them
HOTEL_ALTERNATIVES = 3        # cheapest options that break a lodging requirement, kept for conflicts and relaxation
LABEL_TOP_PER_TAG = 15

# Objective weights (project choices; calibrate with pairwise human judgments later).
W_VISIT_VALUE = 1            # per (quality 0-100) x visit minute
W_TRAVEL_MINUTE = 40         # one travel minute ~ 40 points
W_FOOD_QUALITY = 15          # per food quality point
W_FOOD_NEAR_KM = 8           # candidate selection only: quality points traded per km to the nearest candidate sight
W_REPEAT_1 = 3_000           # second visit of the same main category
W_REPEAT_2 = 6_000           # each further visit of the same category
W_SOFT_REQUIREMENT = 200_000  # per priority level of an unmet soft requirement
W_COST_PER_1000 = 1          # only when the user asks to minimise cost
W_CHANGE = 50_000            # per sight added or removed versus the previous plan in an edit turn
W_HOTEL_QUALITY = 300          # per hotel quality point (0-100)
W_MISSING_MEAL = 400_000     # a meal slot left empty
W_PREFER_LABEL = 8_000       # bonus per item that matches a soft "prefer" requirement

SOLVER_SECONDS = 20.0
STRICT_RETRY_FACTOR = 3      # strict solve ended UNKNOWN: one more strict solve with this many times the limit
SOLVER_WORKERS = 8
SOLVER_SEED = 42
ALTERNATIVES = 1
CUSTOM_RESOLVE_ROUNDS = 3    # re-solves with a cut when a free-DSL requirement fails

LLM_MODEL = 'gemini-3.5-flash-lite'
LLM_RETRIES = 2
REFERENCE_DATE = None        # set by the pipeline from --reference-date
