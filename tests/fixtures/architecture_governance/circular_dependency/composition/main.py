from adapters.repo import MemoryCyclePort
from application.service import CycleService


def main() -> int:
    return CycleService().run() + MemoryCyclePort().value()
