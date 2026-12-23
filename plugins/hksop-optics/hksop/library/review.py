"""Compatibility import for hksop_library."""

import sys

from hksop_library import review as _module

sys.modules[__name__] = _module
