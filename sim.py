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

#uses map api to find nearest lots given an input lot, using getnearlot and then references the historical data from validated_data.csv as well as try to fetch realtime data from fake esp and arduino sensors using get functions from sensors.py