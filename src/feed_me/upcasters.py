"""Upcasters: pure functions that turn a generation n-1 object into a generation n object (docs/design/evolution.md section 5).

``BODY[n]`` upcasts a class C body (or draft body), ``RECORD[n]`` a class P record.  The registry sets ``schema`` itself.
There are none yet: generation 1 is the only generation.  Never edit an upcaster once released; add a generation instead.
"""

from collections.abc import Callable

Upcaster = Callable[[dict], dict]

BODY: dict[int, Upcaster] = {}
RECORD: dict[int, Upcaster] = {}
