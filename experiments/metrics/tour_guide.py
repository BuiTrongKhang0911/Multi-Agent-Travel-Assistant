"""Exact match for single and multiple POIs, following the original E2E scorer."""
from statistics import mean


def score(gold, places):
    ids = [match['poi_id'] for place in places for match in place['matches']]
    statuses = {place['status'] for place in places}
    status = next(iter(statuses)) if len(statuses) == 1 else None
    expected = gold['expected_poi_ids']
    expected_count = len(expected) if status == 'matched' else 1
    correct = (status == gold['expected_status'] and set(ids) == set(expected)
               and len(places) == expected_count and len(ids) == len(set(ids)))
    return dict(exact_match=int(correct), passed=correct)


def aggregate(rows):
    return {'exact_match': mean(row['exact_match'] for row in rows) if rows else None}
