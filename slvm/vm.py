"""Stack-based virtual machine with GC and closures."""
import gc
from .bytecode import Opcode, FunctionProto, BytecodeReader


class VMError(Exception):
    pass


class RuntimeError(VMError):
    pass


VALUE_NIL = None
VALUE_TRUE = True
VALUE_FALSE = False


class GCObject:
    """Base class for garbage-collected objects."""
    __slots__ = ('_id', '_refcount', '_marked')
    _next_id = 0

    def __init__(self):
        self._id = GCObject._next_id
        GCObject._next_id += 1
        self._refcount = 0
        self._marked = False

    def inc_ref(self):
        self._refcount += 1

    def dec_ref(self):
        self._refcount -= 1
        if self._refcount == 0:
            self._finalize()
            return True
        return False

    def _finalize(self):
        pass

    @property
    def refcount(self):
        return self._refcount


class ObjString(GCObject):
    __slots__ = ('value',)

    def __init__(self, value):
        super().__init__()
        self.value = value

    def __repr__(self):
        return f'"{self.value}"'

    def __eq__(self, other):
        if isinstance(other, ObjString):
            return self.value == other.value
        return False

    def __hash__(self):
        return hash(self.value)


class ObjArray(GCObject):
    __slots__ = ('elements',)

    def __init__(self, elements=None):
        super().__init__()
        self.elements = elements or []

    def _finalize(self):
        for elem in self.elements:
            if isinstance(elem, GCObject):
                elem.dec_ref()
        self.elements = []

    def get_referenced_objects(self):
        objs = []
        for elem in self.elements:
            if isinstance(elem, GCObject):
                objs.append(elem)
        return objs


class ObjClosure(GCObject):
    __slots__ = ('func', 'upvalues', 'jit_func', '_call_count', '_jit_tried')

    def __init__(self, func):
        super().__init__()
        self.func = func
        self.upvalues = []
        self.jit_func = None
        self._call_count = 0
        self._jit_tried = False

    def _finalize(self):
        for upval in self.upvalues:
            if upval:
                upval.dec_ref()
        self.upvalues = []

    def get_referenced_objects(self):
        objs = []
        for upval in self.upvalues:
            if upval:
                objs.append(upval)
        return objs


class ObjUpvalue(GCObject):
    __slots__ = ('location', 'closed', 'closed_value', 'next')

    def __init__(self, slot_index):
        super().__init__()
        self.location = slot_index
        self.closed = False
        self.closed_value = None
        self.next = None

    def _finalize(self):
        if self.closed and isinstance(self.closed_value, GCObject):
            self.closed_value.dec_ref()

    def get_referenced_objects(self):
        if self.closed and isinstance(self.closed_value, GCObject):
            return [self.closed_value]
        return []


class CallFrame:
    __slots__ = ('closure', 'func', 'ip', 'fp')

    def __init__(self, closure, fp=0):
        self.closure = closure
        self.func = closure.func
        self.ip = 0
        self.fp = fp


def is_truthy(value):
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, ObjString):
        return len(value.value) > 0
    return True


class VM:
    def __init__(self):
        self.stack = []
        self.frames = []
        self.globals = {}
        self.objects = set()
        self.open_upvalues = None
        self.gc_threshold = 100
        self.bytes_allocated = 0
        self.next_gc = self.gc_threshold

    # ========== Stack operations ==========

    def push(self, value):
        self._gc_check()
        if isinstance(value, GCObject):
            value.inc_ref()
        self.stack.append(value)

    def pop(self):
        value = self.stack.pop()
        if isinstance(value, GCObject):
            value.dec_ref()
        return value

    def peek(self, distance=0):
        return self.stack[-1 - distance]

    def _gc_check(self):
        self.bytes_allocated += 1
        if self.bytes_allocated > self.next_gc:
            self.collect_garbage()

    # ========== Upvalue management ==========

    def _capture_upvalue(self, local_index):
        prev_upval = None
        upval = self.open_upvalues
        while upval is not None and upval.location > local_index:
            prev_upval = upval
            upval = upval.next

        if upval is not None and upval.location == local_index:
            return upval

        created_upval = ObjUpvalue(local_index)
        self._track_object(created_upval)
        created_upval.next = upval

        if prev_upval is None:
            self.open_upvalues = created_upval
        else:
            prev_upval.next = created_upval

        return created_upval

    def _close_upvalues(self, last_index):
        while self.open_upvalues is not None and self.open_upvalues.location >= last_index:
            upval = self.open_upvalues
            upval.closed = True
            upval.closed_value = self.stack[upval.location]
            if isinstance(upval.closed_value, GCObject):
                upval.closed_value.inc_ref()
            self.open_upvalues = upval.next

    def _get_upvalue(self, upval):
        if upval.closed:
            return upval.closed_value
        return self.stack[upval.location]

    def _set_upvalue(self, upval, value):
        if upval.closed:
            if isinstance(upval.closed_value, GCObject):
                upval.closed_value.dec_ref()
            upval.closed_value = value
            if isinstance(value, GCObject):
                value.inc_ref()
        else:
            if isinstance(self.stack[upval.location], GCObject):
                self.stack[upval.location].dec_ref()
            self.stack[upval.location] = value
            if isinstance(value, GCObject):
                value.inc_ref()

    # ========== Object tracking ==========

    def _track_object(self, obj):
        self.objects.add(obj)
        obj.inc_ref()

    def _untrack_object(self, obj):
        self.objects.discard(obj)

    # ========== Garbage collection ==========

    def collect_garbage(self):
        self._mark_roots()
        self._trace_references()
        self._sweep()
        self.next_gc = max(self.bytes_allocated * 2, self.gc_threshold)

    def _mark_roots(self):
        for value in self.stack:
            if isinstance(value, GCObject):
                self._mark_object(value)
        for _, value in self.globals.items():
            if isinstance(value, GCObject):
                self._mark_object(value)
        for frame in self.frames:
            if isinstance(frame.closure, GCObject):
                self._mark_object(frame.closure)
        upval = self.open_upvalues
        while upval is not None:
            self._mark_object(upval)
            upval = upval.next

    def _mark_object(self, obj):
        if obj is None or obj._marked:
            return
        obj._marked = True
        if hasattr(obj, 'get_referenced_objects'):
            for ref in obj.get_referenced_objects():
                self._mark_object(ref)

    def _trace_references(self):
        pass

    def _sweep(self):
        to_remove = []
        for obj in self.objects:
            if not obj._marked:
                to_remove.append(obj)
            else:
                obj._marked = False
        for obj in to_remove:
            self._untrack_object(obj)
            obj._refcount = 0
            obj._finalize()

    # ========== Execution ==========

    def run(self, main_func: FunctionProto):
        main_closure = ObjClosure(main_func)
        self._track_object(main_closure)
        frame = CallFrame(main_closure, 0)
        self.frames.append(frame)
        self.push(main_closure)
        result = None
        try:
            self._run()
        except RuntimeError as e:
            print(f"Runtime error: {e}")
            return None
        if self.stack:
            result = self.peek()
        return result

    def _run(self):
        stack = self.stack
        frames = self.frames
        globals_ = self.globals

        frame = frames[-1]
        ip = frame.ip
        fp = frame.fp
        bytecode = frame.func.bytecode
        constants = frame.func.constants
        closure = frame.closure

        def reload_frame():
            nonlocal frame, ip, fp, bytecode, constants, closure
            frame = frames[-1]
            ip = frame.ip
            fp = frame.fp
            bytecode = frame.func.bytecode
            constants = frame.func.constants
            closure = frame.closure

        def sync_frame():
            frame.ip = ip
            frame.fp = fp

        def push_val(value):
            if isinstance(value, GCObject):
                value.inc_ref()
            stack.append(value)

        def pop_val():
            value = stack.pop()
            if isinstance(value, GCObject):
                value.dec_ref()
            return value

        while True:
            instruction = bytecode[ip]
            ip += 1

            if instruction == Opcode.PUSH_LOCAL:
                slot = bytecode[ip]
                ip += 1
                value = stack[fp + slot]
                push_val(value)

            elif instruction == Opcode.PUSH_CONST:
                const_idx = bytecode[ip]
                ip += 1
                const = constants[const_idx]
                if isinstance(const, str):
                    obj = ObjString(const)
                    self._track_object(obj)
                    push_val(obj)
                else:
                    push_val(const)

            elif instruction == Opcode.CALL:
                arg_count = bytecode[ip]
                ip += 1
                callee = stack[-1 - arg_count]
                if not isinstance(callee, ObjClosure):
                    raise RuntimeError("Can only call functions.")
                if callee.jit_func is not None or self._jit_compile(callee):
                    args = []
                    for i in range(arg_count):
                        args.append(stack[-arg_count + i])
                    result = callee.jit_func(*args)
                    for _ in range(arg_count + 1):
                        pop_val()
                    push_val(result)
                    continue
                sync_frame()
                func = callee.func
                if arg_count != func.arity:
                    raise RuntimeError(f"Expected {func.arity} arguments but got {arg_count}.")
                new_fp = len(stack) - arg_count - 1
                new_frame = CallFrame(callee, new_fp)
                frames.append(new_frame)
                reload_frame()

            elif instruction == Opcode.RET:
                result = pop_val()
                closure_obj = stack[fp]
                self._close_upvalues(fp)
                frames.pop()
                del stack[fp:]
                if not frames:
                    push_val(result)
                    return
                push_val(result)
                reload_frame()

            elif instruction == Opcode.SUB:
                b = pop_val()
                a = pop_val()
                push_val(a - b)

            elif instruction == Opcode.CMP_LT:
                b = pop_val()
                a = pop_val()
                push_val(a < b)

            elif instruction == Opcode.JMP_IF_FALSE:
                offset = int.from_bytes(bytecode[ip:ip + 2],
                                        byteorder="little", signed=True)
                ip += 2
                condition = pop_val()
                if condition is False or condition is None or condition == 0:
                    ip += offset
                elif isinstance(condition, (int, float)):
                    pass
                elif isinstance(condition, ObjString):
                    pass
                else:
                    if not is_truthy(condition):
                        ip += offset

            elif instruction == Opcode.ADD:
                b = pop_val()
                a = pop_val()
                if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                    push_val(a + b)
                elif isinstance(a, ObjString) and isinstance(b, ObjString):
                    obj = ObjString(a.value + b.value)
                    self._track_object(obj)
                    push_val(obj)
                else:
                    raise RuntimeError("Operands must be numbers or strings.")

            elif instruction == Opcode.POP:
                pop_val()

            elif instruction == Opcode.DUP:
                value = stack[-1]
                push_val(value)

            elif instruction == Opcode.POP_LOCAL:
                slot = bytecode[ip]
                ip += 1
                value = pop_val()
                target_idx = fp + slot
                old = stack[target_idx]
                if isinstance(old, GCObject):
                    old.dec_ref()
                stack[target_idx] = value
                if isinstance(value, GCObject):
                    value.inc_ref()

            elif instruction == Opcode.PUSH_GLOBAL:
                name_idx = bytecode[ip]
                ip += 1
                name = constants[name_idx]
                if name not in globals_:
                    raise RuntimeError(f"Undefined variable '{name}'")
                value = globals_[name]
                push_val(value)

            elif instruction == Opcode.POP_GLOBAL:
                name_idx = bytecode[ip]
                ip += 1
                name = constants[name_idx]
                value = pop_val()
                if name in globals_:
                    old = globals_[name]
                    if isinstance(old, GCObject):
                        old.dec_ref()
                globals_[name] = value
                if isinstance(value, GCObject):
                    value.inc_ref()

            elif instruction == Opcode.PUSH_UPVALUE:
                upval_idx = bytecode[ip]
                ip += 1
                upval = closure.upvalues[upval_idx]
                if upval.closed:
                    value = upval.closed_value
                else:
                    value = stack[upval.location]
                push_val(value)

            elif instruction == Opcode.POP_UPVALUE:
                upval_idx = bytecode[ip]
                ip += 1
                value = pop_val()
                upval = closure.upvalues[upval_idx]
                if upval.closed:
                    if isinstance(upval.closed_value, GCObject):
                        upval.closed_value.dec_ref()
                    upval.closed_value = value
                    if isinstance(value, GCObject):
                        value.inc_ref()
                else:
                    if isinstance(stack[upval.location], GCObject):
                        stack[upval.location].dec_ref()
                    stack[upval.location] = value
                    if isinstance(value, GCObject):
                        value.inc_ref()

            elif instruction == Opcode.MUL:
                b = pop_val()
                a = pop_val()
                if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                    push_val(a * b)
                else:
                    raise RuntimeError("Operands must be numbers.")

            elif instruction == Opcode.DIV:
                b = pop_val()
                a = pop_val()
                if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                    if b == 0:
                        raise RuntimeError("Division by zero.")
                    push_val(a / b)
                else:
                    raise RuntimeError("Operands must be numbers.")

            elif instruction == Opcode.MOD:
                b = pop_val()
                a = pop_val()
                if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                    if b == 0:
                        raise RuntimeError("Modulo by zero.")
                    push_val(a % b)
                else:
                    raise RuntimeError("Operands must be numbers.")

            elif instruction == Opcode.NEG:
                value = pop_val()
                if isinstance(value, (int, float)):
                    push_val(-value)
                else:
                    raise RuntimeError("Operand must be a number.")

            elif instruction == Opcode.CMP_EQ:
                b = pop_val()
                a = pop_val()
                push_val(a == b)

            elif instruction == Opcode.CMP_NE:
                b = pop_val()
                a = pop_val()
                push_val(a != b)

            elif instruction == Opcode.CMP_GT:
                b = pop_val()
                a = pop_val()
                if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                    push_val(a > b)
                else:
                    raise RuntimeError("Operands must be numbers.")

            elif instruction == Opcode.CMP_LE:
                b = pop_val()
                a = pop_val()
                if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                    push_val(a <= b)
                else:
                    raise RuntimeError("Operands must be numbers.")

            elif instruction == Opcode.CMP_GE:
                b = pop_val()
                a = pop_val()
                if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                    push_val(a >= b)
                else:
                    raise RuntimeError("Operands must be numbers.")

            elif instruction == Opcode.NOT:
                value = pop_val()
                push_val(not is_truthy(value))

            elif instruction == Opcode.AND:
                b = pop_val()
                a = pop_val()
                push_val(is_truthy(a) and is_truthy(b))

            elif instruction == Opcode.OR:
                b = pop_val()
                a = pop_val()
                push_val(is_truthy(a) or is_truthy(b))

            elif instruction == Opcode.JMP:
                offset = int.from_bytes(bytecode[ip:ip + 2],
                                        byteorder="little", signed=True)
                ip += 2
                ip += offset

            elif instruction == Opcode.MAKE_CLOSURE:
                func_idx = bytecode[ip]
                ip += 1
                func_proto = constants[func_idx]
                new_closure = ObjClosure(func_proto)
                self._track_object(new_closure)
                for i in range(func_proto.upvalue_count):
                    is_local = bytecode[ip]
                    ip += 1
                    index = bytecode[ip]
                    ip += 1
                    if is_local:
                        local_idx = index
                        upval = self._capture_upvalue(fp + local_idx)
                        new_closure.upvalues.append(upval)
                        upval.inc_ref()
                    else:
                        upval = closure.upvalues[index]
                        new_closure.upvalues.append(upval)
                        upval.inc_ref()
                push_val(new_closure)

            elif instruction == Opcode.CLOSE_UPVALUE:
                last_index = len(stack) - 1
                self._close_upvalues(last_index)

            elif instruction == Opcode.NEW_ARRAY:
                count = bytecode[ip]
                ip += 1
                elements = []
                for _ in range(count):
                    elements.append(pop_val())
                elements.reverse()
                arr = ObjArray(elements)
                self._track_object(arr)
                push_val(arr)

            elif instruction == Opcode.ARRAY_GET:
                index = pop_val()
                arr = pop_val()
                if not isinstance(arr, ObjArray):
                    raise RuntimeError("Can only index arrays.")
                if not isinstance(index, (int, float)):
                    raise RuntimeError("Array index must be a number.")
                idx = int(index)
                if idx < 0 or idx >= len(arr.elements):
                    raise RuntimeError(f"Array index out of bounds: {idx}")
                push_val(arr.elements[idx])

            elif instruction == Opcode.ARRAY_SET:
                value = pop_val()
                index = pop_val()
                arr = pop_val()
                if not isinstance(arr, ObjArray):
                    raise RuntimeError("Can only index arrays.")
                if not isinstance(index, (int, float)):
                    raise RuntimeError("Array index must be a number.")
                idx = int(index)
                if idx < 0 or idx >= len(arr.elements):
                    raise RuntimeError(f"Array index out of bounds: {idx}")
                old = arr.elements[idx]
                if isinstance(old, GCObject):
                    old.dec_ref()
                arr.elements[idx] = value
                if isinstance(value, GCObject):
                    value.inc_ref()
                push_val(value)

            elif instruction == Opcode.PRINT:
                value = pop_val()
                print(self._value_to_str(value))

            elif instruction == Opcode.NOP:
                pass

            else:
                raise RuntimeError(f"Unknown opcode: {instruction}")

    def _call(self, closure, arg_count):
        func = closure.func
        if arg_count != func.arity:
            raise RuntimeError(f"Expected {func.arity} arguments but got {arg_count}.")
        fp = len(self.stack) - arg_count - 1
        frame = CallFrame(closure, fp)
        self.frames.append(frame)

    def _binary_op(self, op, a, b):
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            if op == Opcode.ADD:
                self.push(a + b)
            elif op == Opcode.SUB:
                self.push(a - b)
            elif op == Opcode.MUL:
                self.push(a * b)
            elif op == Opcode.DIV:
                if b == 0:
                    raise RuntimeError("Division by zero.")
                self.push(a / b)
            elif op == Opcode.MOD:
                if b == 0:
                    raise RuntimeError("Modulo by zero.")
                self.push(a % b)
            return

        if op == Opcode.ADD and isinstance(a, ObjString) and isinstance(b, ObjString):
            result = ObjString(a.value + b.value)
            self._track_object(result)
            self.push(result)
            return

        raise RuntimeError("Operands must be numbers.")

    def _compare_op(self, op, a, b):
        if op == Opcode.CMP_EQ:
            self.push(a == b)
        elif op == Opcode.CMP_NE:
            self.push(a != b)
        elif op == Opcode.CMP_LT:
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                self.push(a < b)
            else:
                raise RuntimeError("Operands must be numbers.")
        elif op == Opcode.CMP_GT:
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                self.push(a > b)
            else:
                raise RuntimeError("Operands must be numbers.")
        elif op == Opcode.CMP_LE:
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                self.push(a <= b)
            else:
                raise RuntimeError("Operands must be numbers.")
        elif op == Opcode.CMP_GE:
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                self.push(a >= b)
            else:
                raise RuntimeError("Operands must be numbers.")

    def _value_to_str(self, value):
        if value is None:
            return "nil"
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, (int, float)):
            if value == int(value):
                return str(int(value))
            return str(value)
        if isinstance(value, ObjString):
            return value.value
        if isinstance(value, ObjArray):
            return f"[{', '.join(self._value_to_str(e) for e in value.elements)}]"
        if isinstance(value, ObjClosure):
            return f"<fn {value.func.name}>"
        return str(value)

    # ========== JIT Compiler ==========

    def _jit_truthy(self, value):
        if value is None:
            return False
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return value != 0
        if isinstance(value, ObjString):
            return len(value.value) > 0
        return True

    def _jit_call(self, callee, *args):
        if not isinstance(callee, ObjClosure):
            raise RuntimeError("Can only call functions.")
        if callee.jit_func is None:
            if not self._jit_compile(callee):
                raise RuntimeError(
                    f"Cannot JIT call function '{callee.func.name}': "
                    f"not JIT compiled and no AST available.")
        return callee.jit_func(*args)

    def _jit_array(self, elements):
        arr = ObjArray(elements[:])
        self._track_object(arr)
        return arr

    def _jit_array_get(self, arr, index):
        if not isinstance(arr, ObjArray):
            raise RuntimeError("Can only index arrays.")
        if not isinstance(index, (int, float)):
            raise RuntimeError("Array index must be a number.")
        idx = int(index)
        if idx < 0 or idx >= len(arr.elements):
            raise RuntimeError(f"Array index out of bounds: {idx}")
        return arr.elements[idx]

    def _jit_array_set(self, arr, index, value):
        if not isinstance(arr, ObjArray):
            raise RuntimeError("Can only index arrays.")
        if not isinstance(index, (int, float)):
            raise RuntimeError("Array index must be a number.")
        idx = int(index)
        if idx < 0 or idx >= len(arr.elements):
            raise RuntimeError(f"Array index out of bounds: {idx}")
        old = arr.elements[idx]
        if isinstance(old, GCObject):
            old.dec_ref()
        arr.elements[idx] = value
        if isinstance(value, GCObject):
            value.inc_ref()
        return value

    def _jit_str(self, value):
        return self._value_to_str(value)

    def _jit_make_func(self, name, arity):
        raise RuntimeError("Nested function definitions in JIT code not supported.")

    def _jit_compile(self, closure):
        """Try to JIT compile a closure. Returns True if successful."""
        if closure.jit_func is not None:
            return True
        if closure._jit_tried:
            return False
        closure._jit_tried = True
        if closure.func.ast_node is None:
            return False
        if closure.func.upvalue_count > 0:
            return False
        try:
            from .jit import compile_jit_function, _has_nested_functions
            if _has_nested_functions(closure.func.ast_node):
                return False
            jit_func = compile_jit_function(closure.func.ast_node, self)
            closure.jit_func = jit_func
            return True
        except Exception:
            return False


def run_bytecode(data: bytes):
    reader = BytecodeReader(data)
    main_func = reader.read_program()
    vm = VM()
    return vm.run(main_func)
