"""Generic, stable conversion between domain dataclasses and JSON-safe dictionaries.

Enums become their string values, tuples become lists, and fields declared `init=False`
(lookup caches) are skipped. Decoding is driven by the dataclass type hints.
"""

import types
from dataclasses import MISSING, fields, is_dataclass
from enum import Enum
from functools import cache
from typing import Any, Union, get_args, get_origin, get_type_hints


def to_data(value: object) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: to_data(getattr(value, f.name)) for f in fields(value) if f.init}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, tuple | list):
        return [to_data(item) for item in value]
    return value


@cache
def _hints(cls: type) -> dict[str, Any]:
    return get_type_hints(cls)


def from_data(tp: Any, data: Any) -> Any:
    if data is None:
        return None
    origin = get_origin(tp)
    if origin is Union or origin is types.UnionType:
        inner = [a for a in get_args(tp) if a is not type(None)]
        return from_data(inner[0], data)
    if origin is tuple:
        args = get_args(tp)
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(from_data(args[0], item) for item in data)
        return tuple(from_data(a, item) for a, item in zip(args, data, strict=True))
    if isinstance(tp, type):
        if is_dataclass(tp):
            hints = _hints(tp)
            kwargs = {}
            for f in fields(tp):
                if not f.init:
                    continue
                if f.name in data:
                    kwargs[f.name] = from_data(hints[f.name], data[f.name])
                elif f.default is MISSING and f.default_factory is MISSING:
                    raise KeyError(f"{tp.__name__}.{f.name} is missing")
            return tp(**kwargs)
        if issubclass(tp, Enum):
            return tp(data)
    return data
