# Agent decisions for 2026-12-24

## LandXML horizontal unit checks (#764)

**Decision** Check common export codes on base installs and reuse the
ADR-0118 projected-axis check for other codes when pyproj is available.
Keep the explicit unit when an EPSG code cannot be resolved.

**Reasoning** This catches the two foot definitions without requiring the
optional transformation stack or changing elevation handling. Geographic
transformation inputs can still declare a linear unit for Z.

**Revisit if** AutoGIS ships a CRS database in the base installation.
