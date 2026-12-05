from __future__ import annotations

import os
import re
from typing import Any
import requests

from server.data_structs import (
    AddressStruct,
    CODE_TO_DIRECTION,
    CODE_TO_SUFFIX,
    DIRECTION_TO_CODE,
    MISSING,
    OUTOFBOUNDS,
    PureInt,
    StrField,
    SUFFIX_TO_CODE,
)

TEXT_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"


class GooglePlacesFetchError(RuntimeError):
    """Raised when the Google Places API request fails or returns an invalid payload."""


def _build_toronto_query(address: AddressStruct) -> str:
    parts: list[str] = []
    if isinstance(address.street_num, int):
        parts.append(str(address.street_num))
    if isinstance(address.street_name, str) and address.street_name.strip():
        parts.append(address.street_name.strip())
    if isinstance(address.street_type, int) and address.street_type in CODE_TO_SUFFIX:
        parts.append(CODE_TO_SUFFIX[address.street_type])
    if isinstance(address.street_dir, int) and address.street_dir in CODE_TO_DIRECTION:
        parts.append(CODE_TO_DIRECTION[address.street_dir])

    street_part = " ".join(parts).strip()
    if street_part:
        return f"parking near {street_part}, Toronto, ON"
    return "parking in Toronto, ON"


def _parse_formatted_address(formatted_address: str) -> AddressStruct:
    street_line = formatted_address.split(",", 1)[0].strip()
    if not street_line:
        return AddressStruct()

    tokens = street_line.split()
    street_num: PureInt = MISSING
    if tokens and re.fullmatch(r"\d+", tokens[0]):
        street_num = int(tokens[0])
        tokens = tokens[1:]

    street_dir: PureInt = MISSING
    if tokens:
        last_dir = tokens[-1].upper().rstrip(".")
        if last_dir in DIRECTION_TO_CODE:
            street_dir = DIRECTION_TO_CODE[last_dir]
            tokens = tokens[:-1]

    street_type: PureInt = MISSING
    if tokens:
        last_suffix = tokens[-1].upper().rstrip(".")
        if last_suffix in SUFFIX_TO_CODE:
            street_type = SUFFIX_TO_CODE[last_suffix]
            tokens = tokens[:-1]
        elif last_suffix:
            street_type = OUTOFBOUNDS

    street_name: StrField = " ".join(tokens) if tokens else MISSING
    return AddressStruct(
        street_num=street_num,
        street_name=street_name,
        street_type=street_type,
        street_dir=street_dir,
    )


def get_near_lots(
    address: AddressStruct,
    num_lots: int,
    *,
    api_key: str | None = None,
    timeout_s: float = 10.0,
) -> list[AddressStruct]:
    """Fetch nearby Toronto parking lots from Google Places and return AddressStruct items."""
    if num_lots <= 0:
        return []

    resolved_key = (api_key or os.getenv("GOOGLE_MAPS_API_KEY") or "").strip()
    if not resolved_key:
        raise ValueError("Missing Google Maps API key. Set GOOGLE_MAPS_API_KEY or pass api_key.")

    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": resolved_key,
        "X-Goog-FieldMask": "places.formattedAddress",
    }
    payload: dict[str, Any] = {
        "textQuery": _build_toronto_query(address),
        "includedType": "parking",
        "strictTypeFiltering": True,
        "maxResultCount": min(int(num_lots), 20),
    }

    try:
        response = requests.post(
            TEXT_SEARCH_URL,
            json=payload,
            headers=headers,
            timeout=timeout_s,
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        detail = ""
        if exc.response is not None:
            detail = f" ({exc.response.status_code}: {exc.response.text})"
        raise GooglePlacesFetchError(f"Google Places searchText failed{detail}") from exc

    data = response.json()
    places = data.get("places", [])
    if not isinstance(places, list):
        raise GooglePlacesFetchError("Unexpected response format: 'places' is not a list.")

    results: list[AddressStruct] = []
    for place in places[:num_lots]:
        formatted = str(place.get("formattedAddress") or "").strip()
        if formatted:
            results.append(_parse_formatted_address(formatted))
    return results


if __name__ == "__main__":
    # Example using Car Park #1: 20 Charles St E, Toronto
    target = AddressStruct(
        street_num=20,
        street_name="Charles",
        street_type=0,  # SUFFIX_ST
        street_dir=2,   # DIR_E
    )
    nearby = get_near_lots(target, 5)
    for item in nearby:
        print(item)