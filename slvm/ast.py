"""Abstract syntax tree node definitions."""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import List, Optional, Union


class Expr(ABC):
    pass


class Stmt(ABC):
    pass


@dataclass
class Binary(Expr):
    left: Expr
    operator: object
    right: Expr


@dataclass
class Unary(Expr):
    operator: object
    right: Expr


@dataclass
class Literal(Expr):
    value: object


@dataclass
class Grouping(Expr):
    expression: Expr


@dataclass
class Variable(Expr):
    name: object


@dataclass
class Assign(Expr):
    name: object
    value: Expr


@dataclass
class Logical(Expr):
    left: Expr
    operator: object
    right: Expr


@dataclass
class Call(Expr):
    callee: Expr
    paren: object
    arguments: List[Expr]


@dataclass
class ArrayGet(Expr):
    array: Expr
    index: Expr
    bracket: object


@dataclass
class ArraySet(Expr):
    array: Expr
    index: Expr
    value: Expr
    bracket: object


@dataclass
class ArrayLiteral(Expr):
    elements: List[Expr]
    bracket: object


@dataclass
class GetAttr(Expr):
    object: Expr
    name: object
    dot: object


@dataclass
class Expression(Stmt):
    expression: Expr


@dataclass
class Print(Stmt):
    expression: Expr


@dataclass
class Var(Stmt):
    name: object
    initializer: Optional[Expr]


@dataclass
class Block(Stmt):
    statements: List[Stmt]


@dataclass
class If(Stmt):
    condition: Expr
    then_branch: Stmt
    else_branch: Optional[Stmt]


@dataclass
class While(Stmt):
    condition: Expr
    body: Stmt


@dataclass
class For(Stmt):
    initializer: Optional[Stmt]
    condition: Optional[Expr]
    increment: Optional[Expr]
    body: Stmt


@dataclass
class Function(Stmt):
    name: object
    params: List[object]
    body: List[Stmt]


@dataclass
class Return(Stmt):
    keyword: object
    value: Optional[Expr]


@dataclass
class Import(Stmt):
    module_name: object
    symbols: Optional[List[object]]


@dataclass
class Export(Stmt):
    name: object
    initializer: Optional[Expr]
    declaration: Optional[Stmt] = None


class NodeVisitor:
    def visit(self, node):
        method_name = f"visit_{type(node).__name__}"
        visitor = getattr(self, method_name, self.generic_visit)
        return visitor(node)

    def generic_visit(self, node):
        raise NotImplementedError(f"No visit_{type(node).__name__} method")
