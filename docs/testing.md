# Testing & Quality Assurance

This project includes a suite of unit tests and validation scripts to ensure the accuracy of the microcar restriction logic.

## Unit Tests

Unit tests are located in the `tests/` directory and focus on the core algorithms used in the ETL pipeline.

### Coverage
- **Exemption Logic**: Validates that traffic signs are correctly identified as having microcar exemptions (e.g., `OB65`, `uitgezonderd brommobielen`), including handling of common OCR typos.
- **Bearing Calculation**: Ensures that directional snapping correctly calculates angles between points.
- **Geometric Side Detection**: Validates the cross-product logic used to determine if a sign is on the left or right of a road segment.

### Running Tests
To run the unit tests, use the standard Python `unittest` module from the project root:

```bash
# Using the project's recommended environment
pytest
```

## Validation & Results QC

In addition to unit tests, the `run_full_build.sh` pipeline includes a QA validation step:

1. **`validate_results.py`**: Automatically runs at the end of every build to check the integrity of the generated `.obf` and `.pbf` files.
2. **Debug Mode**: Running with `DEBUG=true` generates several geospatial artifacts for inspection:
    *   `debug_snaps.gpkg`: Lines connecting C9 signs to their snapped road locations.
    *   `analysis_snaps.gpkg`: All successfully snapped signs with metadata (ratio, road length).
    *   `nl_roads_brom.gpkg`: Roads that are blocked in their entirety.
    *   `c9_exemptions.gpkg`: Signs ignored due to detected brommobiel exemptions.

## Workspace Reset & Cleanup

To reset your workspace or prepare for a fresh build:

* **Fast Build Reset (`reset_build.sh`)**: Running `./reset_build.sh` removes derived build artifacts (`nl_roads_brom.gpkg`, `NL_BromBrom_tagged.osm.pbf`, compiled `.obf` maps, and `dist/`) to trigger a fresh rebuild without deleting your downloaded base maps (`nl_map.osm.pbf`, `ndw_current_state.json`), extracted road network (`nl_roads.gpkg`), or installed tools.
* **Pristine Workspace Reset (`clean.sh`)**: Running `./clean.sh` wipes all temporary build outputs, downloaded raw datasets (`nl_map.osm.pbf`, `ndw_current_state.json`), extracted geopackages, and tool installations for a complete clean-slate reset.

## On-Demand Diagnostics

For debugging specific routing complaints or verifying local data, a command-line diagnostic tool is available in [debug_road.py](../scripts/debug_road.py).

It queries the raw road database (`nl_roads.gpkg`), the blocked road database (`nl_roads_brom.gpkg`), and the NDW signs database (`c9_ndw.gpkg`) to report metadata, snapped signs, and tags.

### Usage

```bash
# Query a specific OSM Way ID to see its metadata, tags, OSM URL, and Street View link
python scripts/debug_road.py --way <OSM_WAY_ID>

# Query a specific NDW Sign UUID to see its attributes, image URL, Street View link, and snapped ways
python scripts/debug_road.py --sign <SIGN_UUID>

# Search for roads and C9 signs by name with instant SQLite performance and Street View links
python scripts/debug_road.py --name <ROAD_NAME>

# Export matching unrestricted ways directly in Level0 format for JOSM editing
python scripts/debug_road.py --name "Deldenerstraat" --level0 --min-speed 80 --highway primary,secondary

# Find the closest road segment to a coordinate and inspect it
python scripts/debug_road.py --coords <LAT,LON>

# Force a full refresh (re-download and extract) of the freshest NDW/OSM data before analysis
python scripts/debug_road.py --name <ROAD_NAME> --pull
```

> [!TIP]
> `debug_road.py` uses direct SQLite queries on `.gpkg` databases for sub-5ms response times, and automatically outputs direct Google Street View URLs (`https://www.google.com/maps?q=&layer=c&cbll=LAT,LON`) for instant visual verification of traffic signs.

If the required geopackage databases are missing when running a query, the tool will automatically pull and rebuild them for you out-of-the-box.

### Route Simulation & Automated Gap Diagnosis (`diagnose_route.py`)

To diagnose why a microcar route takes a detour or fails to calculate, use [diagnose_route.py](../scripts/diagnose_route.py). It invokes OsmAnd's real Java `RoutePlannerFrontEnd` via [OsmAndRouteCheck.java](../scripts/OsmAndRouteCheck.java) against the compiled `OsmAndMapCreator/NL_BromBrom_tagged.obf` and [config/routing.xml](../config/routing.xml), and automatically falls back to NetworkX gap analysis if no route is found:

```bash
# Simulate a microcar route between two coordinates
python scripts/diagnose_route.py --start <LAT,LON> --end <LAT,LON>

# Simulate with 'Drukke wegen vermijden' and intermediate stops
python scripts/diagnose_route.py --start 53.18545,5.49580 --end 53.3250,6.0000 --avoid-busy --via 53.215,5.615 --via 53.258,5.765

# Pass extra routing.xml parameters or test an alternate routing.xml
python scripts/diagnose_route.py --start 52.704,5.291 --end 52.518,5.471 --param avoid_tunnels=true --routing-xml /tmp/test.xml
```

> [!WARNING]
> Do **not** use OsmAnd's `MainUtilities test-routing -vehicle=BromBrom` CLI for custom profiles — it silently falls back to `vehicle=car` (routing on motorways). Always use `diagnose_route.py` / `OsmAndRouteCheck.java`, which loads `BromBrom` directly via `RoutingConfiguration.Builder.build("BromBrom", ...)`.

#### Diagnostic Capabilities
* **Exact OsmAnd Reproduction:** Uses the compiled `.obf`, `routing.xml`, turn penalties, turn restrictions, and vehicle dimensions (`weight=0.5`, `height=1.6`, `length=3.0`, `width=1.5`) — prints turn-by-turn street names, highway classes, speed limits, distances, and real OSM way IDs.
* **One-Way Bottleneck Detection:** If OsmAnd returns no route, automatically runs Stage 1 undirected graph search (`nl_roads.gpkg` + `nl_roads_brom.gpkg`) to pinpoint reversed `oneway=yes` edges with direct OpenStreetMap URLs.
* **Graph Disconnection & Spatial Gap Analysis:** If the network is physically cut (C9 signs, `motorroad=yes`, missing `microcar=yes`), computes the minimum spatial gap in meters and lists candidate roads with restriction reasons (`C9_BLOCKED`, `MOTORROAD_YES`, `CYCLEWAY_NO_EXEMPTION`, etc.). Pass `--gap-only` to run gap analysis directly.

### Routing Ticket Triage & OsmAnd `routing.xml` Traps

Before editing [config/routing.xml](../config/routing.xml) for a user routing report, check two unknowns first:
1. **`Drukke wegen vermijden` state:** `profile_brombrom.json` does not reset `avoid_busy_roads`, so once toggled in OsmAnd it persists across `.osf` updates. Always reproduce with both `--avoid-busy` and default.
2. **Installed update date:** Confirm the user updated after the latest routing release before assuming current `HEAD` produced the screenshot.

When editing [config/routing.xml](../config/routing.xml), keep two OsmAnd engine rules in mind:
* **`obstacle` vs `obstacle_time`:** `<point attribute="obstacle">` controls **routing cost** (path selection, e.g. avoiding city traffic lights); `<point attribute="obstacle_time">` controls **ETA display only**.
* **Java vs C++ native parity:** Android and iOS run OsmAnd's native C++ router (`OsmAnd-core/src/Routing/RoutingConfiguration.cpp`). Before introducing non-trivial XML constructs (such as nested `<if>` conditions), verify support in `RoutingConfiguration.cpp`, not only in Java `OsmAndMapCreator`.


## Visual Inspection with QGIS

Use [QGIS](https://qgis.org/) (Free and Open Source GIS) to verify that the logic correctly identifies and splits roads.

### Setup
1.  **Background Map**: Add OpenStreetMap in the Browser panel under `XYZ Tiles > OpenStreetMap`.
2.  **Import Files**: Drag and drop the `.gpkg` files listed above into QGIS.
3.  **Coordinate System**: The data is in **RD New (EPSG:28992)**. If QGIS asks for a transformation operation, select the one for the "Netherlands - onshore" with the highest accuracy.
4.  **WSL Tip**: If you are running QGIS on Windows and the files are in WSL (`\\wsl.localhost\...`), SQLite/GeoPackage file locking may cause an "Invalid Data Source" error. **Copy the files to a native Windows folder** (e.g., Desktop) before opening.

### What to check
- **Snap Links (`debug_snaps`)**: Ensure the lines are short (usually < 5m). Long diagonal lines indicate signs snapped to the wrong parallel road or overpasses.
- **Way Splitting (Visual Identification)**: 
    1.  Open `analysis_snaps` Properties > **Symbology**.
    2.  At the **very top of the window**, click the dropdown (which defaults to **Single Symbol**) and change it to **Graduated**. (Do not confuse this with the "Symbol Layer Type" dropdown inside the marker settings).
    3.  Set **Value** to `ratio` and click **Classify** (located at the bottom of the classes list).
    4.  Signs with values near **0.5** sit in the middle of a segment and are prime candidates for verifying the splitting logic. Verify that the matching `debug_snaps` line targets the middle of a street segment.
- **Restricted Roads (`nl_roads_brom`)**: Overlay these on top of the map to see exactly which segments are fully forbidden for navigation.

## Continuous Integration
Tests are automatically executed on every push to the `develop` and `main` branches via GitHub Actions using `pytest`.
