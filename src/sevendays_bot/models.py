"""Value types shared by every layer.

Lives at the root on purpose: both `telnet/` and `domain/` need `Position`, and putting it in
either one would create an import cycle the moment the other imported it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Position:
    x: float
    y: float
    z: float

    def distance_to(self, other: Position) -> float:
        return math.dist((self.x, self.y, self.z), (other.x, other.y, other.z))

    def __str__(self) -> str:
        return f"{self.x:.1f} {self.y:.1f} {self.z:.1f}"
