#!/usr/bin/env python3
"""Compatibility shim forwarding directly to _lib/diff_models.py without package-name collision."""
import importlib.util
from pathlib import Path
import sys

_TARGET = Path(__file__).resolve().parent / "_lib" / "diff_models.py"
_MOD_NAME = "_m1_shim_diff_models" if __name__ == "__main__" else __name__
_spec = importlib.util.spec_from_file_location(_MOD_NAME, _TARGET)
_mod = importlib.util.module_from_spec(_spec)
if __name__ == "__main__":
    _spec.loader.exec_module(_mod)
    sys.exit(_mod.main())
else:
    sys.modules[__name__] = _mod
    _spec.loader.exec_module(_mod)
