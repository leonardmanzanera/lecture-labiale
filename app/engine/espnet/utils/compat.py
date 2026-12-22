"""Remplace distutils (supprimé de Python 3.12) pour LooseVersion et strtobool."""
import re


class LooseVersion:
    def __init__(self, v):
        self.parts = tuple(int(x) for x in re.findall(r"\d+", str(v).split("+")[0])[:3])

    def __lt__(self, other):
        return self.parts < other.parts

    def __ge__(self, other):
        return self.parts >= other.parts

    def __gt__(self, other):
        return self.parts > other.parts

    def __le__(self, other):
        return self.parts <= other.parts


def strtobool(val):
    val = str(val).lower()
    if val in ("y", "yes", "t", "true", "on", "1"):
        return 1
    if val in ("n", "no", "f", "false", "off", "0"):
        return 0
    raise ValueError(f"invalid truth value {val!r}")
