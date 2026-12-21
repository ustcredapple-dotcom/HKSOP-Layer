"""Compatibility import for hksop_language."""

import sys

from hksop_language import matrix as _module

sys.modules[__name__] = _module
