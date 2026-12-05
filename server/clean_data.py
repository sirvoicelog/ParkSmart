from __future__ import annotations

from collections.abc import Iterable
import csv
from pathlib import Path
import re

from server.data_structs import (
    AddressStruct,
    CarIdStruct,
    DataStruct,
    DataStructSorter,
    DEFAULT_COLUMNS,
    DIRECTION_TO_CODE,
    MISSING,
    OUTOFBOUNDS,
    PureInt,
    Sentinel,
    StrField,
    SUFFIX_TO_CODE,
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