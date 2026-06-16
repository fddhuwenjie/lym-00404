"""Bytecode instruction definitions and binary format."""
import struct
from enum import IntEnum, auto


class Opcode(IntEnum):
    NOP = 0x00
    PUSH_CONST = 0x01
    PUSH_LOCAL = 0x02
    POP_LOCAL = 0x03
    PUSH_GLOBAL = 0x04
    POP_GLOBAL = 0x05
    PUSH_UPVALUE = 0x06
    POP_UPVALUE = 0x07
    POP = 0x08
    DUP = 0x09
    ADD = 0x10
    SUB = 0x11
    MUL = 0x12
    DIV = 0x13
    MOD = 0x15
    NEG = 0x14
    CMP_EQ = 0x20
    CMP_NE = 0x21
    CMP_LT = 0x22
    CMP_GT = 0x23
    CMP_LE = 0x24
    CMP_GE = 0x25
    NOT = 0x26
    AND = 0x27
    OR = 0x28
    JMP = 0x30
    JMP_IF_FALSE = 0x31
    CALL = 0x40
    RET = 0x41
    MAKE_CLOSURE = 0x42
    CLOSE_UPVALUE = 0x43
    NEW_ARRAY = 0x50
    ARRAY_GET = 0x51
    ARRAY_SET = 0x52
    IMPORT_MODULE = 0x70
    IMPORT_SYMBOL = 0x71
    EXPORT = 0x72
    GET_ATTR = 0x73
    PRINT = 0x60


MAGIC = b"SLVM"
VERSION = 1


class ConstType(IntEnum):
    NUMBER = 0
    STRING = 1
    FUNCTION = 2
    NIL = 3


def encode_signed(value, size=2):
    return value.to_bytes(size, byteorder="little", signed=True)


def decode_signed(data, size=2):
    return int.from_bytes(data[:size], byteorder="little", signed=True)


def encode_unsigned(value, size=2):
    return value.to_bytes(size, byteorder="little", signed=False)


def decode_unsigned(data, size=2):
    return int.from_bytes(data[:size], byteorder="little", signed=False)


class FunctionProto:
    def __init__(self, name="", arity=0, upvalue_count=0):
        self.name = name
        self.arity = arity
        self.upvalue_count = upvalue_count
        self.bytecode = bytearray()
        self.constants = []
        self.ast_node = None

    def emit_byte(self, byte):
        self.bytecode.append(byte)
        return len(self.bytecode) - 1

    def emit_bytes(self, *bytes_):
        start = len(self.bytecode)
        for b in bytes_:
            self.bytecode.append(b)
        return start

    def emit_short(self, value):
        data = encode_signed(value, 2)
        self.bytecode.extend(data)
        return len(self.bytecode) - 2

    def patch_short(self, offset, value):
        data = encode_signed(value, 2)
        self.bytecode[offset:offset + 2] = data

    def add_constant(self, value):
        if value in self.constants:
            return self.constants.index(value)
        self.constants.append(value)
        return len(self.constants) - 1


class BytecodeWriter:
    def __init__(self):
        self.main_function = None

    def write(self, main_func: FunctionProto) -> bytes:
        self.main_function = main_func
        result = bytearray()
        result.extend(MAGIC)
        result.extend(encode_unsigned(VERSION, 2))
        func_bytes = self._serialize_function(main_func)
        result.extend(encode_unsigned(len(func_bytes), 4))
        result.extend(func_bytes)
        return bytes(result)

    def _serialize_function(self, func: FunctionProto) -> bytes:
        result = bytearray()
        name_bytes = func.name.encode("utf-8")
        result.extend(encode_unsigned(len(name_bytes), 2))
        result.extend(name_bytes)
        result.extend(encode_unsigned(func.arity, 1))
        result.extend(encode_unsigned(func.upvalue_count, 1))

        result.extend(encode_unsigned(len(func.constants), 2))
        for const in func.constants:
            if const is None:
                result.append(ConstType.NIL)
            elif isinstance(const, (int, float)):
                result.append(ConstType.NUMBER)
                result.extend(struct.pack("<d", float(const)))
            elif isinstance(const, str):
                result.append(ConstType.STRING)
                s = const.encode("utf-8")
                result.extend(encode_unsigned(len(s), 2))
                result.extend(s)
            elif isinstance(const, FunctionProto):
                result.append(ConstType.FUNCTION)
                fb = self._serialize_function(const)
                result.extend(encode_unsigned(len(fb), 4))
                result.extend(fb)
            else:
                raise ValueError(f"Unknown constant type: {type(const)}")

        result.extend(encode_unsigned(len(func.bytecode), 4))
        result.extend(func.bytecode)
        return bytes(result)


class BytecodeReader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def read_byte(self):
        b = self.data[self.pos]
        self.pos += 1
        return b

    def read_bytes(self, n):
        result = self.data[self.pos:self.pos + n]
        self.pos += n
        return result

    def read_unsigned(self, size=2):
        return decode_unsigned(self.read_bytes(size), size)

    def read_signed(self, size=2):
        return decode_signed(self.read_bytes(size), size)

    def verify(self):
        magic = self.read_bytes(4)
        if magic != MAGIC:
            raise ValueError(f"Invalid magic: {magic}")
        version = self.read_unsigned(2)
        if version != VERSION:
            raise ValueError(f"Unsupported version: {version}")

    def read_program(self) -> FunctionProto:
        self.verify()
        code_size = self.read_unsigned(4)
        end_pos = self.pos + code_size
        func = self._read_function()
        self.pos = end_pos
        return func

    def _read_function(self) -> FunctionProto:
        name_len = self.read_unsigned(2)
        name = self.read_bytes(name_len).decode("utf-8")
        arity = self.read_unsigned(1)
        upvalue_count = self.read_unsigned(1)
        func = FunctionProto(name, arity, upvalue_count)

        const_count = self.read_unsigned(2)
        for _ in range(const_count):
            type_ = self.read_byte()
            if type_ == ConstType.NUMBER:
                val = struct.unpack("<d", self.read_bytes(8))[0]
                func.constants.append(val)
            elif type_ == ConstType.STRING:
                s_len = self.read_unsigned(2)
                s = self.read_bytes(s_len).decode("utf-8")
                func.constants.append(s)
            elif type_ == ConstType.FUNCTION:
                f_size = self.read_unsigned(4)
                save_pos = self.pos
                f = self._read_function()
                self.pos = save_pos + f_size
                func.constants.append(f)
            elif type_ == ConstType.NIL:
                func.constants.append(None)
            else:
                raise ValueError(f"Unknown constant type: {type_}")

        code_size = self.read_unsigned(4)
        func.bytecode = bytearray(self.read_bytes(code_size))
        return func
