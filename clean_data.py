from collections.abc import Callable, Iterable
import csv
from dataclasses import dataclass, field
from pathlib import Path
import re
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


def _strip_to_int(value: object) -> int | None:
    """Strip non-integer characters and parse an integer, or return None if absent."""
    if value is None:
        return None
    text = str(value).strip()
    if text == "" or text.lower() in {"nan", "none", "null"}:
        return None
    match = re.search(r"-?\d+", re.sub(r"[^0-9-]", "", text))
    if not match:
        return None
    return int(match.group())


def _parse_int(value: object) -> PureInt:
    parsed = _strip_to_int(value)
    return MISSING if parsed is None else parsed


def _parse_percent_int(value: object) -> PureInt:
    parsed = _strip_to_int(value)
    if parsed is None:
        return MISSING
    if parsed < 0 or parsed > 100:
        return OUTOFBOUNDS
    return parsed


def _parse_quarter_int(value: object) -> int:
    parsed = _strip_to_int(value)
    if parsed is None or parsed < 1 or parsed > 4:
        return 0
    return int(parsed)


def _parse_park_num_int(value: object) -> PureInt:
    parsed = _strip_to_int(value)
    return MISSING if parsed is None else parsed


def _parse_direction_code(token: str) -> PureInt:
    cleaned = token.strip().upper().rstrip(".")
    if not cleaned:
        return MISSING
    return DIRECTION_TO_CODE.get(cleaned, OUTOFBOUNDS)


def _parse_suffix_code(token: str) -> PureInt:
    cleaned = token.strip().upper().rstrip(".")
    if not cleaned:
        return MISSING
    return SUFFIX_TO_CODE.get(cleaned, OUTOFBOUNDS)


def _parse_address(location: object) -> AddressStruct:
    if location is None:
        return AddressStruct()
    raw = str(location).strip()
    if not raw:
        return AddressStruct()

    tokens = raw.split()
    street_num: PureInt = MISSING
    if tokens:
        parsed_num = _parse_int(tokens[0])
        if isinstance(parsed_num, int):
            street_num = parsed_num
            tokens = tokens[1:]

    street_dir: PureInt = MISSING
    if tokens and tokens[-1].upper().rstrip(".") in DIRECTION_TO_CODE:
        street_dir = _parse_direction_code(tokens[-1])
        tokens = tokens[:-1]

    street_type: PureInt = MISSING
    if len(tokens) >= 2:
        street_type = _parse_suffix_code(tokens[-1])
        tokens = tokens[:-1]

    street_name: StrField = " ".join(tokens) if tokens else MISSING

    return AddressStruct(
        street_num=street_num,
        street_name=street_name,
        street_type=street_type,
        street_dir=street_dir,
    )


def _fmt_int(val: PureInt, *, prefix: str = "", suffix: str = "") -> str:
    if isinstance(val, Sentinel):
        return ""
    return f"{prefix}{val}{suffix}"


def _fmt_str(val: StrField) -> str:
    return "" if isinstance(val, Sentinel) else val


def _record_to_row_dict(rec: DataStruct) -> dict[str, str]:
    quarter_int = int(rec.quarter)
    return {
        "_id": _fmt_int(rec.car_id.id),
        "Car Park Number": _fmt_int(rec.car_id.park_num),
        "Street Number": _fmt_int(rec.address.street_num),
        "Street Name": _fmt_str(rec.address.street_name),
        "Street Type": _fmt_int(rec.address.street_type),
        "Street Direction": _fmt_int(rec.address.street_dir),
        "Total Available Spaces": _fmt_int(rec.total_spaces),
        "Average Daily Peak Occupancy %": _fmt_int(
            rec.average_peak_occupancy_percent
        ),
        "Year": _fmt_int(rec.year),
        "Quarter": str(quarter_int),
    }


def sort_csv_by_date(
    filename: str = "Parking Occupancy.csv",
    *,
    base_dir: Path | None = None,
    output_filename: str = "validated_data.csv",
    columns: Iterable[str] | None = None,
    descending: bool = False,
    sentinel_last: bool = True,
) -> Path:
    directory = (base_dir or Path(__file__).resolve().parent).resolve()
    input_path = directory / filename
    output_path = directory / output_filename

    if not input_path.exists():
        raise FileNotFoundError(f"Input CSV not found: {input_path}")

    first_line = input_path.open(mode="r", encoding="utf-8-sig", errors="replace").readline().strip()
    if first_line.startswith(("import ", "from ", "def ", "class ", "#")):
        raise ValueError(
            f"{input_path} looks like Python code or a comment rather than CSV data "
            f"(first line: {first_line[:100]!r}). Restore the original CSV file."
        )

    with input_path.open(mode="r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None:
            raise ValueError(f"No header row found in {input_path}")

        normalized_fieldnames = [name.strip() for name in reader.fieldnames]
        expected_input_cols = {
            "_id",
            "Car Park Number",
            "Car Park Location",
            "Total Available Spaces",
            "Average Daily Peak Occupancy %",
            "Year",
            "Quarter",
        }
        missing_cols = expected_input_cols - set(normalized_fieldnames)
        if missing_cols:
            raise ValueError(
                f"Missing expected columns in {input_path}: {sorted(missing_cols)} "
                f"(found {normalized_fieldnames})"
            )

        records: list[DataStruct] = []
        for raw_row in reader:
            row = {
                (k.strip() if k is not None else ""): v
                for k, v in raw_row.items()
            }
            records.append(
                DataStruct(
                    year=_parse_int(row.get("Year")),
                    quarter=_parse_quarter_int(row.get("Quarter")),
                    address=_parse_address(row.get("Car Park Location")),
                    car_id=CarIdStruct(
                        id=_parse_int(row.get("_id")),
                        park_num=_parse_park_num_int(row.get("Car Park Number")),
                    ),
                    total_spaces=_parse_int(row.get("Total Available Spaces")),
                    average_peak_occupancy_percent=_parse_percent_int(
                        row.get("Average Daily Peak Occupancy %")
                    ),
                )
            )

    sorter = DataStructSorter(sentinel_last=sentinel_last)
    sorted_records = sorter.by_date(records, descending=descending)

    ordered_cols = list(columns) if columns is not None else DEFAULT_COLUMNS
    rows = [
        [_record_to_row_dict(rec)[col] for col in ordered_cols]
        for rec in sorted_records
    ]

    output_path.unlink(missing_ok=True)
    with output_path.open(mode="w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerows(rows)

    return output_path


if __name__ == "__main__":
    out = sort_csv_by_date("Parking Occupancy.csv")
    print(f"Saved sorted CSV to: {out}")