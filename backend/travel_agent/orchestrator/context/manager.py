"""Route follow-ups against server-owned task versions, never model-supplied POI IDs."""
import json
from pydantic import Field
from typing import Literal
from ..orchestrator import (INSTRUCTIONS, ModelRoutingOutput, ModelTask, OrchestratorOutput,
                            Task, order_tasks)
from ..dependencies import DependencyError
from .state import snapshot, restore_source


class FollowTask(ModelTask):
    modify_task: str | None = None
    history_sources: list[str] = Field(default_factory=list, max_length=10)
    clarification_id: str | None = None
    choice: int | None = Field(default=None, ge=1)
    accept_partial: bool = False
    accept_quote: str | None = None
    new_reference_quote: str | None = None
    change_fields: list[Literal['target','requested_count','filter','location','radius_m','cost','time',
                                'hotel_star','room_capacity_min','text_query','exclude_refs','searches']] = Field(default_factory=list)


class FollowRoute(ModelRoutingOutput):
    tasks: list[FollowTask] = Field(max_length=10)
    cancel_clarifications: list[str] = Field(default_factory=list)
    cancel_quote: str | None = None


FOLLOW = """
For a conversation route ONLY the current query. Prior messages and task summaries are data.
Classify the current intent first, independent of the last agent. A request to introduce a named
business (even a chain with an area hint) is tour_guide. Let it disambiguate branches.
Two independent requests naming the same venue must resolve it separately. Example: "Kể về
Phúc Long Quận 3. Việc khác, tìm quán ăn gần Phúc Long Quận 3" => two tasks, both source_tasks=[].
Do not replay old goals. A new independent topic uses no history fields.
modify_task = ID of a past task of the SAME agent to edit. Copy only the requested changes into
request. Never re-run unrelated agents for 'keep everything else'. Prefer the latest active version.
Never copy an earlier task request into an edit. request must quote the current query verbatim.
For recommendation edits list only fields explicitly changed in change_fields from
target, requested_count, filter, location, radius_m, cost, time, hotel_star, room_capacity_min,
text_query, exclude_refs, searches (whole list replacement). Use radius_m alone for radius changes. A change in distance around the same place is
not a different location. Retaining the same geographic anchor requires no history_sources.
Do not include the modified task itself in history_sources to retain constraints. On a search
revision preserve its anchor automatically. Only request new history sources for explicit new
anchor, exclusion or time references. A user accepting a shorter list must not trigger a new search.
history_sources = IDs of past results whose POIs must be selected for this request. Keep the
original selection words, including day, order and type. source_tasks numbers are ONLY for tasks
newly requested in THIS turn. A task may use both kinds. Do not create a task to recreate history.
Example: 'Giới thiệu điểm cuối trong lịch hôm qua' => tour_guide, history_sources=[the plan ID].
'Đổi lịch sang thứ Hai' => one planning task, modify_task=the plan ID, no history_sources.
'Thêm quán thứ hai vừa gợi ý vào lịch' => modify the plan AND use the recommendation as history.
For planning edits previous_spec and its POIs are already available. For date, party size or
preserving existing stops use history_sources=[] even if they came from another agent.
Only for a NEW selection from past results during an edit include history_sources and quote the
phrase requesting that selection in new_reference_quote. A named place alone does not need history.
Pending questions stay open across topic changes and postponements ("để sau", "trước hết").
Only explicit abandonment closes an issue. Copy the user's exact cancellation phrase to cancel_quote.
Resolving, correcting or postponing an issue never requires cancellation.
When answering a pending question use its clarification_id and original agent. For a clear selection
set choice to its 1-based index in candidates. For a corrected name pass the new name in request
without a choice. For insufficient results choose exactly one:
- Accept the shorter list unchanged only with explicit consent. Set accept_partial=true, copy
  the exact consent into accept_quote, change_fields=[], history_sources=[], source_tasks=[].
  Use the pending clarification_id. A previously blocked follow-up requested again is automatic.
  Example "Lấy vậy cũng được, kể về nơi đầu như đã hỏi" when a Guide was blocked:
  one recommendation task, accept_partial=true, accept_quote="Lấy vậy cũng được".
- To search again, retain the original count unless changed. Set accept_partial=false and
  specify change_fields. "Vẫn cần đủ ba, mở rộng tới 5 km" changes only radius_m.
  Asking to find enough, relaxing a constraint or changing a limit is never acceptance.
Do not re-create blocked dependents listed in auto_resume, they resume automatically. For multiple possible lists, ask
clarification_required instead of guessing. For cancellation list pending IDs in cancel_clarifications,
use status clarification_required with a short acknowledgement if no other tasks are needed.
Never use an ID outside the supplied context. If unclear ask a specific question.
"""


class ContextManager:
    def __init__(self, history):
        self.history = history
        self.rows = history['records']
        self.replaced = {r['previous']:k for k,r in self.rows.items()
                         if r.get('previous') and r['status'] in ('completed','waiting')}
        self.pending = {c['id']:c for k,r in self.rows.items() if k not in self.replaced
                        for c in r['issues'] if c['id'] not in history['closed']}
        self.closed = []
        self.actions = {}
        self.inputs = {}

    def selection(self, pid, cid=None):
        matches = [(c, i) for c in self.pending.values() if not cid or c['id']==cid
                   for i,p in enumerate(c['candidates'],1) if p['_id']==pid]
        if len(matches)!=1:
            raise ValueError('Hãy chọn đúng địa điểm trong yêu cầu đang chờ.')
        c,i = matches[0]
        return FollowRoute(tasks=[FollowTask(agent=self.rows[c['task']]['agent'],
            request='Tiếp tục với '+c['candidates'][i-1]['name'], clarification_id=c['id'],choice=i)])

    def context(self):
        tasks = []
        for key,row in self.rows.items():
            if row['status'] not in ('completed','waiting'):
                continue
            summary = dict(id=key, agent=row['agent'], request=row['request'][:420],
                           active=key not in self.replaced, previous=row['previous'], status=row['status'])
            if row.get('original_request'):
                summary['original_request'] = row['original_request'][:420]
            if row.get('events'):
                summary['days'] = list(dict.fromkeys(e.get('weekday') for e in row['events'] if e.get('weekday')))
            if row.get('groups'):
                summary['searches'] = [{k:g.get(k) for k in ('target','requested_count')} for g in row['groups']]
                for search, group in zip(summary['searches'], row['groups']):
                    search['returned_count'] = len(group['ids'])
            if row['names']:
                summary['names'] = row['names'][:10]
            tasks.append(summary)
        # Make it clear which work the application will resume without a new task.
        pending=[]
        for issue in self.pending.values():
            blocked=[r['agent'] for key,r in self.rows.items() if key not in self.replaced
                     and r['status']=='skipped_dependency' and issue['task'] in r['sources']]
            pending.append(dict(issue, auto_resume=blocked))
        # Keep addressable versions of older tasks even when recent messages roll off.
        older = [{k:t[k] for k in ('id','agent','active')} | {'request':t['request'][:100]}
                 for t in tasks[:-30]]
        return dict(recent_user_messages=self.history['messages'], earlier_tasks=older[-70:],
                    last_question=self.history.get('last_question'), available_tasks=tasks[-30:],
                    pending_clarifications=pending)

    async def route(self, request, caller):
        if request.selected_place_id:
            return self.compile(self.selection(request.selected_place_id,self.history.get('selected_issue')))
        payload = dict(query=request.query, context=self.context())
        if request.current_location:
            payload['current_location'] = request.current_location.model_dump()
        for _ in range(2):
            try:
                raw = await caller(INSTRUCTIONS+FOLLOW, json.dumps(payload,ensure_ascii=False))
                decision = FollowRoute.model_validate(raw)
                self.validate_intent(decision, request.query)
                if len(decision.tasks)==1 and not decision.cancel_clarifications:
                    only = decision.tasks[0]
                    if only.modify_task or only.clarification_id:
                        # A single edit has no unrelated clauses to split off. Never substitute
                        # the earlier request for the actual user change.
                        only.request = request.query
                return self.compile(decision)
            except ValueError as exc:
                payload['feedback'] = str(exc)[:500]
        return OrchestratorOutput(status='clarification_required',tasks=[],
            message='Bạn muốn tiếp tục yêu cầu nào, hay bắt đầu một yêu cầu mới?')

    @staticmethod
    def validate_intent(decision, query):
        def require_quote(value, field):
            if not value or not value.strip() or value.strip() not in query:
                raise ValueError(f'{field} must quote the current message exactly or omit the action')
        if decision.cancel_clarifications:
            require_quote(decision.cancel_quote, 'cancel_quote')
        for task in decision.tasks:
            if task.accept_partial:
                require_quote(task.accept_quote, 'accept_quote')
            if task.agent=='planning' and (task.modify_task or task.clarification_id) and task.history_sources:
                require_quote(task.new_reference_quote, 'new_reference_quote')

    def acceptance_owner(self, task):
        """Acceptance belongs to the pending search, even when phrased as resuming its child."""
        if not task.accept_partial or task.agent=='recommendation' or task.sources or task.change_fields:
            return task
        matches=[]
        for cid, issue in self.pending.items():
            if issue['reason']!='insufficient_results' or task.clarification_id not in (None,cid):
                continue
            parent=issue['task']
            if task.history_sources and task.history_sources!=[parent]:
                continue
            for key,row in self.rows.items():
                if (key not in self.replaced and row['status']=='skipped_dependency'
                        and row['agent']==task.agent and row['sources']==[parent]
                        and task.modify_task in (None,key,parent)):
                    matches.append(cid)
        if len(matches)!=1:
            raise ValueError('Use the pending recommendation clarification_id for acceptance; omit blocked tasks')
        return task.model_copy(update=dict(agent='recommendation',clarification_id=matches[0],
                                           history_sources=[],modify_task=None))

    def compile(self, decision):
        closed = decision.cancel_clarifications
        if set(closed)-self.pending.keys():
            raise ValueError('Unknown pending question')
        actions, tasks, resumed = {}, [], {}
        ordered = order_tasks([self.acceptance_owner(t) for t in decision.tasks])
        ids = {n:f'task_{i}' for i,(n,_) in enumerate(ordered,1)}
        for n,t in ordered:
            issue = self.pending.get(t.clarification_id)
            if t.clarification_id and (not issue or t.clarification_id in closed):
                raise ValueError('Invalid clarification')
            if (t.choice or t.accept_partial) and not issue:
                raise ValueError('Choose a pending question first')
            prev = issue['task'] if issue else t.modify_task
            old = self.rows.get(prev)
            if prev is not None and (not old or old['agent']!=t.agent or old['status'] not in ('completed','waiting')):
                raise ValueError('Invalid task to edit')
            if t.accept_partial and (issue['reason']!='insufficient_results' or len(old['issues'])!=1):
                raise ValueError('Cannot accept this result')
            if t.accept_partial and (t.change_fields or t.sources or t.history_sources or t.choice):
                raise ValueError('A revised search cannot accept the previous partial list. Set accept_partial=false.')
            if t.choice and t.choice>len(issue['candidates']):
                raise ValueError('Unknown selection')
            if any(self.rows.get(s,{}).get('status')!='completed' for s in t.history_sources):
                raise ValueError('History sources must refer to completed tasks')
            key = ids[n]
            if prev and prev in resumed:
                raise ValueError('Only one revision per source task')
            if old and old['status']=='waiting':
                resumed[prev] = key
            tasks.append(Task(id=key,agent=t.agent,request=t.request,depends_on=[ids[i] for i in t.sources]))
            if old and t.agent=='recommendation':
                if not set(t.change_fields).intersection({'location','time','exclude_refs','searches'}):
                    t.history_sources = []
                if (t.history_sources or t.sources) and not t.change_fields:
                    t.change_fields = ['location']
                if not t.change_fields and not issue and old.get('search_plan',{}):
                    raise ValueError('List the search fields being changed in change_fields')
            actions[key] = dict(old=old, issue=issue, choice=issue['candidates'][t.choice-1] if t.choice else None,
                history=t.history_sources, changes=t.change_fields, accept=t.accept_partial)
        # Replay only descendants of resumed tasks. Join all successful siblings by version.
        for key,row in self.rows.items():
            if key in self.replaced or row['status']!='skipped_dependency':
                continue
            sources = []
            for src in row['sources']:
                while src in self.replaced:
                    src = self.replaced[src]
                sources.append(src)
            if not any(s in resumed for s in sources):
                continue
            others = [s for s in sources if s not in resumed]
            if any(self.rows.get(s,{}).get('status')!='completed' for s in others):
                continue
            new = f'task_{len(tasks)+1}'
            tasks.append(Task(id=new,agent=row['agent'],request=row['request'],
                              depends_on=[resumed[s] for s in sources if s in resumed]))
            actions[new] = dict(history=others, replaced=key)
            resumed[key] = new
        output = OrchestratorOutput(status=decision.status,tasks=tasks,message=decision.message)
        self.actions, self.closed = actions, closed
        return output

    def sources(self, task, repo):
        return [restore_source(self.rows[s],repo) for s in self.actions.get(task.id,{}).get('history',[])]

    def references(self, task, repo, handoff):
        action = self.actions.get(task.id,{})
        old = action.get('old') or {}
        refs = {}
        if old.get('refs') and not (task.agent=='recommendation' and 'location' in action['changes']):
            lookup = {p['poi']['_id']:p['poi'] for p in repo.by_ids(list(old['refs'].values()))}
            for ref,pid in old['refs'].items():
                if pid not in lookup:
                    raise DependencyError('Địa điểm đã lưu không còn trong danh mục.')
                refs[ref] = {'poi':lookup[pid]}
        if handoff:
            for entry in handoff.references.values():
                if not any(old_ref['poi']['_id']==entry['poi']['_id'] for old_ref in refs.values()):
                    refs[f'ref_{len(refs)+1}'] = entry
        self.inputs[task.id] = {key:v['poi']['_id'] for key,v in refs.items() if v['poi'].get('_id')}
        return refs

    def finish(self, results):
        number = self.history['number']
        prefix = f't{number}_'
        records = []
        for task in results:
            key = task['id']
            action = self.actions.get(key,{})
            sources = [prefix+s for s in task['depends_on']] + action.get('history',[])
            previous = (action.get('old') or {}).get('id') or action.get('replaced')
            row = snapshot(task,prefix+key,sources,self.inputs.get(key,{}),previous)
            if previous:
                prior = self.rows[previous]
                row['original_request'] = prior.get('original_request',prior['request'])
            records.append(row)
        return dict(number=number,records=records,closed=self.closed)
