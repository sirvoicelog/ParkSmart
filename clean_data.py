import pandas as pd
from dataclasses import dataclass

class _UndefinedType:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "<UNDEFINED>"

UNDEFINED = _UndefinedType()

