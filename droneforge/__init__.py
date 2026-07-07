"""DRONEFORGE — a drone design compiler: mission in, buildable project out."""

__version__ = "0.1.0"

# Generator version participates in the design hash (§8 determinism): any
# release that can change emitted numbers must bump __version__.
GENERATOR = f"droneforge/{__version__}"
