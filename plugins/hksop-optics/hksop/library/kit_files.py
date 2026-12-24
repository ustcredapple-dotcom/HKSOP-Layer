"""Compatibility import. Canonical implementation lives in hksop_library."""

import sys

from hksop_library import kit_files as _module

sys.modules[__name__] = _module
