"""Compatibility import for exact joint recovery."""

import sys

from hksop_language import recovery as _module

sys.modules[__name__] = _module
