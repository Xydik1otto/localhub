#!/usr/bin/env python3
"""Compatibility entry point for the maintained application."""
from main import app

if __name__ == "__main__":
    import runpy
    runpy.run_module("supervisor", run_name="__main__")
