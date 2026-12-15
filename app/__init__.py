"""Casper Memory local runtime."""

from importlib.machinery import PathFinder

# Transport installation is independent of whether the account is connected.
HAS_QQ = PathFinder.find_spec(__name__ + ".qq", __path__) is not None

__version__ = "0.1.0"

