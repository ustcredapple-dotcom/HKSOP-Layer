"""Compatibility import. Canonical implementation lives in hksop_library."""

import sys

from hksop_library import reflection as _module

sys.modules[__name__] = _module
