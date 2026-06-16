"""Quick test of the JIT compiler."""
import sys
sys.path.insert(0, '.')

from slvm.lexer import Lexer
from slvm.parser import Parser
from slvm.jit import JITCompiler

source = """
fun fib(n) {
  if (n < 2) {
    return n;
  }
  return fib(n - 1) + fib(n - 2);
}
"""

lexer = Lexer(source)
tokens = lexer.scan_tokens()
parser = Parser(tokens)
stmts = parser.parse()

fib_func = stmts[0]
print(f"Function name: {fib_func.name.lexeme}")
print(f"Params: {[p.lexeme for p in fib_func.params]}")

compiler = JITCompiler()
body = compiler.compile_function(fib_func)
print("Generated body:")
print(body)
