"""Tool policy for ReAct one-shot. The first submission ends the run."""

async def dispatch(action, lookup):
    return await lookup(action)


def submission_status(plan):
    return 'submitted' if plan is not None else 'no_plan'
