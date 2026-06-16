"""Compiler: from AST to bytecode."""
from .lexer import TokenType
from . import ast
from .bytecode import FunctionProto, Opcode, BytecodeWriter


class CompilerError(Exception):
    pass


class Local:
    def __init__(self, name, depth):
        self.name = name
        self.depth = depth
        self.is_captured = False


class Upvalue:
    def __init__(self, index, is_local):
        self.index = index
        self.is_local = is_local


class FunctionCompiler:
    def __init__(self, name="", enclosing=None):
        self.proto = FunctionProto(name)
        self.locals = []
        self.upvalues = []
        self.scope_depth = 0
        self.enclosing = enclosing
        self._add_local("")  # slot 0 reserved

    def _add_local(self, name):
        local = Local(name, self.scope_depth)
        self.locals.append(local)
        return len(self.locals) - 1

    def begin_scope(self):
        self.scope_depth += 1

    def end_scope(self):
        self.scope_depth -= 1
        while len(self.locals) > 1 and self.locals[-1].depth > self.scope_depth:
            local = self.locals.pop()
            if local.is_captured:
                self.emit_byte(Opcode.CLOSE_UPVALUE)
            else:
                self.emit_byte(Opcode.POP)

    def declare_variable(self, name):
        if self.scope_depth == 0:
            return -1  # global
        for i in range(len(self.locals) - 1, -1, -1):
            local = self.locals[i]
            if local.depth != -1 and local.depth < self.scope_depth:
                break
            if local.name == name:
                raise CompilerError(f"Variable '{name}' already declared in this scope")
        return self._add_local(name)

    def resolve_local(self, name):
        for i in range(len(self.locals) - 1, -1, -1):
            local = self.locals[i]
            if local.name == name:
                if local.depth == -1:
                    raise CompilerError(f"Can't read local variable '{name}' in its own initializer")
                return i
        return -1

    def add_upvalue(self, index, is_local):
        for i, upval in enumerate(self.upvalues):
            if upval.index == index and upval.is_local == is_local:
                return i
        self.upvalues.append(Upvalue(index, is_local))
        self.proto.upvalue_count = len(self.upvalues)
        return len(self.upvalues) - 1

    def resolve_upvalue(self, name):
        if self.enclosing is None:
            return -1
        local_idx = self.enclosing.resolve_local(name)
        if local_idx != -1:
            self.enclosing.locals[local_idx].is_captured = True
            return self.add_upvalue(local_idx, True)
        upval_idx = self.enclosing.resolve_upvalue(name)
        if upval_idx != -1:
            return self.add_upvalue(upval_idx, False)
        return -1

    def emit_byte(self, byte):
        return self.proto.emit_byte(byte)

    def emit_bytes(self, *bytes_):
        return self.proto.emit_bytes(*bytes_)

    def emit_short(self, value):
        return self.proto.emit_short(value)

    def patch_short(self, offset, value):
        self.proto.patch_short(offset, value)

    def add_constant(self, value):
        return self.proto.add_constant(value)

    def emit_jump(self, op):
        self.emit_byte(op)
        return self.emit_short(0)

    def emit_loop(self, loop_start):
        self.emit_byte(Opcode.JMP)
        offset = loop_start - (len(self.proto.bytecode) + 2)
        self.emit_short(offset)

    def identifier_constant(self, name):
        return self.add_constant(name)


class Compiler(ast.NodeVisitor):
    def __init__(self):
        self.current = None
        self.globals = {}

    def compile(self, statements):
        main_func = FunctionCompiler("main")
        self.current = main_func
        for stmt in statements:
            self.visit(stmt)
        self.emit_return()
        return main_func.proto

    @property
    def proto(self):
        return self.current.proto

    def emit_return(self):
        self.current.emit_byte(Opcode.PUSH_CONST)
        self.current.emit_byte(self.current.add_constant(None))
        self.current.emit_byte(Opcode.RET)

    def begin_scope(self):
        self.current.begin_scope()

    def end_scope(self):
        self.current.end_scope()

    # ========== Statement visitors ==========

    def visit_Block(self, node):
        self.begin_scope()
        for stmt in node.statements:
            self.visit(stmt)
        self.end_scope()

    def visit_Var(self, node):
        name = node.name.lexeme
        if self.current.scope_depth == 0:
            if name in self.globals:
                raise CompilerError(f"Variable '{name}' already declared")
            self.globals[name] = True
            self.visit(node.initializer) if node.initializer else self._emit_nil()
            name_idx = self.current.identifier_constant(name)
            self.current.emit_bytes(Opcode.POP_GLOBAL, name_idx)
        else:
            self.current.declare_variable(name)
            self.visit(node.initializer) if node.initializer else self._emit_nil()

    def visit_Function(self, node):
        name = node.name.lexeme
        is_global = self.current.scope_depth == 0

        if is_global:
            if name in self.globals:
                raise CompilerError(f"Variable '{name}' already declared")
            self.globals[name] = True
        else:
            self.current.declare_variable(name)

        func_compiler = FunctionCompiler(name, self.current)
        func_compiler.proto.arity = len(node.params)
        func_compiler.proto.ast_node = node
        prev = self.current
        self.current = func_compiler
        self.current.begin_scope()
        for param in node.params:
            self.current.declare_variable(param.lexeme)
        for stmt in node.body:
            self.visit(stmt)
        self.emit_return()
        self.current.end_scope()
        self.current = prev

        func_idx = self.current.add_constant(func_compiler.proto)
        self.current.emit_bytes(Opcode.MAKE_CLOSURE, func_idx)
        for upval in func_compiler.upvalues:
            self.current.emit_byte(1 if upval.is_local else 0)
            self.current.emit_byte(upval.index)

        if is_global:
            name_idx = self.current.identifier_constant(name)
            self.current.emit_bytes(Opcode.POP_GLOBAL, name_idx)

    def visit_Expression(self, node):
        self.visit(node.expression)
        self.current.emit_byte(Opcode.POP)

    def visit_Print(self, node):
        self.visit(node.expression)
        self.current.emit_byte(Opcode.PRINT)

    def visit_If(self, node):
        self.visit(node.condition)
        else_jump = self.current.emit_jump(Opcode.JMP_IF_FALSE)
        self.visit(node.then_branch)
        end_jump = self.current.emit_jump(Opcode.JMP)
        self.current.patch_short(else_jump, len(self.current.proto.bytecode) - else_jump - 2)
        if node.else_branch:
            self.visit(node.else_branch)
        self.current.patch_short(end_jump, len(self.current.proto.bytecode) - end_jump - 2)

    def visit_While(self, node):
        loop_start = len(self.current.proto.bytecode)
        self.visit(node.condition)
        exit_jump = self.current.emit_jump(Opcode.JMP_IF_FALSE)
        self.visit(node.body)
        self.current.emit_loop(loop_start)
        self.current.patch_short(exit_jump, len(self.current.proto.bytecode) - exit_jump - 2)

    def visit_For(self, node):
        self.begin_scope()
        if node.initializer:
            self.visit(node.initializer)
        loop_start = len(self.current.proto.bytecode)
        if node.condition:
            self.visit(node.condition)
        else:
            self._emit_true()
        exit_jump = self.current.emit_jump(Opcode.JMP_IF_FALSE)
        if node.increment:
            self.visit(node.increment)
            self.current.emit_byte(Opcode.POP)
        body_jump = self.current.emit_jump(Opcode.JMP)
        increment_start = len(self.current.proto.bytecode)
        self.current.patch_short(body_jump, increment_start - body_jump - 2)
        self.visit(node.body)
        self.current.emit_loop(loop_start)
        self.current.patch_short(exit_jump, len(self.current.proto.bytecode) - exit_jump - 2)
        self.end_scope()

    def visit_Return(self, node):
        if node.value:
            self.visit(node.value)
        else:
            self._emit_nil()
        self.current.emit_byte(Opcode.RET)

    def visit_Import(self, node):
        module_name = node.module_name.lexeme
        name_idx = self.current.identifier_constant(module_name)
        self.current.emit_bytes(Opcode.IMPORT_MODULE, name_idx)
        if node.symbols is None:
            global_idx = self.current.identifier_constant(module_name)
            self.globals[module_name] = True
            self.current.emit_bytes(Opcode.POP_GLOBAL, global_idx)
        else:
            for sym in node.symbols:
                sym_name = sym.lexeme
                sym_idx = self.current.identifier_constant(sym_name)
                self.current.emit_bytes(Opcode.IMPORT_SYMBOL, sym_idx)
                global_idx = self.current.identifier_constant(sym_name)
                self.globals[sym_name] = True
                self.current.emit_bytes(Opcode.POP_GLOBAL, global_idx)
            self.current.emit_byte(Opcode.POP)

    def visit_Export(self, node):
        name = node.name.lexeme
        if node.declaration is not None:
            self.visit(node.declaration)
            local_idx = self.current.resolve_local(name)
            if local_idx != -1:
                self.current.emit_bytes(Opcode.PUSH_LOCAL, local_idx)
            elif self.current.resolve_upvalue(name) != -1:
                upval_idx = self.current.resolve_upvalue(name)
                self.current.emit_bytes(Opcode.PUSH_UPVALUE, upval_idx)
            elif name in self.globals:
                name_idx = self.current.identifier_constant(name)
                self.current.emit_bytes(Opcode.PUSH_GLOBAL, name_idx)
            else:
                raise CompilerError(f"Undefined variable '{name}' for export")
        elif node.initializer:
            self.visit(node.initializer)
        else:
            local_idx = self.current.resolve_local(name)
            if local_idx != -1:
                self.current.emit_bytes(Opcode.PUSH_LOCAL, local_idx)
            elif self.current.resolve_upvalue(name) != -1:
                upval_idx = self.current.resolve_upvalue(name)
                self.current.emit_bytes(Opcode.PUSH_UPVALUE, upval_idx)
            elif name in self.globals:
                name_idx = self.current.identifier_constant(name)
                self.current.emit_bytes(Opcode.PUSH_GLOBAL, name_idx)
            else:
                raise CompilerError(f"Undefined variable '{name}' for export")
        self.current.emit_byte(Opcode.DUP)
        name_idx = self.current.identifier_constant(name)
        self.current.emit_bytes(Opcode.EXPORT, name_idx)
        if self.current.scope_depth == 0:
            self.globals[name] = True
            self.current.emit_bytes(Opcode.POP_GLOBAL, name_idx)
        else:
            self.current.declare_variable(name)

    # ========== Expression visitors ==========

    def visit_Literal(self, node):
        if node.value is None:
            self._emit_nil()
        elif isinstance(node.value, bool):
            idx = self.current.add_constant(node.value)
            self.current.emit_bytes(Opcode.PUSH_CONST, idx)
        else:
            idx = self.current.add_constant(node.value)
            self.current.emit_bytes(Opcode.PUSH_CONST, idx)

    def visit_Grouping(self, node):
        self.visit(node.expression)

    def visit_Unary(self, node):
        self.visit(node.right)
        op_type = node.operator.type
        if op_type == TokenType.MINUS:
            self.current.emit_byte(Opcode.NEG)
        elif op_type == TokenType.BANG:
            self.current.emit_byte(Opcode.NOT)

    def visit_Binary(self, node):
        self.visit(node.left)
        self.visit(node.right)
        op_type = node.operator.type
        op_map = {
            TokenType.PLUS: Opcode.ADD,
            TokenType.MINUS: Opcode.SUB,
            TokenType.STAR: Opcode.MUL,
            TokenType.SLASH: Opcode.DIV,
            TokenType.PERCENT: Opcode.MOD,
            TokenType.EQUAL_EQUAL: Opcode.CMP_EQ,
            TokenType.BANG_EQUAL: Opcode.CMP_NE,
            TokenType.LESS: Opcode.CMP_LT,
            TokenType.GREATER: Opcode.CMP_GT,
            TokenType.LESS_EQUAL: Opcode.CMP_LE,
            TokenType.GREATER_EQUAL: Opcode.CMP_GE,
        }
        if op_type in op_map:
            self.current.emit_byte(op_map[op_type])

    def visit_Logical(self, node):
        self.visit(node.left)
        self.visit(node.right)
        op_type = node.operator.type
        if op_type == TokenType.AND:
            self.current.emit_byte(Opcode.AND)
        elif op_type == TokenType.OR:
            self.current.emit_byte(Opcode.OR)

    def visit_Variable(self, node):
        name = node.name.lexeme
        local_idx = self.current.resolve_local(name)
        if local_idx != -1:
            self.current.emit_bytes(Opcode.PUSH_LOCAL, local_idx)
            return
        upval_idx = self.current.resolve_upvalue(name)
        if upval_idx != -1:
            self.current.emit_bytes(Opcode.PUSH_UPVALUE, upval_idx)
            return
        if name in self.globals:
            name_idx = self.current.identifier_constant(name)
            self.current.emit_bytes(Opcode.PUSH_GLOBAL, name_idx)
        else:
            raise CompilerError(f"Undefined variable '{name}'")

    def visit_Assign(self, node):
        name = node.name.lexeme
        self.visit(node.value)
        self.current.emit_byte(Opcode.DUP)
        local_idx = self.current.resolve_local(name)
        if local_idx != -1:
            self.current.emit_bytes(Opcode.POP_LOCAL, local_idx)
            return
        upval_idx = self.current.resolve_upvalue(name)
        if upval_idx != -1:
            self.current.emit_bytes(Opcode.POP_UPVALUE, upval_idx)
            return
        if name in self.globals:
            name_idx = self.current.identifier_constant(name)
            self.current.emit_bytes(Opcode.POP_GLOBAL, name_idx)
        else:
            raise CompilerError(f"Undefined variable '{name}'")

    def visit_Call(self, node):
        self.visit(node.callee)
        for arg in node.arguments:
            self.visit(arg)
        arg_count = len(node.arguments)
        self.current.emit_bytes(Opcode.CALL, arg_count)

    def visit_ArrayLiteral(self, node):
        for elem in node.elements:
            self.visit(elem)
        self.current.emit_bytes(Opcode.NEW_ARRAY, len(node.elements))

    def visit_ArrayGet(self, node):
        self.visit(node.array)
        self.visit(node.index)
        self.current.emit_byte(Opcode.ARRAY_GET)

    def visit_ArraySet(self, node):
        self.visit(node.array)
        self.visit(node.index)
        self.visit(node.value)
        self.current.emit_byte(Opcode.ARRAY_SET)

    def visit_GetAttr(self, node):
        self.visit(node.object)
        attr_name = node.name.lexeme
        name_idx = self.current.identifier_constant(attr_name)
        self.current.emit_bytes(Opcode.GET_ATTR, name_idx)

    # ========== Helpers ==========

    def _emit_nil(self):
        idx = self.current.add_constant(None)
        self.current.emit_bytes(Opcode.PUSH_CONST, idx)

    def _emit_true(self):
        idx = self.current.add_constant(True)
        self.current.emit_bytes(Opcode.PUSH_CONST, idx)


def compile_source(source):
    from .lexer import Lexer
    from .parser import Parser
    lexer = Lexer(source)
    tokens = lexer.scan_tokens()
    parser = Parser(tokens)
    statements = parser.parse()
    compiler = Compiler()
    return compiler.compile(statements)
