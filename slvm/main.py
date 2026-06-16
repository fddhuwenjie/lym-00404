"""Main entry point for the SLVM compiler and VM."""
import os
import sys
import argparse
from .compiler import compile_source
from .vm import VM
from .bytecode import BytecodeWriter, BytecodeReader


def _make_vm(source_dir=None):
    vm = VM()
    if source_dir:
        vm._module_search_paths = [source_dir] + vm._module_search_paths
    return vm


def compile_file(source_path, output_path):
    with open(source_path, "r") as f:
        source = f.read()
    main_func = compile_source(source)
    writer = BytecodeWriter()
    bytecode = writer.write(main_func)
    with open(output_path, "wb") as f:
        f.write(bytecode)
    print(f"Compiled {source_path} -> {output_path}")


def run_bytecode_file(bytecode_path):
    with open(bytecode_path, "rb") as f:
        data = f.read()
    reader = BytecodeReader(data)
    main_func = reader.read_program()
    source_dir = os.path.dirname(os.path.abspath(bytecode_path))
    vm = _make_vm(source_dir)
    return vm.run(main_func)


def run_source(source_path):
    with open(source_path, "r") as f:
        source = f.read()
    main_func = compile_source(source)
    source_dir = os.path.dirname(os.path.abspath(source_path))
    vm = _make_vm(source_dir)
    return vm.run(main_func)


def main():
    parser = argparse.ArgumentParser(description="SLVM - Simple Language Virtual Machine")
    subparsers = parser.add_subparsers(dest="command")

    compile_parser = subparsers.add_parser("compile", help="Compile source to bytecode")
    compile_parser.add_argument("input", help="Source file (.sl)")
    compile_parser.add_argument("-o", "--output", help="Output bytecode file (.slb)")

    run_parser = subparsers.add_parser("run", help="Run bytecode or source file")
    run_parser.add_argument("file", help="File to run (.sl or .slb)")

    args = parser.parse_args()

    if args.command == "compile":
        output = args.output or args.input.rsplit(".", 1)[0] + ".slb"
        compile_file(args.input, output)
    elif args.command == "run":
        if args.file.endswith(".slb"):
            run_bytecode_file(args.file)
        else:
            run_source(args.file)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
