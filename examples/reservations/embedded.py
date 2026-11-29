"""A reservation service's in-process Wasmtime instance and cached exports."""

from contextlib import ExitStack
from pathlib import Path
import time

from wasmtime import Engine, Func, Instance, Module, Store, ValType


class EmbeddedPolicy:
    def __init__(self, path: Path):
        binary = path.read_bytes()
        if not binary.startswith(b"\x00asm"):
            raise ValueError("expected a WebAssembly binary")

        # The default engine does not enable the optional on-disk compilation cache.
        # Close partially initialized native resources as well as live instances.
        with ExitStack() as resources:
            engine = Engine()
            resources.callback(engine.close)
            module = Module(engine, binary)
            resources.callback(module.close)
            self.store = Store(engine)
            resources.callback(self.store.close)
            self.instance = Instance(self.store, module, [])
            exports = self.instance.exports(self.store)
            self.functions: dict[str, Func] = {}
            i32 = ValType.i32()
            for name in ("book_result", "cancel_plan"):
                function = exports[name]
                if not isinstance(function, Func):
                    raise ValueError(f"{name} must export a function")
                signature = function.type(self.store)
                if signature.params != [i32, i32, i32] or signature.results != [i32]:
                    raise ValueError(f"{name} must have signature (i32,i32,i32)->i32")
                self.functions[name] = function
            self._resources = resources.pop_all()

    def decide(self, name: str, actor: int, owner: int, flag: bool,
               metrics: bool) -> tuple[int, int | None]:
        function = self.functions[name]
        flag_i32 = int(flag)
        start = time.perf_counter_ns() if metrics else 0
        result = function(self.store, actor, owner, flag_i32)
        elapsed = time.perf_counter_ns() - start if metrics else None
        if type(result) is not int:
            raise ValueError(f"{name} returned a non-integer")
        return result, elapsed

    def close(self) -> None:
        # In Wasmtime the store owns the instance and its functions.
        self._resources.close()
