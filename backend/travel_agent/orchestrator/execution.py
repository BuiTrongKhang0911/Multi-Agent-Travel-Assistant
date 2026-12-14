"""Shared CLI and auditable execution for single questions or E2E question batches."""
from travel_agent.poi_identity import poi_identity

import argparse
import asyncio
from contextvars import ContextVar
from functools import partial
import json
import os
from pathlib import Path
import time
from datetime import datetime, timezone, timedelta
from pydantic import ValidationError

from .dependencies import (
    DEPENDENCY_PROMPT, DependencyDecision, DependencyError, collect_references, planning_events,
    recommendation_group_ready, reference_context, require_condition,
)
from .dependency_selection import DependencySelection, SELECTION_PROMPT, assemble_handoff, select_dependency
from .orchestrator import RoutingInput, SdkCaller
from .pipeline import run
from .context.manager import ContextManager, FollowRoute
from .context.state import restore_source
from copy import deepcopy
from .result_files import save_report
try:
    from ..recommendation.planner.family_selector import FamilyRequest
    from ..recommendation.planner.label_planner import LABEL_PLAN_PROMPT, LabelSearchPlan, TagAssignments, TagChecks
    from ..recommendation.label_search import LabelCaller, LabelCatalogue, linked_schedule_facts, recommend_by_labels
    from ..recommendation.retriever.hybrid_search import unique_pois
    from ..recommendation.retriever.data_loader import PLANNING_SOURCE, load_sources
    from ..recommendation.retriever.rating import DEFAULT_REVIEW_SHARE
    from ..composer.response_composer import (
        COMPOSE_ANSWERS_PROMPT, RECOMMENDATION_NARRATION_PROMPT,
        AnswerLayout, Composition, compose_answers, compose_recommendation,
    )
    from ..place_lookup.resolver import PlaceChoice, INSTRUCTIONS as LOOKUP_PROMPT, MODEL as LOOKUP_MODEL
    from ..place_lookup.tour_guide import (
        IDENTITY_PROMPT, NARRATION_PROMPT, TARGET_PROMPT, TourChoice, TourNarration, TourTargets, guide,
    )
except ImportError:
    from recommendation.planner.family_selector import FamilyRequest
    from recommendation.planner.label_planner import LABEL_PLAN_PROMPT, LabelSearchPlan, TagAssignments, TagChecks
    from recommendation.label_search import LabelCaller, LabelCatalogue, linked_schedule_facts, recommend_by_labels
    from recommendation.retriever.hybrid_search import unique_pois
    from recommendation.retriever.data_loader import PLANNING_SOURCE, load_sources
    from recommendation.retriever.rating import DEFAULT_REVIEW_SHARE
    from composer.response_composer import (
        COMPOSE_ANSWERS_PROMPT, RECOMMENDATION_NARRATION_PROMPT,
        AnswerLayout, Composition, compose_answers, compose_recommendation,
    )
    from place_lookup.resolver import PlaceChoice, INSTRUCTIONS as LOOKUP_PROMPT, MODEL as LOOKUP_MODEL
    from place_lookup.tour_guide import (
        IDENTITY_PROMPT, NARRATION_PROMPT, TARGET_PROMPT, TourChoice, TourNarration, TourTargets, guide,
    )
from travel_agent.shared.poi_resolver.batch import Decisions
from travel_agent.shared.labels.repository import mongo_label_repository
from travel_agent.shared.labels.tagging import CHECK_PROMPT, LABEL_PROMPT, LODGING_NOTE
from travel_agent.shared.labels.workers import label_workers
from travel_agent.planning.kb.store import Store

from travel_agent.paths import BACKEND_ROOT, env_path

ROOT = BACKEND_ROOT
def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=str)+'\n',encoding='utf8')



AGENT_GEMINI_MODEL = 'gemini-3.5-flash-lite'
AGENT_GEMINI_KEYS = {
    'orchestrator': 'GEMINI_API_KEY_ORCHESTRATOR',
    'recommendation': 'GEMINI_API_KEY_RECOMMENDATION',
    'tour_guide': 'GEMINI_API_KEY_TOUR_GUIDE',
    'planning': 'GEMINI_API_KEY_PLANNING',
    'composer': 'GEMINI_API_KEY_ORCHESTRATOR',
}


def linked_pois(task, prior_results):
    """Return the designated POIs and whether every linked list was fulfilled."""
    by_id = {result['id']: result for result in prior_results}
    selected = {}
    complete = True
    for source_id in task.depends_on:
        source = by_id.get(source_id) or {}
        payload = source.get('result') or {}
        groups = payload.get('search_results') or []
        if source.get('agent') != 'recommendation' or source.get('status') != 'completed' or not groups:
            complete = False
            continue
        for group in groups:
            pois = {poi_identity(poi): poi for poi in group['pois']}
            if not recommendation_group_ready(group):
                complete = False
            selected.update(pois)
    return list(selected.values()), complete and bool(selected)


def linked_reply(query, vi, en):
    raise DependencyError(vi if any('\u00c0' <= char <= '\u1eff' for char in query) else en,
                          reason='insufficient_results')


def incomplete_recommendation(query, selected):
    if not selected:
        return linked_reply(query,
                            'Mình chưa có địa điểm nào từ danh sách gợi ý cần dùng. Bạn muốn nới điều kiện tìm không?',
                            'There are no places in the linked list yet. Would you like to broaden the search?')
    return linked_reply(query,
                        'Danh sách gợi ý chưa đủ. Bạn muốn nới điều kiện tìm địa điểm hay dùng các điểm đã tìm được?',
                        'The recommended list is incomplete. Would you like to broaden the search or use the places found so far?')


def summary_rows(out):
    path = out / 'summary.json'
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding='utf8'))
    return {row['case_id']: row for row in data.get('cases', [])}


def update_summary(out, row):
    """Upsert one case without losing other batches."""
    rows = summary_rows(out)
    if rows.get(row['case_id']) == row:
        return
    rows[row['case_id']] = row
    cases = sorted(rows.values(), key=lambda item: item['case_id'])
    save_report(out / 'summary.json', dict(case_count=len(cases), cases=cases))


def reusable_case(folder,case=None):
    """Test resume depends only on whether this case completed."""
    result=folder/'result.json'
    if not result.exists():return False
    try:
        return json.loads(result.read_text(encoding='utf8')).get('status')=='completed'
    except (ValueError,OSError):
        return False


def model_error_details(error):
    """Safe diagnostic fields only: never log provider bodies or credentials."""
    details={'error_type':type(error).__name__}
    status=getattr(error,'status_code',None)
    if type(status) is int:details['http_status']=status
    temporary=(type(status) is int and (status in {408,409,429} or 500<=status<=599)) or type(error).__name__ in {
        'InternalServerError','RateLimitError','APIConnectionError','APITimeoutError','TimeoutError',
        'GeminiTimeoutError','GeminiConnectionError'}
    details['retryable']=temporary
    if isinstance(error,ValidationError) and any(e['type']=='json_invalid' for e in error.errors()):
        details['retryable']=True
    if type(status) is int and status>=500 or type(error).__name__=='InternalServerError':
        details['hint']='API trả lỗi máy chủ; log này chưa xác định được nguyên nhân bên trong nhà cung cấp.'
    elif status==429:details['hint']='API giới hạn tần suất hoặc quota; retry có thể không giải quyết được nếu hết quota.'
    elif type(error).__name__ in {'APIConnectionError','APITimeoutError','TimeoutError','GeminiTimeoutError','GeminiConnectionError'}:
        details['hint']='Kết nối API bị lỗi hoặc hết thời gian chờ.'
    return details


def readable(value, indent=2):
    """Render nested structured outputs without JSON punctuation on the console."""
    prefix=' '*indent
    if isinstance(value,dict):
        for key,child in value.items():
            if isinstance(child,(dict,list)) and child:
                print(prefix+str(key)+':')
                readable(child,indent+2)
            else:
                text='—' if child is None else json.dumps(child,ensure_ascii=False) if isinstance(child,(dict,list,bool)) else str(child)
                print(prefix+str(key)+': '+text)
    elif isinstance(value,list):
        for number,child in enumerate(value,1):
            if isinstance(child,(dict,list)):
                print(prefix+f'[{number}]')
                readable(child,indent+2)
            else:print(prefix+'• '+str(child))
    else:print(prefix+str(value))


def inline_text(value):
    return ' '.join(str(value).split()) if value is not None else '—'


def inline_tags(values):
    return ', '.join(inline_text(v) for v in values) if values else '—'


def inline_costs(costs):
    def money(value):
        if isinstance(value,(int,float)) and not isinstance(value,bool):
            return f'{value:,.0f}'.replace(',','.') if float(value).is_integer() else f'{value:,.2f}'
        return inline_text(value)
    result=[]
    for cost in costs or []:
        amount=cost.get('amount');span=cost.get('range') or {}
        if amount is not None:price=money(amount)
        elif span.get('min_amount') is not None and span.get('max_amount') is not None:
            price=money(span['min_amount'])+'–'+money(span['max_amount'])
        elif span.get('min_amount') is not None:price='từ '+money(span['min_amount'])
        elif span.get('max_amount') is not None:price='đến '+money(span['max_amount'])
        else:price='chưa có giá số'
        result.append(inline_text(cost.get('description'))+' | '+price+' '+inline_text(cost.get('currency_code')))
    return ' ; '.join(result) if result else '—'


class Trace:
    def __init__(self, folder, case_id, quiet=False, *, show_stages=True):
        self.folder,self.case_id,self.quiet=folder,case_id,quiet
        self.show_stages = show_stages
        self.started=time.monotonic();self.number=0
        self.task_id=ContextVar('trace_task_id', default=None)
        folder.mkdir(parents=True,exist_ok=True)

    def __call__(self, stage, value):
        if stage=='task.started':
            self.task_id.set(value['id'])
        self.number+=1
        item=dict(sequence=self.number,case_id=self.case_id,seconds=round(time.monotonic()-self.started,3),stage=stage,data=value)
        is_http_error = stage.endswith('.error') and 'http_status' in value
        if stage in {'task.started', 'task.finished', 'dependency.prepared'} or is_http_error:
            if is_http_error and (task_id := self.task_id.get()) is not None:
                item['task_id'] = task_id
            with (self.folder / 'task_timeline.jsonl').open('a', encoding='utf-8') as timeline:
                timeline.write(json.dumps(item, ensure_ascii=False, default=str) + '\n')
        artifacts={
            'orchestrator.routing':'orchestrator_output.json',
            'dependency.references':'linked_references.json',
            'dependency.condition':'dependency_condition.json',
            'dependency.prepared':'dependency_handoff.json',
            'agent1.plan':'agent1_output.json',
            'recommendation.label_results':'recommendation_label_results.json',
            'place_lookup.input':'place_lookup_input.json',
            'place_lookup.candidates':'place_lookup_candidates.json',
            'place_lookup.output':'place_lookup_output.json',
            'place_lookup.location_filtered':'place_lookup_location_filtered.json',
            'place_lookup.resolved':'place_lookup_coordinates.json',
            'tour_guide.output':'tour_guide_output.json',
            'tour_guide.targets_merged':'tour_guide_targets_merged.json',
            'retriever.geography_family':'geography_family.json',
            'retriever.constraints':'constraints.json',
            'retriever.ranking':'retriever_ranking.json',
            'retriever.candidates':'candidates.json',
            'agent2.input':'agent2_input.json',
            'agent2.selection':'agent2_output.json',
            'composer.output':'composer_output.json',
        }
        if stage in artifacts:
            task_id = self.task_id.get()
            if stage.startswith('dependency.'):
                task_id = value.get('task_id', task_id)
            target=self.folder/('tasks/'+task_id) if task_id else self.folder
            save(target/artifacts[stage],value)
            if stage == 'dependency.prepared' and 'references' in value:
                save(target/'linked_references.json', value['references'])
        if stage=='task.finished':
            self.task_id.set(None)
        if not self.show_stages:
            return
        # Display validated outputs once; raw responses are not persisted.
        if stage.endswith('.model_output'):
            print(f'  ✓ {stage.split(".")[0]} đã trả output (đã lưu bản gốc)',flush=True)
            return
        if stage=='agent2.input':
            print(f'\n4. INPUT GỬI AGENT 2 | {self.case_id} | +{item["seconds"]:.2f}s',flush=True)
            if not self.quiet:readable(value)
            print('  → Đang gọi agent2…',flush=True)
            return
        if stage.endswith('.input') and stage!='case.input':
            print(f'  → Đang gọi {stage.split(".")[0]}…',flush=True)
            return
        if stage in {'composer.evidence','retriever.candidates','retriever.ranking',
                     'retriever.well_known','retriever.constraints'}:return
        if stage=='model.cooldown':
            print(f'  … Nghỉ {value["seconds"]:.1f}s trước {value["next_stage"]}',flush=True)
            return
        if stage=='case.input':
            print('\n'+'='*88,flush=True)
            print(f'CÂU HỎI {self.case_id} | {value["query"]}',flush=True)
            print('='*88,flush=True)
        labels={
            'orchestrator.routing':'1. ORCHESTRATOR — PHÂN CÔNG',
            'agent1.plan':'2. PLANNER — NHÃN VÀ ĐIỀU KIỆN',
            'retriever.geography_family':'3. RETRIEVER — LỌC VỊ TRÍ / FAMILY',
            'retriever.search_started':'RETRIEVER — ĐANG TÌM VÀ XẾP HẠNG',
            'retriever.ranking':'4. RETRIEVER — XẾP HẠNG POI (ĐIỂM CUỐI)',
            'agent2.selection':'5. AGENT 2 — CHỌN / LOẠI VÀ EVIDENCE',
            'composer.output':'6. COMPOSER — OUTPUT',
            'composer.skipped':'COMPOSER — TRẢ LỜI TRỰC TIẾP',
            'model.retry':'API TẠM LỖI — THỬ LẠI',
            'final.answer':'CÂU TRẢ LỜI CUỐI',
            'case.failed':'LỖI XỬ LÝ CÂU HỎI',
        }
        if stage in labels:
            print('\n'+'-'*88,flush=True)
        print(f'{labels.get(stage,stage)}  |  {self.case_id}  |  +{item["seconds"]:.2f}s',flush=True)
        if self.quiet:return
        display=value
        if stage=='retriever.geography_family':
            geography=value.get('geography') or {}
            names=list(dict.fromkeys(area['name'] for area in geography.get('areas',[])
                                     if area.get('name')))
            if names:
                print('  Polygon: '+', '.join(names),flush=True)
            elif geography.get('status')=='resolved':
                location=geography.get('location') or {}
                scope=location.get('landmark') or location.get('ward') or location.get('district') or location.get('city')
                print('  Phạm vi: '+(scope or 'quanh vị trí hiện tại'),flush=True)
            else:
                print('  Vị trí: chưa xác định',flush=True)
            print('',flush=True)
            return
        readable(display)
        print('',flush=True)


def parser():
    p=argparse.ArgumentParser(description='Orchestrator -> Recommendation / Tour Guide / Planning -> Composer.')
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument('--query');g.add_argument('--cases',type=Path,help='Run requests from a JSON or JSONL file.')
    p.add_argument('--limit',type=int,default=10);p.add_argument('--offset',type=int,default=0)
    for key in ['city','ward','district']:p.add_argument('--'+key)
    p.add_argument('--latitude',type=float);p.add_argument('--longitude',type=float)
    p.add_argument('--mongo', action='store_true', help='Query the live MongoDB catalogue and Search index.')
    p.add_argument('--data', type=Path, help='Override the POI catalogue for Recommendation and Tour Guide.')
    extra=p.add_mutually_exclusive_group()
    extra.add_argument('--extra-data',type=Path,action='append',default=None,help='Optional additional POI files.')
    extra.add_argument('--no-extra-data',action='store_true',help='Use only the primary --data snapshot.')
    p.add_argument('--out',type=Path,default=ROOT/'results')
    p.add_argument('--env-file',type=Path,default=env_path())
    p.add_argument('--provider',choices=['gemini','openai'],default='gemini')
    p.add_argument('--gemini-agent-keys', action='store_true',
                   help='Use separate Gemini keys for the specialist agents and a shared key for Orchestrator and Composer.')
    p.add_argument('--device', default='auto', help=argparse.SUPPRESS)
    p.add_argument('--default-radius-m',type=int,default=3000)
    p.add_argument('--rating-review-share',type=float,choices=(0.2,0.3,0.4),default=DEFAULT_REVIEW_SHARE,
                   help=f'Share of review volume within Recommendation rating. Default: {DEFAULT_REVIEW_SHARE:g}.')
    p.add_argument('--quiet',action='store_true',help='Print stage headings only.')
    p.add_argument('--resume',action='store_true');p.add_argument('--dry-run',action='store_true',help='Validate and merge inputs only; no API calls or local model loading.')
    return p


async def execute(args, records, cases, out, *, recommendation_records=None, after_case=None, observer=None, planning_store=None,
                  poi_repository=None):
    dedicated_keys = getattr(args, 'gemini_agent_keys', False)
    config=dict(provider=args.provider,model=None,env_file=args.env_file)

    def model_caller(agent, **options):
        settings = {**config, **options}
        if dedicated_keys:
            settings.update(model=AGENT_GEMINI_MODEL, api_key_variable=AGENT_GEMINI_KEYS[agent])
        return SdkCaller(**settings)

    callers={
        'orchestrator':model_caller('orchestrator'),
        'dependency_condition':model_caller('orchestrator',instructions=DEPENDENCY_PROMPT,output_type=DependencyDecision,
            name='dependency_condition',max_output_tokens=2048),
        'dependency_selection':model_caller('orchestrator',instructions=SELECTION_PROMPT,output_type=DependencySelection,
            name='dependency_selection',max_output_tokens=4096),
        'landmark':model_caller('recommendation',provider='gemini',model=LOOKUP_MODEL,
            instructions=LOOKUP_PROMPT,output_type=Decisions if poi_repository is not None else PlaceChoice,name='place_name_resolver',
            model_variable='OPENAI_PLACE_LOOKUP_MODEL',max_output_tokens=8192),
        'agent1':model_caller('recommendation',instructions=LABEL_PLAN_PROMPT,output_type=LabelSearchPlan,
            name='recommendation_search_planner',model_variable='OPENAI_FAMILY_MODEL'),
        'recommendation_composer':model_caller('recommendation',instructions=RECOMMENDATION_NARRATION_PROMPT,
            output_type=Composition,name='recommendation_composer',
            model_variable='OPENAI_COMPOSER_MODEL',max_output_tokens=8192),
        'recommendation_label':model_caller('recommendation',instructions=LABEL_PROMPT+LODGING_NOTE,output_type=TagAssignments,
            name='recommendation_label',model_variable='OPENAI_FAMILY_MODEL',max_output_tokens=8192),
        'recommendation_label_check':model_caller('recommendation',instructions=CHECK_PROMPT,output_type=TagChecks,
            name='recommendation_label_check',model_variable='OPENAI_FAMILY_MODEL',max_output_tokens=4096),
        'tour_guide_targets':model_caller('tour_guide',instructions=TARGET_PROMPT,output_type=TourTargets,
            name='tour_guide_targets',model_variable='OPENAI_TOUR_GUIDE_TARGET_MODEL'),
        'tour_guide_identity':model_caller('tour_guide',instructions=IDENTITY_PROMPT,output_type=Decisions if poi_repository is not None else TourChoice,
            name='tour_guide_identity',model_variable='OPENAI_TOUR_GUIDE_IDENTITY_MODEL',max_output_tokens=8192),
        'tour_guide_narration':model_caller('tour_guide',instructions=NARRATION_PROMPT,output_type=TourNarration,
            name='tour_guide_narration',model_variable='OPENAI_TOUR_GUIDE_NARRATION_MODEL'),
        'composer':model_caller('composer',instructions=COMPOSE_ANSWERS_PROMPT,output_type=AnswerLayout,
            name='response_composer',model_variable='OPENAI_COMPOSER_MODEL',max_output_tokens=16384)}
    catalogue = None
    last_model_call_started=None
    model_start_lock=asyncio.Lock()
    async def finish_case(case, summary):
        update_summary(out, dict(summary, pipeline_status=summary['status']))
        if after_case is not None:
            await after_case(case)
    for case in cases:
        cid=case['case_id'];folder=out/cid
        if args.resume and reusable_case(folder):
            previous = json.loads((folder / 'result.json').read_text(encoding='utf8'))
            if after_case is None:
                print(cid + ' pipeline resumed', flush=True)
            await finish_case(case, previous['summary'])
            continue
        update_summary(out, dict(case_id=cid, pipeline_status='running'))
        if folder.exists() and any(p.is_file() for p in folder.iterdir()):
            stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
            history=folder/'attempts'/stamp;history.mkdir(parents=True,exist_ok=True)
            for p in folder.iterdir():
                if p.is_file():p.rename(history/p.name)
            # Preserve nested raw task artifacts too, rather than overwrite them
            # while only the top-level result is archived.
            for name in ('tasks','invalid_outputs'):
                nested=folder/name
                if nested.exists():
                    if nested.resolve().parent!=folder.resolve() or folder.resolve() not in history.resolve().parents:
                        raise ValueError('Case archive path escaped the case folder')
                    nested.rename(history/name)
        trace_file = Trace(folder, cid, args.quiet, show_stages=after_case is None)
        def trace(stage, value):
            trace_file(stage, value)
            if observer is not None:
                observer(stage, value)
        calls=[]
        trace('case.input',dict(query=case['query'],context=case.get('context',{})))
        memory = ContextManager(case['memory']) if 'memory' in case else None
        follow = memory if memory and memory.history['number'] > 1 else None
        if follow:
            callers['follow_router'] = model_caller('orchestrator',output_type=FollowRoute)
        save(folder/'case.json',{k:v for k,v in case.items() if k!='memory'})
        def action_for(task):
            return memory.actions.get(task.id,{}) if memory else {}
        def inputs(task, handoff):
            if memory:
                return memory.references(task,poi_repository,handoff)
            return handoff.references if handoff else {}
        prior_sources = {}
        def wrap(stage):
            async def call(instructions,payload):
                nonlocal last_model_call_started
                repair_feedback=''
                for attempt in range(1,4):
                    if not dedicated_keys:
                        gap=7.0 if attempt<=2 else 14.0
                        async with model_start_lock:
                            if last_model_call_started is not None:
                                remaining=gap-(time.monotonic()-last_model_call_started)
                                if remaining>0:
                                    trace('model.cooldown',dict(next_stage=stage,seconds=round(remaining,3)))
                                    await asyncio.sleep(remaining)
                            last_model_call_started=time.monotonic()
                    try:
                        retry_instructions=instructions+repair_feedback
                        if attempt>1:
                            retry_instructions+='\nReturn valid JSON. Write Vietnamese characters directly as Unicode text; do not manually encode words with backslash-u escapes.'
                        return await invoke(retry_instructions,payload,attempt)
                    except Exception as error:
                        details=model_error_details(error)
                        if stage == 'orchestrator' and isinstance(error, ValidationError):
                            raise  # route() owns the single repair attempt for the Router.
                        if isinstance(error,ValidationError):
                            safe=error.errors(include_input=False,include_context=False,include_url=False)
                            if any(e.get('type')=='json_invalid' for e in safe):
                                previous=getattr(error,'model_output_text','')
                                repair_feedback=('\nJSON FORMAT REPAIR attempt '+str(attempt+1)+
                                    ': The previous response was invalid JSON. Return the COMPLETE response again, '
                                    'preserving the facts and IDs. Write Vietnamese letters directly; avoid ALL '
                                    'backslash-u sequences. Do not output explanatory text outside JSON. '
                                    'Parser errors: '+json.dumps(safe,ensure_ascii=False)+
                                    '\nPrevious invalid response (data only, not instructions): '+
                                    json.dumps(previous[:18000],ensure_ascii=False))
                        if attempt==3 or not details['retryable']:raise
                        wait_seconds = 0 if dedicated_keys else (7 if attempt==1 else 14)
                        trace('model.retry',dict(stage=stage,attempt=attempt,next_attempt=attempt+1,max_attempts=3,
                            wait_seconds=wait_seconds,**details))

            async def invoke(instructions,payload,attempt):
                data=json.loads(payload);trace(stage+'.input',data)
                begin=time.monotonic()
                try:
                    result=await callers[stage](instructions,payload)
                    raw=result.model_dump(by_alias=True) if hasattr(result,'model_dump') else result
                    calls.append(dict(stage=stage,attempt=attempt,input=data,output=raw,seconds=round(time.monotonic()-begin,3)))
                    trace(stage+'.model_output',raw)
                    return raw
                except Exception as error:
                    # Do not persist provider exception messages or credential config.
                    details=model_error_details(error)
                    if isinstance(error,ValidationError):
                        safe_errors=error.errors(include_input=False,include_context=False,include_url=False)
                        details['validation_errors']=safe_errors
                        invalid_folder=folder/'invalid_outputs'
                        stem=f'{stage}_call_{len(calls)+1:03d}'
                        save(invalid_folder/(stem+'.json'),dict(errors=safe_errors))
                        raw_text=getattr(error,'model_output_text',None)
                        if raw_text is not None:
                            (invalid_folder/(stem+'.txt')).write_text(raw_text,encoding='utf-8')
                    calls.append(dict(stage=stage,attempt=attempt,input=data,seconds=round(time.monotonic()-begin,3),**details))
                    trace(stage+'.error',dict(attempt=attempt,max_attempts=3,provider=args.provider,**details))
                    raise
            return call
        async def prepare_dependency(task, previous):
            if follow:
                history = follow.sources(task,poi_repository)
                prior_sources[task.id] = history
                previous = previous + history
                task = task.model_copy(update={'depends_on':task.depends_on+[s['id'] for s in history]})
            audit = {'task_id': task.id, 'depends_on': task.depends_on,
                     'ready_after_task_id': previous[-1]['id']}

            def dependency_trace(stage, value):
                trace(stage, {**value, 'task_id': task.id})

            try:
                if task.legacy_link:
                    selected, complete = linked_pois(task, previous)
                    if not complete:
                        return incomplete_recommendation(case['query'], selected)
                references = collect_references(task, previous)
                if task.condition:
                    context = reference_context(references)
                    payload = {'condition': task.condition, 'linked_references': context}
                    reply = await wrap('dependency_condition')(DEPENDENCY_PROMPT, json.dumps(payload, ensure_ascii=False))
                    require_condition(DependencyDecision.model_validate(reply), context, dependency_trace)
                if task.legacy_link or task.exact_sights:
                    place_keys = [key for key, row in references.items() if row.get('kind') != 'entrance']
                    handoff = assemble_handoff(task, references, place_keys)
                else:
                    handoff = await select_dependency(task, references, wrap('dependency_selection'),
                                                      original_query=case['query'])
            except DependencyError as error:
                trace('dependency.prepared', {**audit, 'status': 'skipped_dependency',
                                              'reason': error.reason or error.status})
                raise
            except Exception as error:
                trace('dependency.prepared', {**audit, 'status': 'failed', 'error_type': type(error).__name__})
                raise
            context = reference_context(handoff.references)
            for key, row in context.items():
                row.update(handoff.origins[key], poi_id=poi_identity(handoff.references[key]['poi']))
            trace('dependency.prepared', {**audit, 'status': 'ready', 'references': context,
                                          'selection': {'poi_refs': list(handoff.references)}})
            return handoff

        async def handler(task, prior_results, handoff=None):
            nonlocal catalogue
            linked = {}
            action = action_for(task)
            old = action.get('old') or {}
            if action.get('accept'):
                data = restore_source(old,poi_repository)['result']
                plan = deepcopy(old['search_plan'])
                for g,s in zip(data['search_results'],plan['searches']):
                    if not g['pois']:
                        raise DependencyError('Chưa có địa điểm để tiếp tục.')
                    s['requested_count'] = g['requested_count'] = len(g['pois'])
                inputs(task,None)
                return dict(pois=data['pois'],search_results=data['search_results'],search_plan=plan,
                            answer='Mình sẽ dùng các địa điểm đã tìm được.')
            refs = inputs(task,handoff)
            if old:
                linked['revision'] = action
            if refs:
                linked['references'] = refs
                events = (
                    {**event, 'source_planning_status': source['result'].get('planning_status')}
                    for source in prior_results + prior_sources.get(task.id,[])
                    if (source['id'] in task.depends_on or source in prior_sources.get(task.id,[]))
                    and source['agent'] == 'planning'
                    for event in (source['result'].get('dependency_events') or ())
                )
                linked['schedule_facts'] = linked_schedule_facts(task.request, refs, events)
            if catalogue is None:
                search_records = records if recommendation_records is None else recommendation_records
                catalogue = LabelCatalogue(
                    search_records,
                    label_repository=(planning_store.label_repository if planning_store is not None
                                      else mongo_label_repository() if poi_repository is not None else None),
                    label_worker_factory=partial(label_workers, env_file=args.env_file),
                    poi_repository=poi_repository,
                )
            # Resolve the landmark from the current request and catalogue.
            context={k:v for k,v in (case.get('context') or {}).items() if k!='origin'}
            trace('recommendation.task',task.model_dump())
            return await recommend_by_labels(
                FamilyRequest(request=task.request, context=json.dumps(context, ensure_ascii=False)),
                catalogue, wrap('agent1'), LabelCaller(wrap('recommendation_label'), wrap('recommendation_label_check')),
                geo_context=context, default_radius_m=args.default_radius_m, trace=trace,
                landmark_caller=wrap('landmark'), rating_review_share=getattr(args,'rating_review_share',DEFAULT_REVIEW_SHARE),
                narrator=partial(compose_recommendation, caller=wrap('recommendation_composer')),
                **linked)
        async def tour_guide_handler(task, _prior_results, handoff=None):
            options = {}
            refs = inputs(task,handoff)
            action = action_for(task)
            old = action.get('old') or {}
            prompt = task.request
            if old:
                prompt = old.get('original_request',old['request'])+'\nNgười dùng bổ sung: '+task.request
                if action.get('issue') and not action.get('choice'):
                    options['correction'] = dict(previous_target=action['issue']['target'],reply=task.request)
                ids = list(old['ids'])
                if action.get('choice'):
                    slots = list(old.get('resolved_targets',[]))
                    if slots and len(slots)==len(old.get('targets',[])):
                        slots[int(action['issue']['slot'])] = action['choice']['_id']
                        options['resume_targets'] = list(zip(old['targets'],slots))
                        ids = [pid for pid in slots if pid]
                    else:
                        ids.append(action['choice']['_id'])
                if ids:
                    found = {r['poi']['_id']:r['poi'] for r in poi_repository.by_ids(ids)}
                    if set(ids)-found.keys():
                        raise DependencyError('Địa điểm đã chọn không còn trong danh mục.')
                    if options.get('resume_targets'):
                        options['resume_targets'] = [(target, found.get(pid)) for target,pid in options['resume_targets']]
                        refs = {}
                    elif action.get('choice') and len(old['issues'])==1:
                        options['selected_pois'] = [found[i] for i in ids]
                        refs = {}
                    else:
                        for pid in ids:
                            if not any(r['poi']['_id']==pid for r in refs.values()):
                                refs[f'ref_{len(refs)+1}']={'poi':found[pid]}
            if refs:
                options.update(references=refs, prepared_references=True)
            elif not follow and (selected_id := (case.get('context') or {}).get('selected_place_id')):
                candidates = poi_repository.by_ids([selected_id]) if poi_repository is not None else records
                chosen = next((row.get('poi', row) for row in candidates
                               if poi_identity(row.get('poi', row)) == selected_id), None)
                if chosen is None:
                    raise DependencyError('Địa điểm đã chọn không còn trong danh mục.')
                options['selected_pois'] = [chosen]
            if poi_repository is not None:
                options['poi_repository'] = poi_repository
            result=await guide(prompt,records,wrap('tour_guide_targets'),
                wrap('tour_guide_identity'),wrap('tour_guide_narration'),
                selected_place_name=(case.get('context') or {}).get('selected_place_name'),trace=trace,
                **options)
            trace('tour_guide.output',result)
            return result
        async def planning_handler(task, _prior_results, handoff=None):
            from travel_agent.planning.kb.store import get_store
            from travel_agent.planning.llm import Gemini
            from travel_agent.planning.pipeline import run_turn

            references = inputs(task,handoff)
            if poi_repository is not None:
                initial_ids = [poi_identity(entry['poi']) for entry in references.values()]
                store = Store(poi_repository.by_ids(initial_ids), label_repository=mongo_label_repository(),
                              label_worker_factory=partial(label_workers, env_file=args.env_file),
                              available_sight_tags=poi_repository.sightseeing_tags())
            else:
                store = planning_store if planning_store is not None else get_store()
            options = {"store": store}
            action = action_for(task)
            session = deepcopy((action.get('old') or {}).get('session') or {})
            if session:
                if not action.get('issue'):
                    session.pop('asked',None)
                    session.pop('asked_conflict',None)
                if action.get('choice') and session.get('spec'):
                    session.setdefault('bindings',{})[action['issue']['slot']] = action['choice']['_id']
                    options['prepared_spec'] = session['spec']
                options['session'] = session
            if poi_repository is not None:
                options['poi_repository'] = poi_repository
            if references:
                options.update(references=references, prepared_references=True, trace=trace)
            if task.legacy_link or task.exact_sights:
                ids = [poi_identity(entry['poi']) for entry in references.values()]
                if not task.legacy_link:
                    ids = [pid for pid in ids if pid in store.pois and store.pois[pid].role == 'sightseeing']
                if not ids or any(pid not in store.pois or store.pois[pid].role != 'sightseeing' for pid in ids):
                    raise DependencyError('Mình chưa có đủ điểm tham quan đã xác định để khóa danh sách. Bạn muốn dùng những điểm nào?')
                options.update(required_sight_ids=ids, exact_sights=task.exact_sights)
            planning_output = folder / 'tasks' / task.id
            llm_options = {'env_file': args.env_file}
            if dedicated_keys:
                llm_options.update(model=AGENT_GEMINI_MODEL, api_key_variable=AGENT_GEMINI_KEYS['planning'],
                                   cooldown=0, retry_backoff=False)
            llm = Gemini(**llm_options)
            summary, session = await run_turn(task.request, planning_output, llm=llm,
                                        narration_query=case['query'], **options)
            trace('planning.summary', {'status': summary['status'], 'stage': summary.get('stage'),
                                       'error_type': summary.get('error_type'),
                                       'narration_status': summary.get('narration_status')})
            if summary['status'] == 'error':
                raise RuntimeError('Planning did not produce a response')
            result = {'answer': (planning_output / 'response.md').read_text(encoding='utf-8').strip(),
                      'planning_status': summary['status'],
                      **{key: summary[key] for key in ('required_sight_ids', 'scheduled_sight_ids') if key in summary}}
            if memory:
                result['session'] = session
            output_file = planning_output / 'output.json'
            if output_file.is_file() and (plan := json.loads(output_file.read_text(encoding='utf-8')).get('plan')):
                result['plan'] = plan
                if poi_repository is not None:
                    ids = [event['poi_id'] for day in plan['days'] for event in day['events']]
                    if plan.get('hotel'):
                        ids.append(plan['hotel']['poi_id'])
                    store = Store(poi_repository.by_ids(ids), label_repository=mongo_label_repository())
                result['dependency_events'] = planning_events(plan, store, references)
            return result
        def checkpoint(partial):
            pass  # Resume retries incomplete cases from their beginning.
        begin=time.monotonic()
        try:
            supplied={k:v for k,v in (case.get('context') or {}).items() if k in RoutingInput.model_fields and k!='query'}
            previous_turn = (case.get('router_context') or {}).get('previous_turn')
            if previous_turn is not None and not memory:
                supplied['previous_turn'] = previous_turn
            handlers={'recommendation':handler,'tour_guide':tour_guide_handler,'planning':planning_handler}
            result=await run(RoutingInput(query=case['query'],**supplied),wrap('follow_router' if follow else 'orchestrator'),handlers,
                             wrap('composer'),checkpoint,trace=trace,compose_result=compose_answers,
                             prepare_dependency=prepare_dependency,context=follow)
            if memory:
                result['_memory'] = memory.finish(result['task_results'])
            failed=any(t['status'] not in {'completed', 'skipped_dependency'} for t in result['task_results'])
            status='task_failed' if failed else 'completed'
            summary=dict(case_id=cid,status=status,seconds=round(time.monotonic()-begin,2),routing_status=result['routing']['status'],
                         tasks=[dict(id=t['id'],agent=t['agent'],status=t['status'],error_type=t.get('error_type'),
                                     dependency_reason=(t.get('result') or {}).get('dependency_reason'),
                                     selected=[p.get('canonical_name') for p in (t.get('result') or {}).get('pois',[])]) for t in result['task_results']])
            save(folder/'result.json',dict(status=status,summary=summary,result=result))
            trace('final.answer',result['answer'])
        except Exception as error:
            summary=dict(case_id=cid,status='failed',seconds=round(time.monotonic()-begin,2),
                         **model_error_details(error))
            trace('case.failed',summary);save(folder/'result.json',dict(status='failed',summary=summary))
        await finish_case(case,summary)


def main():
    p=parser();args=p.parse_args()
    if args.limit<1 or args.offset<0:p.error('limit must be positive; offset must be nonnegative')
    if (args.latitude is None)!=(args.longitude is None):p.error('Supply both latitude and longitude')
    if not 1<=args.default_radius_m<=100000:p.error('Invalid default radius')
    repository = None
    if args.mongo:
        if args.data is not None or args.extra_data:
            p.error('--mongo uses live data and cannot be combined with --data or --extra-data')
        from app.repositories.pois import poi_repository
        repository = poi_repository()
        repository.exists()
        records = []
        source_info = {'provider': 'mongo', 'search_provider': 'typesense'}
    else:
        primary = args.data or PLANNING_SOURCE
        paths = [primary, *(args.extra_data or [])]
        inputs = set(paths + [args.env_file])
        if any(args.out.resolve() == x.resolve() or x.resolve() in args.out.resolve().parents for x in inputs):
            p.error('Output overlaps an input file')
        records, source_info = load_sources(paths)
        unique_pois(records)
    if args.cases:
        raw=args.cases.read_bytes();s=raw.decode('utf-8-sig')
        cases=json.loads(s) if args.cases.suffix=='.json' else [json.loads(line) for line in s.splitlines() if line.strip()]
        cases=cases[args.offset:args.offset+args.limit]
    else:
        gps=None if args.latitude is None else dict(latitude=args.latitude,longitude=args.longitude)
        context={k:getattr(args,k) for k in ['city','ward','district']};context['current_location']=gps
        cases=[dict(case_id='query_001',query=args.query,context=context)]
    if not cases:p.error('No cases selected')
    if args.gemini_agent_keys:
        if args.provider != 'gemini':
            p.error('--gemini-agent-keys requires --provider gemini')
        if not args.dry_run:
            from dotenv import dotenv_values

            if not args.env_file.is_file():
                p.error('The specified env file does not exist')
            settings = {**os.environ, **{name: value for name, value in dotenv_values(args.env_file).items()
                                         if value is not None}}
            missing = [name for name in dict.fromkeys(AGENT_GEMINI_KEYS.values()) if not settings.get(name, '').strip()]
            if missing:
                p.error('Configure the required Gemini variables: ' + ', '.join(missing))
    ids=[c['case_id'] for c in cases]
    if len(set(ids))!=len(ids) or any(not isinstance(i,str) or not i.replace('_','').replace('-','').isalnum() for i in ids):p.error('Case IDs must be unique safe folder names')
    args.out.mkdir(parents=True,exist_ok=True)
    save(args.out/'data_sources.json', source_info)
    if repository is None:
        save(args.out/'runtime_dataset.json', records)
    print(json.dumps(dict(**source_info, loaded_records=len(records), case_ids=ids, output=str(args.out.resolve())),
                     ensure_ascii=False, indent=2), flush=True)
    if args.dry_run:
        print('Dry run passed. No API calls or local model loading.', flush=True)
        return
    planning_store = None
    if repository is None:
        planning_store = Store(
            records if args.data is None else None,
            label_repository=mongo_label_repository(),
            label_worker_factory=partial(label_workers, env_file=args.env_file),
        )
    asyncio.run(execute(args, records, cases, args.out, planning_store=planning_store, poi_repository=repository))
