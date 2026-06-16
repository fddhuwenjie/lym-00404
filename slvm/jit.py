"""JIT compiler that translates function AST to Python bytecode for speed."""
from .ast import NodeVisitor, Binary, Unary, Literal, Variable, Assign
from .ast import Logical, Call, Expression, Print, Var, Block, If, While
from .ast import For, Function, Return, Grouping, ArrayLiteral, ArrayGet, ArraySet


class JITCodeGen(NodeVisitor):
    """Generate Python source code from a function AST node."""

    def __init__(self):
        self._indent = 0
        self._lines = []
        self._local_names = set()
        self._func_name = None

    def _emit(self, line):
        self._lines.append("    " * self._indent + line)

    def _is_local(self, name):
        return name in self._local_names

    def compile_function(self, func_node: Function) -> str:
        """Compile a function to Python source code (the body only).

        Returns the indented function body as a string.
        """
        self._indent = 1
        self._lines = []
        self._local_names = set()
        self._func_name = func_node.name.lexeme if func_node.name else None

        for p in func_node.params:
            self._local_names.add(p.lexeme)

        if self._func_name:
            self._local_names.add(self._func_name)

        for stmt in func_node.body:
            self.visit(stmt)

        return "\n".join(self._lines)

    def visit_Literal(self, node):
        value = node.value
        if isinstance(value, str):
            return repr(value)
        elif isinstance(value, bool):
            return "True" if value else "False"
        elif value is None:
            return "None"
        else:
            return str(value)

    def visit_Variable(self, node):
        name = node.name.lexeme
        if self._is_local(name):
            return name
        else:
            return f"_G['{name}']"

    def visit_Grouping(self, node):
        return f"({self.visit(node.expression)})"

    def visit_Binary(self, node):
        left = self.visit(node.left)
        right = self.visit(node.right)
        op = node.operator.lexeme
        op_map = {
            "+": "+",
            "-": "-",
            "*": "*",
            "/": "/",
            "%": "%",
            "==": "==",
            "!=": "!=",
            "<": "<",
            ">": ">",
            "<=": "<=",
            ">=": ">=",
        }
        py_op = op_map.get(op, op)
        return f"({left} {py_op} {right})"

    def visit_Unary(self, node):
        right = self.visit(node.right)
        op = node.operator.lexeme
        if op == "-":
            return f"(-{right})"
        elif op == "!":
            return f"(not _truthy({right}))"
        return right

    def visit_Logical(self, node):
        left = self.visit(node.left)
        right = self.visit(node.right)
        op = node.operator.lexeme
        if op == "and":
            return f"(_truthy({left}) and _truthy({right}))"
        elif op == "or":
            return f"(_truthy({left}) or _truthy({right}))"
        return left

    def visit_Assign(self, node):
        name = node.name.lexeme
        value = self.visit(node.value)
        if self._is_local(name):
            return f"{name} = {value}"
        else:
            return f"_G['{name}'] = {value}"

    def visit_Call(self, node):
        callee = self.visit(node.callee)
        args = [self.visit(arg) for arg in node.arguments]
        args_str = ", ".join(args)
        if (self._func_name and isinstance(node.callee, Variable) and
                node.callee.name.lexeme == self._func_name):
            return f"_self({args_str})"
        return f"_call({callee}, {args_str})"

    def visit_ArrayLiteral(self, node):
        elements = [self.visit(e) for e in node.elements]
        return f"_array([{', '.join(elements)}])"

    def visit_ArrayGet(self, node):
        arr = self.visit(node.array)
        idx = self.visit(node.index)
        return f"_array_get({arr}, {idx})"

    def visit_ArraySet(self, node):
        arr = self.visit(node.array)
        idx = self.visit(node.index)
        value = self.visit(node.value)
        return f"_array_set({arr}, {idx}, {value})"

    def visit_Expression(self, node):
        expr = self.visit(node.expression)
        self._emit(expr)

    def visit_Print(self, node):
        expr = self.visit(node.expression)
        self._emit(f"print(_str({expr}))")

    def visit_Var(self, node):
        name = node.name.lexeme
        self._local_names.add(name)
        if node.initializer:
            value = self.visit(node.initializer)
            self._emit(f"{name} = {value}")
        else:
            self._emit(f"{name} = None")

    def visit_Block(self, node):
        for stmt in node.statements:
            self.visit(stmt)

    def visit_If(self, node):
        cond = self.visit(node.condition)
        self._emit(f"if _truthy({cond}):")
        self._indent += 1
        self.visit(node.then_branch)
        self._indent -= 1
        if node.else_branch:
            self._emit("else:")
            self._indent += 1
            self.visit(node.else_branch)
            self._indent -= 1

    def visit_While(self, node):
        cond = self.visit(node.condition)
        self._emit(f"while _truthy({cond}):")
        self._indent += 1
        self.visit(node.body)
        self._indent -= 1

    def visit_For(self, node):
        if node.initializer:
            self.visit(node.initializer)
        if node.condition:
            cond = self.visit(node.condition)
            self._emit(f"while _truthy({cond}):")
        else:
            self._emit("while True:")
        self._indent += 1
        self.visit(node.body)
        if node.increment:
            incr = self.visit(node.increment)
            self._emit(incr)
        self._indent -= 1

    def visit_Function(self, node):
        name = node.name.lexeme
        self._local_names.add(name)
        self._emit(f"{name} = _make_func('{name}', {len(node.params)})")

    def visit_Return(self, node):
        if node.value:
            value = self.visit(node.value)
            self._emit(f"return {value}")
        else:
            self._emit("return None")


def _has_nested_functions(func_node):
    """Check if a function has nested function definitions."""
    for stmt in func_node.body:
        if _stmt_has_function(stmt):
            return True
    return False


def _stmt_has_function(stmt):
    from .ast import Function, Block, If, While, For, Return, Var, Print, Expression
    if isinstance(stmt, Function):
        return True
    if isinstance(stmt, Block):
        for s in stmt.statements:
            if _stmt_has_function(s):
                return True
    if isinstance(stmt, If):
        if _stmt_has_function(stmt.then_branch):
            return True
        if stmt.else_branch and _stmt_has_function(stmt.else_branch):
            return True
    if isinstance(stmt, While):
        if _stmt_has_function(stmt.body):
            return True
    if isinstance(stmt, For):
        if stmt.initializer and _stmt_has_function(stmt.initializer):
            return True
        if stmt.increment and _stmt_has_function(stmt.increment):
            return True
        if _stmt_has_function(stmt.body):
            return True
    return False


def compile_jit_function(func_ast, vm):
    """Compile a function AST node to a JIT Python function.

    The returned function takes *args and returns the result.
    It uses vm's helpers for function calls, truthiness, etc.
    """
    codegen = JITCodeGen()
    body = codegen.compile_function(func_ast)

    func_name = func_ast.name.lexeme if func_ast.name else "_anon"
    params = [p.lexeme for p in func_ast.params]
    params_str = ", ".join(params)

    indented_body = "\n".join("    " + line for line in body.split("\n"))

    source = f"""
def _jit_{func_name}(_G, _call, _truthy, _array, _array_get, _array_set, _make_func, _str):
    _self = None
    def _impl({params_str}):
{indented_body}
    _self = _impl
    return _impl
"""

    ns = {}
    exec(source, ns)
    maker = ns[f"_jit_{func_name}"]

    jit_func = maker(
        vm.globals,
        vm._jit_call,
        vm._jit_truthy,
        vm._jit_array,
        vm._jit_array_get,
        vm._jit_array_set,
        vm._jit_make_func,
        vm._jit_str,
    )
    return jit_func
