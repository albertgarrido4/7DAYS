"""Telnet transport layer.

Deliberately empty: re-exporting the submodules here creates import cycles as soon as anything
below imports `telnet.events` (which the domain does). Import the modules directly.
"""
