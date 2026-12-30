"""Compatibility shim: nkfilm is now Perf4000.

The package was renamed from ``nkfilm`` to ``perf4000``.  This tiny shim keeps
``import nkfilm`` and ``from nkfilm import cli`` (and every other submodule)
working by aliasing the whole package, so existing scripts need no edit::

    import nkfilm            # -> perf4000
    from nkfilm import api   # -> perf4000.api

Each name resolves to the SAME module object as its perf4000 counterpart, so
state (the fake scanner, the progress lock) is shared, never duplicated.
"""
import importlib
import importlib.abc
import importlib.machinery
import sys

import perf4000 as _real

# importing nkfilm yields the perf4000 package itself
sys.modules[__name__] = _real


class _AliasLoader(importlib.abc.Loader):
    def create_module(self, spec):
        real_name = "perf4000" + spec.name[len("nkfilm"):]
        mod = importlib.import_module(real_name)
        sys.modules[spec.name] = mod
        return mod

    def exec_module(self, module):
        pass


class _AliasFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith("nkfilm."):
            real_name = "perf4000" + fullname[len("nkfilm"):]
            if real_name in sys.modules:
                sys.modules[fullname] = sys.modules[real_name]
                return None
            return importlib.machinery.ModuleSpec(fullname, _AliasLoader())
        return None


if not any(type(f).__name__ == "_AliasFinder" for f in sys.meta_path):
    sys.meta_path.insert(0, _AliasFinder())

__path__ = _real.__path__
