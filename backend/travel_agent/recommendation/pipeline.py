"""Run standalone hybrid Recommendation with deterministic top-N retrieval."""

from travel_agent.poi_identity import poi_identity

import asyncio
import json
from functools import partial

try:
    from .planner.family_selector import SearchPlan, build_pool, plan_search
    from .retriever.hybrid_search import CANDIDATE_LIMIT, retrieve, unique_pois
    from .retriever.rating import DEFAULT_REVIEW_SHARE, rank_by_rating
    from .retriever.geography import filter_geography, named_pool, validate_location_context
    from .retriever.constraints import filter_constraints
    from ..place_lookup.resolver import resolve_place, PlaceLookupError
except ImportError:
    from recommendation.planner.family_selector import SearchPlan, build_pool, plan_search
    from recommendation.retriever.hybrid_search import CANDIDATE_LIMIT, retrieve, unique_pois
    from recommendation.retriever.rating import DEFAULT_REVIEW_SHARE, rank_by_rating
    from recommendation.retriever.geography import filter_geography, named_pool, validate_location_context
    from recommendation.retriever.constraints import filter_constraints
    from place_lookup.resolver import resolve_place, PlaceLookupError


async def recommend(request, records, planner, models, geo_context=None, default_radius_m=3000,
                    criterion_threshold=0.8, criterion_bonus=1.0, bonus_cap=None,
                    criterion_scoring="continuous", rating_bonus=1.0, trace=None, landmark_caller=None,
                    rating_review_share=DEFAULT_REVIEW_SHARE):
    def emit(stage, value):
        if trace:
            trace(stage, value)
    # Validate pool/identity shape before any API call.
    build_pool(records, SearchPlan(families=[], search_query="validation", requested_count=5))
    unique_pois(records)
    if geo_context is None:
        try:
            geo_context = json.loads(request.context or "{}")
        except (ValueError, TypeError):
            geo_context = {}
    if not isinstance(geo_context, dict):
        raise ValueError('Location context must be an object')
    validate_location_context(geo_context)
    plan = await asyncio.wait_for(plan_search(request, planner), timeout=180)
    emit('agent1.plan', plan.model_dump())
    landmark_resolution=None
    if plan.location is not None and plan.location.mode=='near_place':
        anchors,anchor_area=named_pool(records,plan.location,geo_context)
        if anchor_area['status']!='resolved':raise PlaceLookupError(plan.location.landmark,'ambiguous')
        landmark_resolution=await resolve_place(plan.location.landmark,anchors,landmark_caller,trace)
        # Use the verified DB coordinates without changing the application's GPS.
        origin_context={'city':None,'district':None,'ward':None,'current_location':{
            'latitude':landmark_resolution['latitude'],'longitude':landmark_resolution['longitude']}}
        gps_location=plan.location.model_copy(update={'mode':'current_location','city':None,
            'district':None,'ward':None,'landmark':None})
        geographic_pool,geography=filter_geography(records,gps_location,origin_context,default_radius_m)
        geography.update(location=plan.location.model_dump(),anchor_poi_id=landmark_resolution['poi_id'],
                         landmark_resolution=landmark_resolution)
    else:
        geographic_pool, geography = filter_geography(records, plan.location, geo_context, default_radius_m)
    pool = build_pool(geographic_pool, plan)
    emit('retriever.geography_family', {'geography': geography, 'after_geography': len(geographic_pool),
                                      'after_family': len(pool)})
    pool, constraints = filter_constraints(pool,plan,geo_context)
    emit('retriever.constraints', constraints)
    emit('retriever.search_started', {'pool_count': len(pool), 'query': plan.search_query})
    # CPU/GPU model work must not block the async event loop.
    retrieval_args={} if not plan.criteria else {
        'criteria':plan.criteria,'criterion_threshold':criterion_threshold,
        'criterion_bonus':criterion_bonus,'bonus_cap':bonus_cap,'criterion_scoring':criterion_scoring}
    rating_families = {'food_drink', 'accommodation'}.intersection(plan.families)
    candidate_limit = max(CANDIDATE_LIMIT, plan.requested_count)
    retrieval_args.update(rating=True, rating_bonus=rating_bonus, return_full_window=True,
                          candidate_limit=candidate_limit, rating_families=rating_families,
                          rating_review_share=rating_review_share)
    if plan.well_known:
        candidates = rank_by_rating(unique_pois(pool), candidate_limit, review_share=rating_review_share)
    else:
        candidates = await asyncio.to_thread(partial(retrieve, pool, plan.search_query, plan.requested_count, models, **retrieval_args))
    rerank_audit=[{'_id':poi_identity(c['poi']),
                   'canonical_name':c['poi'].get('canonical_name'),'scores':c['scores']} for c in candidates]
    emit('retriever.ranking', [{**row,'poi':candidate['poi']} for row,candidate in zip(rerank_audit,candidates)])
    candidates=candidates[:candidate_limit]
    for candidate in candidates:
        identity = poi_identity(candidate["poi"])
        if identity in geography["distances_m"]:
            candidate["poi"] = {**candidate["poi"], "distance_m": geography["distances_m"][identity]}
    emit('retriever.candidates', candidates)
    limitations = list(dict.fromkeys(geography['limitations'] + constraints['limitations']))
    if plan.criteria:
        limitations.append('Điểm criteria chỉ đo độ liên quan văn bản; không tự xác nhận tiện ích có thật.')
    return {"request": request.model_dump(), "search_plan": plan.model_dump(), "geography": geography,
            'landmark_resolution':landmark_resolution,
            'constraints':constraints,
            'rerank_audit':rerank_audit,
            "retrieval": {"pool_records": len(pool), "unique_pool_pois": len(unique_pois(pool)),
                          "candidate_target": candidate_limit, "rrf_k": 60,
                          'criterion_threshold':criterion_threshold,'criterion_bonus':criterion_bonus,'bonus_cap':bonus_cap,
                          'criterion_scoring':criterion_scoring,'rating_scoring':'rating_only' if plan.well_known else 'always_on',
                          'rating_bonus':rating_bonus,'rating_review_share':rating_review_share,
                          'well_known':plan.well_known},
            "candidates": candidates, "limitations": limitations,
            "pois": [candidate['poi'] for candidate in candidates[:plan.requested_count]]}
