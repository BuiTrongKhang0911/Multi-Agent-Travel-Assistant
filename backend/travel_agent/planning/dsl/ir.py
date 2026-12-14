"""Immutable IR of Constraint_DSL (expression form and program form)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Union


@dataclass(frozen=True)
class Call:
    name: str
    args: tuple


@dataclass(frozen=True)
class Cmp:
    op: Literal['==', '!=', '<', '<=', '>', '>=']
    left: object
    right: object


@dataclass(frozen=True)
class BoolOp:
    op: Literal['and', 'or']
    values: tuple  # >= 2 values, no child with the same op (flattened)


@dataclass(frozen=True)
class Not:
    operand: object


@dataclass(frozen=True)
class Neg:
    operand: object


@dataclass(frozen=True)
class BinOp:
    op: Literal['+', '-', '*', '/']
    left: object
    right: object


@dataclass(frozen=True)
class IfExpr:
    test: object
    body: object
    orelse: object


@dataclass(frozen=True)
class Name:
    id: str


@dataclass(frozen=True, eq=False)
class Const:
    value: object  # bool | int | float | str

    def __eq__(self, other):
        return (isinstance(other, Const) and type(self.value) is type(other.value)
                and self.value == other.value)

    def __hash__(self):
        return hash((type(self.value).__name__, self.value))


Node = Union[Call, Cmp, BoolOp, Not, Neg, BinOp, IfExpr, Name, Const]


@dataclass(frozen=True)
class Assign:
    target: str
    value: object


@dataclass(frozen=True)
class AugAssign:
    target: str
    op: Literal['+', '-', '*', '/']
    value: object


@dataclass(frozen=True)
class For:
    target: str
    iter: object
    body: tuple


@dataclass(frozen=True)
class If:
    branches: tuple  # ((test, body), ...) for if and elif
    orelse: tuple    # never exactly one If (flattened into elif)


@dataclass(frozen=True)
class Return:
    value: object


@dataclass(frozen=True)
class Program:
    body: tuple  # last statement is Return; never exactly one Return


Stmt = Union[Assign, AugAssign, For, If, Return]


def walk(node):
    """Yield every IR node (expressions and statements) depth first."""
    yield node
    if isinstance(node, Call):
        for a in node.args:
            yield from walk(a)
    elif isinstance(node, Cmp):
        yield from walk(node.left)
        yield from walk(node.right)
    elif isinstance(node, BoolOp):
        for v in node.values:
            yield from walk(v)
    elif isinstance(node, (Not, Neg)):
        yield from walk(node.operand)
    elif isinstance(node, BinOp):
        yield from walk(node.left)
        yield from walk(node.right)
    elif isinstance(node, IfExpr):
        yield from walk(node.test)
        yield from walk(node.body)
        yield from walk(node.orelse)
    elif isinstance(node, (Assign, AugAssign, Return)):
        yield from walk(node.value)
    elif isinstance(node, For):
        yield from walk(node.iter)
        for s in node.body:
            yield from walk(s)
    elif isinstance(node, If):
        for test, body in node.branches:
            yield from walk(test)
            for s in body:
                yield from walk(s)
        for s in node.orelse:
            yield from walk(s)
    elif isinstance(node, Program):
        for s in node.body:
            yield from walk(s)


def depth(node):
    """Expression depth (statements are not counted here)."""
    if isinstance(node, Call):
        return 1 + max((depth(a) for a in node.args), default=0)
    if isinstance(node, (Cmp, BinOp)):
        return 1 + max(depth(node.left), depth(node.right))
    if isinstance(node, BoolOp):
        return 1 + max(depth(v) for v in node.values)
    if isinstance(node, (Not, Neg)):
        return 1 + depth(node.operand)
    if isinstance(node, IfExpr):
        return 1 + max(depth(node.test), depth(node.body), depth(node.orelse))
    return 1
