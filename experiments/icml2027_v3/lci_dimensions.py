"""Reference dimensions shared by the authoring workflow and scientific scorer."""

from fractions import Fraction
import re

_GROUPS = {
    "mass": {"g": "0.001", "kg": "1", "t": "1000"},
    "energy": {"mj": "1", "kwh": "3.6", "mwh": "3600", "gj": "1000", "wh": "0.0036", "kj": "0.001"},
    "volume": {"l": "0.001", "m3": "1", "m³": "1", "ml": "0.000001"},
    "transport": {"tkm": "1", "kgkm": "0.001"},
    "time": {"h": "1", "hour": "1", "hours": "1", "min": "1/60", "s": "1/3600"},
}


def token(value):
    return re.sub(r"[\s_·-]+", "", value.casefold())


def dimension(unit):
    key = token(unit)
    return next((name for name, values in _GROUPS.items() if key in values), key)


def conversion(source, target):
    if token(source) == token(target):
        return Fraction(1)
    kind = dimension(source)
    if kind != dimension(target) or kind not in _GROUPS:
        return None
    ratios = _GROUPS[kind]
    return Fraction(ratios[token(source)]) / Fraction(ratios[token(target)])


def normalize_region(value):
    if not isinstance(value, str):
        return value
    key = token(value)
    aliases = {"shanghai": "cnsh", "cnsh": "cnsh", "xinjiang": "cnxj", "cnxj": "cnxj",
               "zhejiang": "cnzj", "cnzj": "cnzj"}
    return aliases.get(key, key)


def same_functional_unit(actual, expected):
    return conversion(actual, expected) == 1
