"""Canonical printer: parse_expr(print_expr(t)) == t for every valid IR."""
from __future__ import annotations

from .ir import (Assign, AugAssign, BinOp, BoolOp, Call, Cmp, Const, For, If, IfExpr, Name, Neg, Not,
                 Program, Return)

_PREC_BIN = {'+': 5, '-': 5, '*': 6, '/': 6}


def _prec(node):
    if isinstance(node, IfExpr):
        return 0
    if isinstance(node, BoolOp):
        return 1 if node.op == 'or' else 2
    if isinstance(node, Not):
        return 3
    if isinstance(node, Cmp):
        return 4
    if isinstance(node, BinOp):
        return _PREC_BIN[node.op]
    if isinstance(node, Neg):
        return 7
    return 8


def _const(value):
    if type(value) is bool:
        return 'True' if value else 'False'
    if type(value) is int:
        return str(value)
    if type(value) is float:
        return repr(value)
    escaped = value.replace('\\', '\\\\').replace("'", "\\'").replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t')
    return "'" + escaped + "'"


def _wrap(node, wrap):
    text = print_node(node)
    return '(' + text + ')' if wrap else text


def print_node(node) -> str:
    if isinstance(node, Const):
        return _const(node.value)
    if isinstance(node, Name):
        return node.id
    if isinstance(node, Call):
        return node.name + '(' + ', '.join(print_node(a) for a in node.args) + ')'
    if isinstance(node, BoolOp):
        p = _prec(node)
        return f' {node.op} '.join(_wrap(v, _prec(v) <= p) for v in node.values)
    if isinstance(node, Not):
        return 'not ' + _wrap(node.operand, _prec(node.operand) < 3)
    if isinstance(node, Neg):
        return '-' + _wrap(node.operand, _prec(node.operand) < 7)
    if isinstance(node, Cmp):
        return _wrap(node.left, _prec(node.left) <= 4) + f' {node.op} ' + _wrap(node.right, _prec(node.right) <= 4)
    if isinstance(node, BinOp):
        p = _prec(node)
        return _wrap(node.left, _prec(node.left) < p) + f' {node.op} ' + _wrap(node.right, _prec(node.right) <= p)
    if isinstance(node, IfExpr):
        return (_wrap(node.body, _prec(node.body) == 0) + ' if ' + _wrap(node.test, _prec(node.test) == 0)
                + ' else ' + print_node(node.orelse))
    raise TypeError(type(node).__name__)


def _lines(body, level, out):
    pad = '    ' * level
    for st in body:
        if isinstance(st, Assign):
            out.append(f'{pad}{st.target} = {print_node(st.value)}')
        elif isinstance(st, AugAssign):
            out.append(f'{pad}{st.target} {st.op}= {print_node(st.value)}')
        elif isinstance(st, For):
            out.append(f'{pad}for {st.target} in {print_node(st.iter)}:')
            _lines(st.body, level + 1, out)
        elif isinstance(st, If):
            for i, (test, branch) in enumerate(st.branches):
                out.append(f"{pad}{'if' if i == 0 else 'elif'} {print_node(test)}:")
                _lines(branch, level + 1, out)
            if st.orelse:
                out.append(f'{pad}else:')
                _lines(st.orelse, level + 1, out)
        elif isinstance(st, Return):
            out.append(f'{pad}return {print_node(st.value)}')
        else:
            raise TypeError(type(st).__name__)


def print_expr(node) -> str:
    if isinstance(node, Program):
        out = []
        _lines(node.body, 0, out)
        return '\n'.join(out)
    return print_node(node)
