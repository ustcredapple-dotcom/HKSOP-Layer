"""Compatibility import for hksop_library."""

import sys

from hksop_library import module as _module

sys.modules[__name__] = _module
