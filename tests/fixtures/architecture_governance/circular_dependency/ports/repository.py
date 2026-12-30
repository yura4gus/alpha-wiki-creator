from typing import Protocol

from domain.a import a_value


class CyclePort(Protocol):
    def value(self) -> int: ...
