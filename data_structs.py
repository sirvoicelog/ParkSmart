from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Final


class Sentinel:
    def __init__(self, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        return f"<{self.name}>"


def make_sentinel(name: str) -> Sentinel:
    return Sentinel(name)


TEST: Final[Sentinel] = make_sentinel("TEST")
MISSING: Final[Sentinel] = make_sentinel("MISSING")
OUTOFBOUNDS: Final[Sentinel] = make_sentinel("OUTOFBOUNDS")

type PureInt = int | Sentinel
type StrField = str | Sentinel

# C++ #define-style integer codes for directions
DIR_N: Final[int] = 0
DIR_S: Final[int] = 1
DIR_E: Final[int] = 2
DIR_W: Final[int] = 3
DIR_NE: Final[int] = 4
DIR_NW: Final[int] = 5
DIR_SE: Final[int] = 6
DIR_SW: Final[int] = 7

DIRECTION_TO_CODE: Final[dict[str, int]] = {
    "N": DIR_N,
    "S": DIR_S,
    "E": DIR_E,
    "W": DIR_W,
    "NE": DIR_NE,
    "NW": DIR_NW,
    "SE": DIR_SE,
    "SW": DIR_SW,
}
CODE_TO_DIRECTION: Final[dict[int, str]] = {v: k for k, v in DIRECTION_TO_CODE.items()}

# C++ #define-style integer codes for street suffixes (0..11 preserved)
SUFFIX_ST: Final[int] = 0
SUFFIX_AVE: Final[int] = 1
SUFFIX_RD: Final[int] = 2
SUFFIX_BLVD: Final[int] = 3
SUFFIX_DR: Final[int] = 4
SUFFIX_CT: Final[int] = 5
SUFFIX_PL: Final[int] = 6
SUFFIX_TR: Final[int] = 7
SUFFIX_WAY: Final[int] = 8
SUFFIX_LN: Final[int] = 9
SUFFIX_CRES: Final[int] = 10
SUFFIX_PKWY: Final[int] = 11
SUFFIX_CIR: Final[int] = 12
SUFFIX_TERR: Final[int] = 13
SUFFIX_PLZ: Final[int] = 14
SUFFIX_SQ: Final[int] = 15
SUFFIX_LOOP: Final[int] = 16
SUFFIX_PATH: Final[int] = 17
SUFFIX_HWY: Final[int] = 18
SUFFIX_EXPY: Final[int] = 19
SUFFIX_FWY: Final[int] = 20
SUFFIX_ALY: Final[int] = 21
SUFFIX_BYP: Final[int] = 22
SUFFIX_CSWY: Final[int] = 23
SUFFIX_GDNS: Final[int] = 24
SUFFIX_GRV: Final[int] = 25
SUFFIX_HILL: Final[int] = 26
SUFFIX_HTS: Final[int] = 27
SUFFIX_MALL: Final[int] = 28
SUFFIX_MEWS: Final[int] = 29
SUFFIX_PROM: Final[int] = 30
SUFFIX_PT: Final[int] = 31
SUFFIX_ROW: Final[int] = 32
SUFFIX_RUN: Final[int] = 33
SUFFIX_TRCE: Final[int] = 34
SUFFIX_VIEW: Final[int] = 35
SUFFIX_WALK: Final[int] = 36
SUFFIX_WHARF: Final[int] = 37
SUFFIX_YARD: Final[int] = 38

SUFFIX_TO_CODE: Final[dict[str, int]] = {
    "ST": SUFFIX_ST,
    "STR": SUFFIX_ST,
    "STREET": SUFFIX_ST,
    "AVE": SUFFIX_AVE,
    "AV": SUFFIX_AVE,
    "AVEN": SUFFIX_AVE,
    "AVNUE": SUFFIX_AVE,
    "AVENUE": SUFFIX_AVE,
    "RD": SUFFIX_RD,
    "ROAD": SUFFIX_RD,
    "BLVD": SUFFIX_BLVD,
    "BOUL": SUFFIX_BLVD,
    "BOULEVARD": SUFFIX_BLVD,
    "DR": SUFFIX_DR,
    "DRIV": SUFFIX_DR,
    "DRV": SUFFIX_DR,
    "DRIVE": SUFFIX_DR,
    "CT": SUFFIX_CT,
    "CRT": SUFFIX_CT,
    "COURT": SUFFIX_CT,
    "PL": SUFFIX_PL,
    "PLACE": SUFFIX_PL,
    "TR": SUFFIX_TR,
    "TRL": SUFFIX_TR,
    "TRAIL": SUFFIX_TR,
    "TRAILS": SUFFIX_TR,
    "WAY": SUFFIX_WAY,
    "WY": SUFFIX_WAY,
    "LN": SUFFIX_LN,
    "LANE": SUFFIX_LN,
    "CRES": SUFFIX_CRES,
    "CR": SUFFIX_CRES,
    "CRESCENT": SUFFIX_CRES,
    "PKWY": SUFFIX_PKWY,
    "PKY": SUFFIX_PKWY,
    "PARKWAY": SUFFIX_PKWY,
    "PARKWAYS": SUFFIX_PKWY,
    "CIR": SUFFIX_CIR,
    "CIRC": SUFFIX_CIR,
    "CIRCL": SUFFIX_CIR,
    "CIRCLE": SUFFIX_CIR,
    "CIRCLES": SUFFIX_CIR,
    "TERR": SUFFIX_TERR,
    "TER": SUFFIX_TERR,
    "TERRACE": SUFFIX_TERR,
    "PLZ": SUFFIX_PLZ,
    "PLZA": SUFFIX_PLZ,
    "PLAZA": SUFFIX_PLZ,
    "SQ": SUFFIX_SQ,
    "SQR": SUFFIX_SQ,
    "SQRE": SUFFIX_SQ,
    "SQU": SUFFIX_SQ,
    "SQUARE": SUFFIX_SQ,
    "SQUARES": SUFFIX_SQ,
    "LOOP": SUFFIX_LOOP,
    "LOOPS": SUFFIX_LOOP,
    "PATH": SUFFIX_PATH,
    "PATHS": SUFFIX_PATH,
    "HWY": SUFFIX_HWY,
    "HIGHWAY": SUFFIX_HWY,
    "HIGHWY": SUFFIX_HWY,
    "HIWAY": SUFFIX_HWY,
    "HWAY": SUFFIX_HWY,
    "EXPY": SUFFIX_EXPY,
    "EXP": SUFFIX_EXPY,
    "EXPR": SUFFIX_EXPY,
    "EXPRESS": SUFFIX_EXPY,
    "EXPRESSWAY": SUFFIX_EXPY,
    "EXPW": SUFFIX_EXPY,
    "FWY": SUFFIX_FWY,
    "FREEWAY": SUFFIX_FWY,
    "FREEWY": SUFFIX_FWY,
    "FRWAY": SUFFIX_FWY,
    "FRWY": SUFFIX_FWY,
    "ALY": SUFFIX_ALY,
    "ALEE": SUFFIX_ALY,
    "ALLEY": SUFFIX_ALY,
    "ALLY": SUFFIX_ALY,
    "BYP": SUFFIX_BYP,
    "BYPA": SUFFIX_BYP,
    "BYPAS": SUFFIX_BYP,
    "BYPASS": SUFFIX_BYP,
    "BYPS": SUFFIX_BYP,
    "CSWY": SUFFIX_CSWY,
    "CAUSEWAY": SUFFIX_CSWY,
    "CAUSWAY": SUFFIX_CSWY,
    "GDNS": SUFFIX_GDNS,
    "GARDEN": SUFFIX_GDNS,
    "GARDENS": SUFFIX_GDNS,
    "GARDN": SUFFIX_GDNS,
    "GRDEN": SUFFIX_GDNS,
    "GRDN": SUFFIX_GDNS,
    "GRV": SUFFIX_GRV,
    "GROV": SUFFIX_GRV,
    "GROVE": SUFFIX_GRV,
    "GROVES": SUFFIX_GRV,
    "HILL": SUFFIX_HILL,
    "HILLS": SUFFIX_HILL,
    "HTS": SUFFIX_HTS,
    "HEIGHT": SUFFIX_HTS,
    "HEIGHTS": SUFFIX_HTS,
    "MALL": SUFFIX_MALL,
    "MEWS": SUFFIX_MEWS,
    "PROM": SUFFIX_PROM,
    "PROMENADE": SUFFIX_PROM,
    "PT": SUFFIX_PT,
    "POINT": SUFFIX_PT,
    "POINTS": SUFFIX_PT,
    "ROW": SUFFIX_ROW,
    "RUN": SUFFIX_RUN,
    "TRCE": SUFFIX_TRCE,
    "TERRACE_ALT": SUFFIX_TRCE,
    "TRACE": SUFFIX_TRCE,
    "TRACES": SUFFIX_TRCE,
    "VIEW": SUFFIX_VIEW,
    "VIEWS": SUFFIX_VIEW,
    "WALK": SUFFIX_WALK,
    "WALKS": SUFFIX_WALK,
    "WHARF": SUFFIX_WHARF,
    "WHARFS": SUFFIX_WHARF,
    "YARD": SUFFIX_YARD,
}

CODE_TO_SUFFIX: Final[dict[int, str]] = {
    SUFFIX_ST: "St",
    SUFFIX_AVE: "Ave",
    SUFFIX_RD: "Rd",
    SUFFIX_BLVD: "Blvd",
    SUFFIX_DR: "Dr",
    SUFFIX_CT: "Ct",
    SUFFIX_PL: "Pl",
    SUFFIX_TR: "Tr",
    SUFFIX_WAY: "Way",
    SUFFIX_LN: "Ln",
    SUFFIX_CRES: "Cres",
    SUFFIX_PKWY: "Pkwy",
    SUFFIX_CIR: "Cir",
    SUFFIX_TERR: "Terr",
    SUFFIX_PLZ: "Plz",
    SUFFIX_SQ: "Sq",
    SUFFIX_LOOP: "Loop",
    SUFFIX_PATH: "Path",
    SUFFIX_HWY: "Hwy",
    SUFFIX_EXPY: "Expy",
    SUFFIX_FWY: "Fwy",
    SUFFIX_ALY: "Aly",
    SUFFIX_BYP: "Byp",
    SUFFIX_CSWY: "Cswy",
    SUFFIX_GDNS: "Gdns",
    SUFFIX_GRV: "Grv",
    SUFFIX_HILL: "Hill",
    SUFFIX_HTS: "Hts",
    SUFFIX_MALL: "Mall",
    SUFFIX_MEWS: "Mews",
    SUFFIX_PROM: "Prom",
    SUFFIX_PT: "Pt",
    SUFFIX_ROW: "Row",
    SUFFIX_RUN: "Run",
    SUFFIX_TRCE: "Trce",
    SUFFIX_VIEW: "View",
    SUFFIX_WALK: "Walk",
    SUFFIX_WHARF: "Wharf",
    SUFFIX_YARD: "Yard",
}

DEFAULT_COLUMNS: Final[list[str]] = [
    "_id",
    "Car Park Number",
    "Street Number",
    "Street Name",
    "Street Type",
    "Street Direction",
    "Total Available Spaces",
    "Average Daily Peak Occupancy %",
    "Year",
    "Quarter",
]


@dataclass
class AddressStruct:
    street_num: PureInt = MISSING
    street_name: StrField = MISSING
    street_type: PureInt = MISSING
    street_dir: PureInt = MISSING


@dataclass
class CarIdStruct:
    id: PureInt = MISSING
    park_num: PureInt = MISSING


@dataclass
class DataStruct:
    year: PureInt = MISSING
    quarter: int = 0
    address: AddressStruct = field(default_factory=AddressStruct)
    car_id: CarIdStruct = field(default_factory=CarIdStruct)
    total_spaces: PureInt = MISSING
    average_peak_occupancy_percent: PureInt = MISSING


@dataclass(frozen=True)
class SortSpec:
    field_path: str
    descending: bool = False
    case_insensitive: bool = True


class DataStructSorter:
    """Sorts DataStruct collections while preserving sentinel values."""

    def __init__(self, sentinel_last: bool = True) -> None:
        self.sentinel_last = sentinel_last

    @staticmethod
    def _resolve_path(item: DataStruct, field_path: str) -> Any:
        current: Any = item
        for attr in field_path.split("."):
            if isinstance(current, Sentinel) or current is None:
                return MISSING
            if not hasattr(current, attr):
                raise AttributeError(f"'{type(current).__name__}' has no attribute '{attr}'")
            current = getattr(current, attr)
        return current

    def _key_for_spec(self, item: DataStruct, spec: SortSpec) -> tuple[int, Any]:
        val = self._resolve_path(item, spec.field_path)
        if isinstance(val, Sentinel):
            return (1, 0) if self.sentinel_last else (0, 0)

        normal_group = 0 if self.sentinel_last else 1
        if isinstance(val, str):
            text = val.lower() if spec.case_insensitive else val
            codes = [-ord(ch) for ch in text] if spec.descending else [ord(ch) for ch in text]
            return (normal_group, codes)

        if isinstance(val, int):
            return (normal_group, -val if spec.descending else val)

        return (normal_group, val)

    def sort(
        self,
        items: Iterable[DataStruct],
        *specs: str | SortSpec,
        key: Callable[[DataStruct], Any] | None = None,
        descending: bool = False,
        case_insensitive: bool = True,
    ) -> list[DataStruct]:
        if key is not None:
            return sorted(
                items,
                key=lambda obj: self._key_for_spec(
                    DataStruct(total_spaces=key(obj)),
                    SortSpec("total_spaces", descending=descending, case_insensitive=case_insensitive),
                ),
            )

        if not specs:
            specs = (SortSpec("car_id.park_num", descending=descending, case_insensitive=case_insensitive),)

        normalized_specs: list[SortSpec] = [
            spec
            if isinstance(spec, SortSpec)
            else SortSpec(
                field_path=spec,
                descending=descending,
                case_insensitive=case_insensitive,
            )
            for spec in specs
        ]

        result = list(items)
        for spec in reversed(normalized_specs):
            result.sort(key=lambda obj, s=spec: self._key_for_spec(obj, s))
        return result

    def by_date(
        self,
        items: Iterable[DataStruct],
        *,
        descending: bool = False,
        tie_breaker: str = "car_id.park_num",
    ) -> list[DataStruct]:
        return self.sort(
            items,
            SortSpec("year", descending=descending),
            SortSpec("quarter", descending=descending),
            SortSpec(tie_breaker, descending=False),
        )