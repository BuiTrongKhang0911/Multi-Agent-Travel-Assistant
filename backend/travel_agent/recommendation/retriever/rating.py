"""Use the highest review-count adjusted source score for a soft ranking bonus."""
from travel_agent.poi_identity import poi_identity

import copy
import math
import re
import unicodedata

REVIEW_COUNT_M = 30
DEFAULT_REVIEW_SHARE = 0.40


def rank_by_rating(pois, target, *, review_share=DEFAULT_REVIEW_SHARE):
    rows = [
        {'poi': copy.deepcopy(poi), 'scores': {'rating': rating_reward(poi, enabled=True, weight=1.0)},
         'scoring_basis': 'rating_fallback', 'rerank_by_requirement': {}}
        for poi in pois
    ]
    blend_candidate_ratings([row['scores']['rating'] for row in rows], review_share)
    for row in rows:
        row['scores']['final'] = row['scores']['rating']['bonus']
    rows.sort(key=lambda row: (-row['scores']['final'], str(poi_identity(row['poi']))))
    return rows[:target]


def rating_summary(poi):
    """Keep one entry per declared origin; prefer direct over relayed ratings.

    Unknown provenance overlap across different origins cannot be inferred.
    Score each eligible origin as (rating_5 / 5) * n / (n + 30).
    Use the maximum eligible source score. Missing/invalid counts remain in audit
    but cannot provide the winning score.
    Never invent counts or change stored POIs.
    """
    groups, skipped = {}, []
    entries = poi.get('rating') or []
    if not isinstance(entries, list):
        entries = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            skipped.append({'index': index, 'reason': 'invalid entry'})
            continue
        score, scale, source = entry.get('score'), entry.get('scale'), entry.get('source')
        if (type(score) not in (int, float) or type(scale) not in (int, float)
                or not math.isfinite(score) or not math.isfinite(scale)
                or scale not in (5, 10) or not 0 <= score <= scale
                or not isinstance(source, str) or not source.strip()
                or entry.get('review_count') == 0):
            skipped.append({'index': index, 'reason': 'missing/invalid rating or zero reviews'})
            continue
        # Explicit "Google Maps (qua Wanderlog)" belongs to Google Maps.
        origin = source.split('(', 1)[0].strip()
        normalized = ''.join(c for c in unicodedata.normalize('NFD', origin.casefold().replace('đ', 'd'))
                             if unicodedata.category(c) != 'Mn')
        key = re.sub(r'[^a-z0-9]', '', normalized)
        if key in {'google', 'googlemap', 'googlemaps'}:
            key = 'googlemaps'
        if not key:
            skipped.append({'index': index, 'reason': 'missing source identity'})
            continue
        row = {'index': index, 'origin': origin, 'source': source, 'source_url': entry.get('source_url'),
               'score_5': score / scale * 5, 'review_count': entry.get('review_count')}
        # ISO snapshot dates can break same-priority ties; stable first otherwise.
        date = entry.get('retrieved_at')
        date = date if isinstance(date, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', date) else ''
        priority = ('(' not in source, date)
        if key not in groups or priority > groups[key][0]:
            if key in groups:
                skipped.append({'index': groups[key][1]['index'], 'reason': 'duplicate origin'})
            groups[key] = (priority, row)
        else:
            skipped.append({'index': index, 'reason': 'duplicate origin'})
    sources = [value[1] for value in groups.values()]
    for source in sources:
        count = source['review_count']
        eligible = type(count) is int and count > 0
        source['scoring_eligible'] = eligible
        source['count_factor'] = count / (count + REVIEW_COUNT_M) if eligible else None
        source['adjusted_normalized'] = source['score_5'] / 5 * source['count_factor'] if eligible else None
        source['scoring_exclusion'] = None if eligible else 'missing_or_invalid_review_count'
    eligible_scores = [s['adjusted_normalized'] for s in sources if s['scoring_eligible']]
    adjusted = max(eligible_scores) if eligible_scores else None
    average = sum(s['score_5'] for s in sources) / len(sources) if sources else None
    return {'average_5': average, 'normalized': average / 5 if average is not None else None,
            'adjusted_normalized': adjusted, 'review_count_m': REVIEW_COUNT_M,
            'scoring_method': 'max_per_origin_(rating_5/5)*(n/(n+m))',
            'scoring_source_count': len(eligible_scores),
            'missing_or_invalid_count_sources': len(sources) - len(eligible_scores),
            'source_count': len(sources), 'sources': sources, 'skipped': skipped}


def rating_reward(poi, *, enabled=False, weight=1.0):
    if type(enabled) is not bool or not math.isfinite(weight) or not 0 <= weight <= 1:
        raise ValueError('Invalid rating scoring settings')
    summary = rating_summary(poi)
    return {**summary, 'enabled': enabled, 'weight': weight,
            'bonus': weight * summary['adjusted_normalized'] if enabled and summary['adjusted_normalized'] is not None else 0.0}


def blend_candidate_ratings(ratings, review_share=DEFAULT_REVIEW_SHARE, *, max_review_count=None):
    """Recompute rating bonuses using the candidate group or a fixed reference."""
    if not math.isfinite(review_share) or not 0 <= review_share <= 1:
        raise ValueError('Review share must be between 0 and 1')
    max_count = max_review_count
    if max_count is None:
        max_count = max((source['review_count'] for rating in ratings if rating['enabled']
                         for source in rating['sources'] if source['scoring_eligible']), default=0)
    elif type(max_count) is not int or max_count <= 0:
        raise ValueError('Reference review count must be a positive integer')
    log_max = math.log(max_count) if max_count > 1 else None
    for rating in ratings:
        scores = []
        for source in rating['sources']:
            eligible = rating['enabled'] and source['scoring_eligible']
            if eligible:
                # When the reference is one, all positive counts reach its cap.
                review_score = math.log(min(source['review_count'], max_count)) / log_max if log_max else 1.0
                score = (1 - review_share) * source['score_5'] / 5 + review_share * review_score
                scores.append(score)
            else:
                review_score = score = None
            source['adjusted_normalized'] = score
            source['count_factor'] = review_score
        best = max(scores, default=None)
        rating.update(
            scoring_method='max_per_origin_star_and_log_review_count',
            review_count_m=None,
            candidate_max_review_count=max_count,
            review_share=review_share,
            adjusted_normalized=best,
            bonus=0.0 if best is None else rating['weight'] * best,
        )
