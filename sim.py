from collections.abc import Iterable
import csv
from pathlib import Path
import re
import pandas as pd
from data_structs import (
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
from mapsAPIfetcher import get_near_lots

@dataclass
class LotRecommendation:
    park_num: int
    address: AddressStruct
    lat: float; lon: float
    distance_m: float
    eta_min: float                 # drive time to lot
    total_spaces: int
    est_free_now: int              # best estimate at query time
    est_free_at_arrival: int       # forecast at now + eta
    p_space_available: float       # P(at least 1 free on arrival), 0-1
    confidence: float              # 0-1, how much to trust the estimate
    source: Literal["live_sensor", "live_sim", "blended", "historical"]
    data_age_s: float | None       # age of newest live reading
    trend: Literal["filling", "steady", "emptying"]
    status: Literal["GREEN", "AMBER", "RED"]   # LED color
    score: float                   # lower = better (expected minutes)
    reason: str                    # "Closest lot with >90% chance of space"

#uses map api to find nearest lots given an input lot, using getnearlot and then references the historical data from validated_data.csv as well as try to fetch realtime data from fake esp and arduino sensors using get functions from sensors.py