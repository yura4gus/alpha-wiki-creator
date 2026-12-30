from ports.repository import CyclePort


class MemoryCyclePort(CyclePort):
    def value(self) -> int:
        return 2
