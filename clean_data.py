import pandas as pd
from dataclasses import dataclass
from typing import Final


class Sentinel:
    def __init__(self, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        return f"<{self.name}>"

def MAKE_SENTINEL(name: str) -> Sentinel:
    return Sentinel(name)


TEST: Final[Sentinel] = MAKE_SENTINEL("TEST")
MISSING: Final[Sentinel] = MAKE_SENTINEL("MISSING")
OUTOFBOUNDS: Final[Sentinel] = MAKE_SENTINEL("OUTOFBOUNDS")

@dataclass
class AddressStruct:
    streetNum: int = MISSING
    streetName: str = MISSING
    streetType: str = MISSING
    streetDir: str = MISSING

@dataclass
class CarIdStruct:
    id: int = MISSING
    parkNum: int = MISSING

@dataclass
class DataStruct:
    year : int = MISSING
    quarter : int = MISSING
    address : AddressStruct = AddressStruct()
    carId : CarIdStruct = CarIdStruct()
    totalSpaces : int = MISSING
    averagePeakOccupancyPercent : int = MISSING
