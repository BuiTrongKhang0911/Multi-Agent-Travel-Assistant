"""Split constraints on top-level `and` and classify each part into a solver shape."""
from __future__ import annotations

from .ir import BoolOp, Call, Cmp, Const, Name, Not, Program

_FLIP = {'<': '>', '<=': '>=', '>': '<', '>=': '<=', '==': '==', '!=': '!='}


def split_conjuncts(node):
    if isinstance(node, Program):
        return (node,)
    if isinstance(node, BoolOp) and node.op == 'and':
        return tuple(node.values)
    return (node,)


def _is_num(node):
    return isinstance(node, Const) and type(node.value) in (int, float)


def orient(part):
    """Move a numeric constant to the right: 5 <= count(..) -> count(..) >= 5."""
    if isinstance(part, Cmp) and _is_num(part.left) and not _is_num(part.right):
        return Cmp(_FLIP[part.op], part.right, part.left)
    return part


def base_kind(node):
    """Collection kind of a collection expression, or None."""
    if isinstance(node, Name) and node.id in ('sightseeing', 'meals', 'hotel', 'days'):
        return node.id
    if isinstance(node, Call) and node.name in ('day', 'filter', 'union', 'inter', 'diff') and node.args:
        return base_kind(node.args[0])
    return None


def _count_call(node):
    return isinstance(node, Call) and node.name == 'count' and node.args and base_kind(node.args[0])


def _upper_day(p):
    p = orient(p)
    return (isinstance(p, Cmp) and p.op in ('<=', '<') and _is_num(p.right) and _count_call(p.left)
            and isinstance(p.left.args[0], Call) and p.left.args[0].name == 'day')


def classify(part) -> str:
    if isinstance(part, Program):
        return 'check_only'
    p = orient(part)
    if isinstance(p, Call) and p.name == 'all' and base_kind(p.args[0]) == 'days' and _upper_day(p.args[1]):
        return 'upper_bound'
    if isinstance(p, Call) and p.name == 'all' and base_kind(p.args[0]) in ('sightseeing', 'meals', 'hotel'):
        return 'item_filter'
    if isinstance(p, Cmp) and _is_num(p.right):
        left = p.left
        if p.op == '==' and p.right.value == 0 and _count_call(left) and base_kind(left.args[0]) != 'days':
            return 'item_filter'
        if p.op in ('<=', '<'):
            if _count_call(left):
                return 'upper_bound'
            if isinstance(left, Call) and left.name == 'sum' and base_kind(left.args[0]):
                return 'upper_bound'
            if isinstance(left, Call) and left.name == 'cost':
                return 'upper_bound'
        if p.op in ('>=', '>') and _count_call(left):
            k = p.right.value
            if (p.op == '>=' and k >= 1) or (p.op == '>' and k >= 0):
                return 'lower_bound'
    if isinstance(p, Call) and p.name == 'exists':
        return 'lower_bound'
    return 'check_only'


def expand_exact(part):
    """count(T[, c]) == k with k > 0 means 'exactly k': split into a lower and an upper bound,
    so the solver can seed k elements and refuse the (k+1)-th."""
    p = orient(part)
    if (isinstance(p, Cmp) and p.op == '==' and _is_num(p.right) and p.right.value > 0
            and _count_call(p.left) and base_kind(p.left.args[0]) != 'days'):
        return (Cmp('>=', p.left, p.right), Cmp('<=', p.left, p.right))
    return (part,)


def label_of(cond):
    """Return q when cond is exactly label(x, 'q')."""
    if isinstance(cond, Call) and cond.name == 'label' and len(cond.args) == 2 and isinstance(cond.args[1], Const):
        return cond.args[1].value
    return None


def negated_label(cond):
    if isinstance(cond, Not):
        return label_of(cond.operand)
    return None
