"""Compatibility import. Canonical implementation lives in hksop_language."""

import sys

from hksop_language import solver as _module

sys.modules[__name__] = _module
