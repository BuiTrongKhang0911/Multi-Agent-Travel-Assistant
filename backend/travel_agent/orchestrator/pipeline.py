"""Execute routed tasks and compose one evidence-grounded answer."""

import asyncio
from collections import Counter

from .dependencies import DependencyError
from .orchestrator import AGENT_ORDER, route
try:
    from ..composer.response_composer import compose
    from ..place_lookup.resolver import PlaceLookupError
except ImportError:
    from composer.response_composer import compose
    from place_lookup.resolver import PlaceLookupError


async def execute_tasks(tasks, handlers, trace=None, *, prepare_dependency=None, context=None):
    """Run ready tasks concurrently and allow only one Planning handler at a time."""
    completed = {}
    running = {}
    planning_lock = asyncio.Lock()

    async def invoke(task, handler, arguments):
        if trace:
            trace('task.started', task.model_dump())
        return await handler(task, *arguments)

    async def execute(task):
        for source_id in task.depends_on:
            await running[source_id]
        result = {**task.model_dump(), "status": "unavailable", "result": None}
        if task.agent in handlers:
            try:
                previous = list(completed.values())
                handler = handlers[task.agent]
                arguments = (previous,)
                if prepare_dependency is not None and (task.depends_on or
                        (context and context.actions[task.id].get('history'))):
                    sources = [source for source in previous if source['id'] in task.depends_on]
                    handoff = await prepare_dependency(task, previous=sources)
                    arguments = (previous, handoff)
                if task.agent == 'planning':
                    async with planning_lock:
                        result["result"] = await invoke(task, handler, arguments)
                else:
                    result["result"] = await invoke(task, handler, arguments)
                result["status"] = "completed"
            except DependencyError as exc:
                result["status"] = "skipped_dependency"
                result["result"] = {"answer": str(exc), "dependency_status": exc.status,
                                    "dependency_reason": exc.reason or exc.status, "pois": []}
            except Exception as exc:
                # Never expose provider bodies/keys in persisted error details.
                result["status"] = "failed"
                result["error_type"] = type(exc).__name__
                http_status = getattr(exc, 'status_code', None)
                if type(http_status) is int:
                    result['http_status'] = http_status
                if isinstance(exc,PlaceLookupError):result['user_message']=exc.user_message
        if trace:
            trace('task.finished', {k: v for k, v in result.items() if k != 'result'})
        completed[task.id] = result

    async with asyncio.TaskGroup() as group:
        for task in tasks:
            running[task.id] = group.create_task(execute(task))
    return [completed[task.id] for task in tasks]


async def run(request, router, handlers, composer, checkpoint=None, trace=None, *, compose_result=compose,
              prepare_dependency=None, context=None):
    routing = await asyncio.wait_for(context.route(request, router) if context else route(request, router), timeout=180)
    counts = Counter(task.agent for task in routing.tasks)
    intent_counts = {agent: counts[agent] for agent in AGENT_ORDER}
    base = {"question": request.query, "routing": routing.model_dump(), "intent_counts": intent_counts}
    if trace:
        trace('orchestrator.routing', base['routing'])
    if routing.status != "route":
        return {**base,
                "task_results": [], "composer_input": None, "composer_output": None,
                "answer": routing.message, "stage": routing.status}
    task_results = await execute_tasks(routing.tasks, handlers, trace=trace, prepare_dependency=prepare_dependency, context=context)
    partial = {**base, "task_results": task_results, "stage": "awaiting_composer"}
    if checkpoint:
        checkpoint(partial)
    try:
        answer, evidence = await compose_result(request.query, task_results, composer, routing.message)
    except Exception as exc:
        if checkpoint:
            checkpoint({**partial, "stage": "composer_failed", "error_type": type(exc).__name__})
        raise
    if trace:
        if 'fallback_error_type' in evidence:
            trace('composer.fallback', {'error_type': evidence['fallback_error_type']})
        elif 'semantic_output' not in evidence:
            trace('composer.skipped',{'reason':'Câu trả lời được tổng hợp trực tiếp từ kết quả các tác vụ.'})
        trace('composer.evidence', evidence)
        trace('composer.output', answer.model_dump())
    return {**base, "task_results": task_results,
            "composer_input": evidence, "composer_output": answer.model_dump(),
            "answer": answer.answer}
