"""Safe parser: Python ast -> whitelisted IR. Never eval/exec/compile."""
from __future__ import annotations

import ast
import textwrap

from .ir import (Assign, AugAssign, BinOp, BoolOp, Call, Cmp, Const, For, If, IfExpr, Name, Neg, Not,
                 Program, Return, depth)
from .registry import (BINDERS, COLLECTIONS, GLOBAL_VARS, MAX_BLOCK_DEPTH, MAX_DEPTH, MAX_LENGTH,
                       MAX_PROGRAM_LENGTH, MAX_STATEMENTS, OBJECTIVES, REGISTRY, RESERVED_NAMES)


class DslError(ValueError):
    def __init__(self, code, detail=''):
        self.code, self.detail = code, str(detail)
        super().__init__(f'{code}: {detail}' if detail else code)


_CMP = {ast.Eq: '==', ast.NotEq: '!=', ast.Lt: '<', ast.LtE: '<=', ast.Gt: '>', ast.GtE: '>='}
_BIN = {ast.Add: '+', ast.Sub: '-', ast.Mult: '*', ast.Div: '/'}
_EXPR_NODES = (ast.Expression, ast.Call, ast.Compare, ast.BoolOp, ast.UnaryOp, ast.BinOp, ast.IfExp,
               ast.Name, ast.Constant, ast.Load, ast.And, ast.Or, ast.Not, ast.USub,
               *_BIN, *_CMP)
_STMT_NODES = (ast.Module, ast.Assign, ast.AugAssign, ast.For, ast.If, ast.Return, ast.Store)


def _check_nodes(tree, allowed):
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword):
            raise DslError('keyword', node.arg or '**')
        if not isinstance(node, allowed):
            raise DslError('node', type(node).__name__)


def _expr(node, role, top):
    """Convert one ast expression; `top` marks the root position of a preference."""
    if isinstance(node, ast.Constant):
        if type(node.value) not in (bool, int, float, str):
            raise DslError('constant', repr(node.value))
        return Const(node.value)
    if isinstance(node, ast.Name):
        return Name(node.id)
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name):
            raise DslError('function', type(node.func).__name__)
        name = node.func.id
        if name not in REGISTRY:
            raise DslError('function', name)
        if node.keywords:
            raise DslError('keyword', name)
        if name in OBJECTIVES and not (role == 'preference' and top):
            raise DslError('objective', name)
        return Call(name, tuple(_expr(a, role, False) for a in node.args))
    if isinstance(node, ast.Compare):
        if len(node.ops) != 1:
            raise DslError('chain', 'so sánh nối chuỗi')
        return Cmp(_CMP[type(node.ops[0])], _expr(node.left, role, False), _expr(node.comparators[0], role, False))
    if isinstance(node, ast.BoolOp):
        op = 'and' if isinstance(node.op, ast.And) else 'or'
        values = []
        for v in node.values:
            child = _expr(v, role, False)
            values.extend(child.values if isinstance(child, BoolOp) and child.op == op else [child])
        return BoolOp(op, tuple(values))
    if isinstance(node, ast.UnaryOp):
        operand = _expr(node.operand, role, False)
        return Not(operand) if isinstance(node.op, ast.Not) else Neg(operand)
    if isinstance(node, ast.BinOp):
        return BinOp(_BIN[type(node.op)], _expr(node.left, role, False), _expr(node.right, role, False))
    if isinstance(node, ast.IfExp):
        return IfExpr(_expr(node.test, role, False), _expr(node.body, role, False), _expr(node.orelse, role, False))
    raise DslError('node', type(node).__name__)


def _check_expr_names(node, bound, assigned, loop_vars, assigned_anywhere):
    """bound: x/d available at this point (inside binder conditions)."""
    if isinstance(node, Name):
        n = node.id
        if n in COLLECTIONS or n in GLOBAL_VARS or n in bound or n in loop_vars or n in assigned:
            return
        if n in assigned_anywhere:
            raise DslError('unassigned', n)
        raise DslError('name', n)
    if isinstance(node, Call):
        for i, arg in enumerate(node.args):
            inner = bound | {'x', 'd'} if node.name in BINDERS and i == 1 else bound
            _check_expr_names(arg, inner, assigned, loop_vars, assigned_anywhere)
        return
    for child in _children(node):
        _check_expr_names(child, bound, assigned, loop_vars, assigned_anywhere)


def _children(node):
    if isinstance(node, Cmp) or isinstance(node, BinOp):
        return (node.left, node.right)
    if isinstance(node, BoolOp):
        return node.values
    if isinstance(node, (Not, Neg)):
        return (node.operand,)
    if isinstance(node, IfExpr):
        return (node.test, node.body, node.orelse)
    if isinstance(node, Call):
        return node.args
    return ()


def _check_depth(node):
    if depth(node) > MAX_DEPTH:
        raise DslError('depth', f'độ sâu > {MAX_DEPTH}')


def _parse_expression(text, role):
    if len(text) > MAX_LENGTH:
        raise DslError('length', f'biểu thức dài hơn {MAX_LENGTH} ký tự')
    tree = ast.parse(text, mode='eval')
    _check_nodes(tree, _EXPR_NODES)
    node = _expr(tree.body, role, True)
    _check_depth(node)
    _check_expr_names(node, frozenset(), frozenset(), frozenset(), frozenset())
    return node


# ---------------------------------------------------------------- program form
def _stmts(body, role, level):
    if level > MAX_BLOCK_DEPTH:
        raise DslError('depth', f'lồng câu lệnh > {MAX_BLOCK_DEPTH}')
    out = []
    for i, st in enumerate(body):
        if out and isinstance(out[-1], Return):
            raise DslError('unreachable', 'câu lệnh sau return')
        out.append(_stmt(st, role, level))
    return tuple(out)


def _stmt(st, role, level):
    if isinstance(st, ast.Assign):
        if len(st.targets) != 1 or not isinstance(st.targets[0], ast.Name):
            raise DslError('target', 'phép gán chỉ nhận một tên biến')
        value = _expr(st.value, role, False)
        _check_depth(value)
        return Assign(st.targets[0].id, value)
    if isinstance(st, ast.AugAssign):
        if not isinstance(st.target, ast.Name) or type(st.op) not in _BIN:
            raise DslError('target', 'phép gán kết hợp chỉ nhận tên biến và + - * /')
        value = _expr(st.value, role, False)
        _check_depth(value)
        return AugAssign(st.target.id, _BIN[type(st.op)], value)
    if isinstance(st, ast.For):
        if not isinstance(st.target, ast.Name) or st.orelse:
            raise DslError('target', 'for chỉ nhận một tên biến, không có else')
        it = _expr(st.iter, role, False)
        _check_depth(it)
        if not st.body:
            raise DslError('statement', 'for rỗng')
        return For(st.target.id, it, _stmts(st.body, role, level + 1))
    if isinstance(st, ast.If):
        branches = []
        node = st
        orelse = ()
        while True:
            test = _expr(node.test, role, False)
            _check_depth(test)
            branches.append((test, _stmts(node.body, role, level + 1)))
            if len(node.orelse) == 1 and isinstance(node.orelse[0], ast.If):
                node = node.orelse[0]
                continue
            orelse = _stmts(node.orelse, role, level + 1) if node.orelse else ()
            break
        return If(tuple(branches), orelse)
    if isinstance(st, ast.Return):
        if st.value is None:
            raise DslError('return', 'return phải có giá trị')
        value = _expr(st.value, role, True)
        _check_depth(value)
        return Return(value)
    raise DslError('node', type(st).__name__)


def _count(body):
    total = 0
    for st in body:
        total += 1
        if isinstance(st, For):
            total += _count(st.body)
        elif isinstance(st, If):
            total += sum(_count(b) for _, b in st.branches) + _count(st.orelse)
    return total


def _assigned_names(body, out):
    for st in body:
        if isinstance(st, (Assign, AugAssign)):
            out.add(st.target)
        elif isinstance(st, For):
            _assigned_names(st.body, out)
        elif isinstance(st, If):
            for _, b in st.branches:
                _assigned_names(b, out)
            _assigned_names(st.orelse, out)
    return out


def _flow(body, assigned, loop_vars, anywhere, program_vars):
    """Definite-assignment analysis. Returns (assigned_after, terminates)."""
    a = set(assigned)
    for st in body:
        if isinstance(st, Assign):
            if st.target in RESERVED_NAMES:
                raise DslError('reserved', st.target)
            if st.target in loop_vars:
                raise DslError('loop_var', st.target)
            _check_expr_names(st.value, frozenset(), frozenset(a), frozenset(loop_vars), anywhere)
            a.add(st.target)
        elif isinstance(st, AugAssign):
            if st.target in RESERVED_NAMES:
                raise DslError('reserved', st.target)
            if st.target not in a:
                raise DslError('unassigned', st.target)
            _check_expr_names(st.value, frozenset(), frozenset(a), frozenset(loop_vars), anywhere)
        elif isinstance(st, For):
            if st.target in RESERVED_NAMES:
                raise DslError('reserved', st.target)
            if st.target in loop_vars or st.target in program_vars:
                raise DslError('loop_var', st.target)
            _check_expr_names(st.iter, frozenset(), frozenset(a), frozenset(loop_vars), anywhere)
            _flow(st.body, a, loop_vars | {st.target}, anywhere, program_vars)
        elif isinstance(st, If):
            outs = []
            for test, b in st.branches:
                _check_expr_names(test, frozenset(), frozenset(a), frozenset(loop_vars), anywhere)
                after, term = _flow(b, a, loop_vars, anywhere, program_vars)
                if not term:
                    outs.append(after)
            after, term = _flow(st.orelse, a, loop_vars, anywhere, program_vars) if st.orelse else (set(a), False)
            if not term:
                outs.append(after)
            if not outs:
                return a, True
            a = set.intersection(*outs)
        elif isinstance(st, Return):
            _check_expr_names(st.value, frozenset(), frozenset(a), frozenset(loop_vars), anywhere)
            return a, True
    return a, False


def _parse_program(text, role):
    if len(text) > MAX_PROGRAM_LENGTH:
        raise DslError('length', f'chương trình dài hơn {MAX_PROGRAM_LENGTH} ký tự')
    try:
        tree = ast.parse(text, mode='exec')
    except SyntaxError as exc:
        raise DslError('syntax', exc.msg) from None
    _check_nodes(tree, _EXPR_NODES + _STMT_NODES)
    body = _stmts(tree.body, role, 1)
    if not body or not isinstance(body[-1], Return):
        raise DslError('return', 'câu lệnh cuối phải là return')
    if _count(body) > MAX_STATEMENTS:
        raise DslError('statements', f'quá {MAX_STATEMENTS} câu lệnh')
    if len(body) == 1:
        node = body[0].value
        _check_expr_names(node, frozenset(), frozenset(), frozenset(), frozenset())
        return node
    anywhere = frozenset(_assigned_names(body, set()))
    _flow(body, set(), frozenset(), anywhere, anywhere)
    return Program(body)


def parse_expr(text: str, *, role: str = 'constraint'):
    """Expression form first; program form only when the expression form is not valid Python."""
    if role not in ('constraint', 'preference'):
        raise ValueError('role must be constraint or preference')
    if not isinstance(text, str) or not text.strip():
        raise DslError('syntax', 'biểu thức rỗng')
    stripped = text.strip()
    try:
        ast.parse(stripped, mode='eval')
    except SyntaxError:
        return _parse_program(textwrap.dedent(text).strip('\n').rstrip(), role)
    return _parse_expression(stripped, role)
