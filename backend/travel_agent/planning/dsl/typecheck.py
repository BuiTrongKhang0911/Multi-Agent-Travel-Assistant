"""Static types for Constraint_DSL. Types: bool, num, name, time, weekday, meal, day,
objective, str (untyped string literal), ('coll', kind), ('elem', kind)."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .ir import (Assign, AugAssign, BinOp, BoolOp, Call, Cmp, Const, For, If, IfExpr, Name, Neg, Not,
                 Program, Return)
from .parse import DslError, parse_expr
from .registry import COLLECTIONS, COST_VALUES, GLOBAL_VARS, MEAL_VALUES, REGISTRY, WEEKDAY_VALUES

CLOCK = re.compile(r'^([01][0-9]|2[0-3]):[0-5][0-9]$')
_ELEMENT_FUNCS = {
    'label': ('sightseeing', 'meals', 'hotel'), 'name': ('sightseeing', 'meals', 'hotel', 'place'),
    'price': ('sightseeing', 'meals', 'hotel'), 'rating': ('sightseeing', 'meals', 'hotel'),
    'star': ('hotel',), 'rooms': ('hotel',), 'meal': ('meals',),
    'start': ('sightseeing', 'meals'), 'end': ('sightseeing', 'meals'),
    'duration': ('sightseeing', 'meals'), 'day_of': ('sightseeing', 'meals'),
    'travel_to': ('sightseeing', 'meals'),
}
_ELEMENT_RETURNS = {'label': 'bool', 'name': 'name', 'price': 'num', 'rating': 'num', 'star': 'num',
                    'rooms': 'num', 'meal': 'meal', 'start': 'time', 'end': 'time', 'duration': 'num',
                    'day_of': 'num', 'travel_to': 'num'}
_DAY_RETURNS = {'weekday': 'weekday', 'leave_time': 'time', 'return_time': 'time', 'travel_minutes': 'num'}
_VALUE_SETS = {'weekday': WEEKDAY_VALUES, 'meal': MEAL_VALUES}


@dataclass(frozen=True)
class TypeContext:
    number_of_days: int | None = None


def _tname(t):
    return f'{t[0]}:{t[1]}' if isinstance(t, tuple) else t


def _arity(call, *counts):
    if len(call.args) not in counts:
        raise DslError('type', f'{call.name} nhận {"/".join(map(str, counts))} tham số')


class _Checker:
    def __init__(self, ctx, role):
        self.ctx, self.role = ctx, role

    # --------------------------------------------------------------- helpers
    def day_arg(self, node, env, fn):
        if isinstance(node, Const):
            if type(node.value) is not int:
                raise DslError('day', f'{fn}: ngày phải là số nguyên')
            n = self.ctx.number_of_days
            if node.value < 1 or (n is not None and node.value > n):
                raise DslError('day', f'{fn}: ngày {node.value} ngoài khoảng 1..{n}')
            return
        if self.infer(node, env) != 'day':
            raise DslError('type', f'{fn}: tham số phải là một ngày')

    def coll(self, node, env, fn):
        t = self.infer(node, env)
        if not (isinstance(t, tuple) and t[0] == 'coll'):
            raise DslError('type', f'{fn}: tham số đầu phải là tập hợp, nhận {_tname(t)}')
        return t[1]

    def bind(self, kind, env):
        inner = dict(env)
        if kind == 'days':
            inner['d'] = 'day'
        else:
            inner['x'] = ('elem', kind)
        return inner

    def string_const(self, node, fn):
        if not (isinstance(node, Const) and type(node.value) is str and node.value.strip()):
            raise DslError('type', f'{fn}: tham số phải là chuỗi khác rỗng')
        return node.value

    # ----------------------------------------------------------------- infer
    def infer(self, node, env):
        if isinstance(node, Const):
            return {bool: 'bool', int: 'num', float: 'num', str: 'str'}[type(node.value)]
        if isinstance(node, Name):
            if node.id in COLLECTIONS:
                return ('coll', node.id)
            if node.id in GLOBAL_VARS:
                return 'num'
            if node.id in env:
                return env[node.id]
            raise DslError('scope', node.id)
        if isinstance(node, Call):
            return self.call(node, env)
        if isinstance(node, Cmp):
            return self.compare(node, env)
        if isinstance(node, BoolOp):
            for v in node.values:
                self.expect(v, env, 'bool', node.op)
            return 'bool'
        if isinstance(node, Not):
            self.expect(node.operand, env, 'bool', 'not')
            return 'bool'
        if isinstance(node, Neg):
            self.expect(node.operand, env, 'num', '-')
            return 'num'
        if isinstance(node, BinOp):
            self.expect(node.left, env, 'num', node.op)
            self.expect(node.right, env, 'num', node.op)
            return 'num'
        if isinstance(node, IfExpr):
            if self.infer(node.test, env) != 'bool':
                raise DslError('branch', 'điều kiện của if-else phải là bool')
            a, b = self.infer(node.body, env), self.infer(node.orelse, env)
            if a != b or a == 'objective':
                raise DslError('branch', f'hai nhánh khác kiểu: {_tname(a)}, {_tname(b)}')
            return a
        raise DslError('node', type(node).__name__)

    def expect(self, node, env, want, where):
        t = self.infer(node, env)
        if t != want:
            raise DslError('type', f'{where}: cần {want}, nhận {_tname(t)}')
        return t

    def call(self, c, env):
        n = c.name
        if n in _ELEMENT_FUNCS:
            _arity(c, 2 if n == 'label' else 1)
            t = self.infer(c.args[0], env)
            if not (isinstance(t, tuple) and t[0] == 'elem'):
                raise DslError('type', f'{n}: tham số phải là một phần tử, nhận {_tname(t)}')
            if t[1] not in _ELEMENT_FUNCS[n]:
                raise DslError('type', f'{n} trên {t[1]}')
            if n == 'label':
                self.string_const(c.args[1], 'label')
            return _ELEMENT_RETURNS[n]
        if n == 'dist_km':
            _arity(c, 2)
            for a in c.args:
                t = self.infer(a, env)
                if not (isinstance(t, tuple) and t[0] == 'elem'):
                    raise DslError('type', 'dist_km: tham số phải là phần tử hoặc place(...)')
            return 'num'
        if n in _DAY_RETURNS:
            _arity(c, 1)
            self.day_arg(c.args[0], env, n)
            return _DAY_RETURNS[n]
        if n == 'place':
            _arity(c, 1)
            self.string_const(c.args[0], 'place')
            return ('elem', 'place')
        if n == 'cost':
            _arity(c, 1)
            v = self.string_const(c.args[0], 'cost')
            if v not in COST_VALUES:
                raise DslError('value', f'cost: {v}')
            return 'num'
        if n == 'day':
            _arity(c, 2)
            kind = self.coll(c.args[0], env, 'day')
            if kind not in ('sightseeing', 'meals'):
                raise DslError('type', f'day trên {kind}')
            self.day_arg(c.args[1], env, 'day')
            return ('coll', kind)
        if n == 'filter':
            _arity(c, 2)
            kind = self.coll(c.args[0], env, 'filter')
            self.expect(c.args[1], self.bind(kind, env), 'bool', 'filter')
            return ('coll', kind)
        if n in ('union', 'inter', 'diff'):
            _arity(c, 2)
            a, b = self.coll(c.args[0], env, n), self.coll(c.args[1], env, n)
            if a != b:
                raise DslError('set_type', f'{n}: {a}, {b}')
            return ('coll', a)
        if n == 'count':
            _arity(c, 1, 2)
            kind = self.coll(c.args[0], env, 'count')
            if len(c.args) == 2:
                self.expect(c.args[1], self.bind(kind, env), 'bool', 'count')
            return 'num'
        if n in ('exists', 'all'):
            _arity(c, 2)
            kind = self.coll(c.args[0], env, n)
            self.expect(c.args[1], self.bind(kind, env), 'bool', n)
            return 'bool'
        if n in ('sum', 'min', 'max'):
            _arity(c, 2)
            kind = self.coll(c.args[0], env, n)
            self.expect(c.args[1], self.bind(kind, env), 'num', n)
            return 'num'
        if n == 'one':
            _arity(c, 2)
            kind = self.coll(c.args[0], env, 'one')
            if kind == 'days':
                raise DslError('type', 'one trên days')
            self.expect(c.args[1], self.bind(kind, env), 'bool', 'one')
            return ('elem', kind)
        if n in ('maximize', 'minimize'):
            _arity(c, 1)
            self.expect(c.args[0], env, 'num', n)
            return 'objective'
        raise DslError('function', n)

    def compare(self, c, env):
        lt, rt = self.infer(c.left, env), self.infer(c.right, env)
        if lt == 'str' and rt != 'str':
            lt = self.coerce(c.left, rt, c.op)
        elif rt == 'str' and lt != 'str':
            rt = self.coerce(c.right, lt, c.op)
        if lt != rt or lt == 'str':
            raise DslError('type', f'so sánh {_tname(lt)} với {_tname(rt)}')
        if c.op in ('<', '<=', '>', '>=') and lt not in ('num', 'time'):
            raise DslError('type', f'phép {c.op} không dùng cho {_tname(lt)}')
        if lt in ('objective',) or isinstance(lt, tuple):
            raise DslError('type', f'không so sánh {_tname(lt)}')
        for side, other in ((c.left, c.right), (c.right, c.left)):
            if isinstance(side, Call) and side.name == 'day_of' and isinstance(other, Const):
                self.day_arg(other, env, 'day_of')
        return 'bool'

    def coerce(self, const, target, op):
        value = const.value
        if target == 'time':
            if not CLOCK.match(value):
                raise DslError('clock', value)
            return 'time'
        if target in _VALUE_SETS:
            if value not in _VALUE_SETS[target] or op not in ('==', '!='):
                raise DslError('value', f'{target}: {value}')
            return target
        if target == 'name':
            if op not in ('==', '!=') or not value.strip():
                raise DslError('type', 'tên chỉ so sánh bằng == hoặc !=')
            return 'name'
        raise DslError('type', f'so sánh chuỗi với {_tname(target)}')

    # --------------------------------------------------------------- program
    def program(self, prog):
        env = {}
        objectives = set()
        self.block(prog.body, env, objectives)
        if self.role == 'preference' and len(objectives) > 1:
            raise DslError('objective', 'mọi return phải cùng maximize hoặc minimize')

    def block(self, body, env, objectives):
        for st in body:
            if isinstance(st, Assign):
                t = self.infer(st.value, env)
                if t == 'objective' or t == 'str':
                    raise DslError('var_type', f'{st.target}: {_tname(t)}')
                if st.target in env and env[st.target] != t:
                    raise DslError('var_type', f'{st.target}: {_tname(env[st.target])}, {_tname(t)}')
                env[st.target] = t
            elif isinstance(st, AugAssign):
                if env.get(st.target) != 'num':
                    raise DslError('var_type', f'{st.target}: cần num')
                self.expect(st.value, env, 'num', st.op + '=')
            elif isinstance(st, For):
                t = self.infer(st.iter, env)
                if not (isinstance(t, tuple) and t[0] == 'coll'):
                    raise DslError('iter', f'for: cần tập hợp, nhận {_tname(t)}')
                inner = dict(env)
                inner[st.target] = 'day' if t[1] == 'days' else ('elem', t[1])
                self.block(st.body, inner, objectives)
                for k, v in inner.items():
                    if k != st.target:
                        env.setdefault(k, v)
            elif isinstance(st, If):
                for test, body in st.branches:
                    if self.infer(test, env) != 'bool':
                        raise DslError('branch', 'điều kiện if phải là bool')
                    self.block(body, env, objectives)
                self.block(st.orelse, env, objectives)
            elif isinstance(st, Return):
                self.root(st.value, env, objectives)

    def root(self, node, env, objectives):
        t = self.infer(node, env)
        if self.role == 'constraint':
            if t != 'bool':
                raise DslError('type', f'ràng buộc phải trả bool, nhận {_tname(t)}')
        else:
            if t != 'objective' or not (isinstance(node, Call) and node.name in ('maximize', 'minimize')):
                raise DslError('objective', 'sở thích phải là maximize(...) hoặc minimize(...)')
            objectives.add(node.name)


def typecheck(node, ctx: TypeContext = TypeContext(), *, role: str = 'constraint'):
    checker = _Checker(ctx, role)
    if isinstance(node, Program):
        checker.program(node)
        return 'bool' if role == 'constraint' else 'objective'
    checker.root(node, {}, set())
    return 'bool' if role == 'constraint' else 'objective'


def check_expr(text: str, ctx: TypeContext = TypeContext(), *, role: str = 'constraint'):
    node = parse_expr(text, role=role)
    typecheck(node, ctx, role=role)
    return node
