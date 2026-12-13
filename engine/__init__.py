"""Reel Studio data-driven render engine.

Pure drawing/audio code: pycairo + numpy + pyyaml. No web code, never executes data.
Public API (see docs/ARCHITECTURE.md):

    from engine import schema, render, characters, presets
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
W, H, FPS, SR = 720, 1280, 24, 44100

__all__ = ["ROOT", "W", "H", "FPS", "SR"]
