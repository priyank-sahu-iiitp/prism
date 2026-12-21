"""pngcarver (SynthPNG) — stream-aware syntactical PNG carver.

Clean-room reimplementation of the syntactical carving pipeline
(Hilgert et al., DFRWS USA 2019) with a pluggable validator architecture:
CRCValidator reproduces the baseline; StreamValidator adds the E1+E2
stream-aware validation framework; E3 recovers partial scanlines after
destroyed gaps.
"""
from .carve import carve_image

__version__ = "0.5.0"
__all__ = ["carve_image", "__version__"]
