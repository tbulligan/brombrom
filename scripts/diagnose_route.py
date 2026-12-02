#!/usr/bin/env python3
"""BromBrom Route Simulator (real OsmAnd engine) & No-Route Gap Diagnostics CLI."""
import argparse
import json
import math
import os
import shutil
import sqlite3
import subprocess
import sys

os.environ["PROJ_NETWORK"] = "OFF"

DEFAULT_OBF = "OsmAndMapCreator/NL_BromBrom_tagged.obf"
DEFAULT_ROUTING_XML = "config/routing.xml"
OSMAND_JAR = "tools/OsmAndMapCreator/OsmAndMapCreator.jar"
OSMAND_LIB = "tools/OsmAndMapCreator/lib/*"
JAVA_RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "OsmAndRouteCheck.java")

# Default vehicle dimensions matching scripts/generate_osmand_deploy.py (profile_brombrom.json)
DEFAULT_VEHICLE_PARAMS = {
    "weight": "0.5",
    "height": "1.6",
    "length": "3.0",
    "width": "1.5",
}


def osmand_router_available(obf_path=DEFAULT_OBF, routing_xml=DEFAULT_ROUTING_XML):
    return (
        shutil.which("java") is not None
        and os.path.exists(OSMAND_JAR)
        and os.path.exists(obf_path)
        and os.path.exists(routing_xml)
    )


def run_osmand_route(
    start,
    end,
    vias=None,
    avoid_busy_roads=False,
    obf_path=DEFAULT_OBF,
    routing_xml=DEFAULT_ROUTING_XML,
    extra_params=None,
    mode="complex",
):
    """Run OsmAnd's real RoutePlannerFrontEnd and return parsed route dict."""
    params = dict(DEFAULT_VEHICLE_PARAMS)
    if avoid_busy_roads:
        params["avoid_busy_roads"] = "true"
    if extra_params:
        params.update(extra_params)

    cmd = [
        "java", "-Xmx2G",
        "-cp", f"{OSMAND_JAR}:{OSMAND_LIB}",
        JAVA_RUNNER,
        obf_path,
        routing_xml,
        f"{start[0]},{start[1]}",
        f"{end[0]},{end[1]}",
        "--json",
        f"--mode={mode}",
    ]
    for lat, lon in (vias or []):
        cmd.append(f"via={lat},{lon}")
    for k, v in params.items():
        cmd.append(f"{k}={v}")

    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return json.loads(proc.stdout.strip())


def diagnose_gap(start_lat, start_lon, end_lat, end_lon):
    """Unweighted NetworkX reachability check to pinpoint one-way or C9/access gaps when OsmAnd finds no route."""
    if not os.path.exists("nl_roads.gpkg") or not os.path.exists("nl_roads_brom.gpkg"):
        print("Skipping gap analysis: nl_roads.gpkg / nl_roads_brom.gpkg not found.")
        return

    import geopandas as gpd
    import networkx as nx
    from scipy.spatial import cKDTree
    from shapely.geometry import box

    dist_deg = ((start_lat - end_lat) ** 2 + (start_lon - end_lon) ** 2) ** 0.5
    padding = max(0.015, min(0.05, dist_deg * 0.6))
    bbox = (
        min(start_lon, end_lon) - padding,
        min(start_lat, end_lat) - padding,
        max(start_lon, end_lon) + padding,
        max(start_lat, end_lat) + padding,
    )

    print("\n================ ROUTE GAP DIAGNOSTIC REPORT ================")
    gdf_raw = gpd.read_file("nl_roads.gpkg", bbox=bbox)
    with sqlite3.connect("nl_roads_brom.gpkg") as conn:
        tbl = conn.execute("SELECT table_name FROM gpkg_contents WHERE data_type='features'").fetchone()[0]
        blocked_ids = {str(r[0]) for r in conn.execute(f"SELECT osm_id FROM {tbl}")}

    if gdf_raw.empty:
        print("No road segments found in search area.")
        return

    G = nx.DiGraph()

    def node_key(coord):
        return (round(coord[1], 5), round(coord[0], 5))

    for row in gdf_raw.itertuples():
        osm_id = str(row.osm_id)
        geom = row.geometry
        if geom is None or geom.is_empty:
            continue
        highway = str(getattr(row, "highway", "") or "")
        other_tags = str(getattr(row, "other_tags", "") or "")

        if osm_id in blocked_ids or '"microcar"=>"no"' in other_tags:
            continue
        if highway in ("motorway", "motorway_link", "trunk", "trunk_link") or '"motorroad"=>"yes"' in other_tags:
            continue

        has_microcar_yes = '"microcar"=>"yes"' in other_tags
        never_path = highway in ("footway", "pedestrian", "bridleway", "steps")
        if not (has_microcar_yes and not never_path):
            if any(k in other_tags for k in (
                '"motor_vehicle"=>"no"', '"motorcar"=>"no"', '"access"=>"no"',
                '"motor_vehicle"=>"private"', '"motorcar"=>"private"', '"vehicle"=>"private"', '"access"=>"private"',
            )):
                continue
            if highway in ("cycleway", "footway", "path", "pedestrian", "bridleway", "steps"):
                continue

        coords = list(geom.coords)
        if len(coords) < 2:
            continue
        is_oneway = '"oneway"=>"yes"' in other_tags or '"junction"=>"roundabout"' in other_tags
        is_oneway_rev = '"oneway"=>"-1"' in other_tags
        attrs = {"osm_id": osm_id, "name": getattr(row, "name", None), "highway": highway}
        for i in range(len(coords) - 1):
            n1, n2 = node_key(coords[i]), node_key(coords[i + 1])
            if is_oneway_rev:
                G.add_edge(n2, n1, **attrs)
            elif is_oneway:
                G.add_edge(n1, n2, **attrs)
            else:
                G.add_edge(n1, n2, **attrs)
                G.add_edge(n2, n1, **attrs)

    if G.number_of_nodes() == 0:
        print("Graph has no routable nodes.")
        return

    start_node = min(G.nodes, key=lambda n: (n[0] - start_lat) ** 2 + (n[1] - start_lon) ** 2)
    end_node = min(G.nodes, key=lambda n: (n[0] - end_lat) ** 2 + (n[1] - end_lon) ** 2)

    if nx.has_path(G, start_node, end_node):
        print(
            "Raw GPKG graph IS connected — failure is likely a partial C9 way-split, "
            "turn restriction, vehicle dimension limit, or start/end snapped to a restricted ramp."
        )
        return

    # Stage 1: One-way bottleneck check
    G_undir = G.to_undirected()
    if nx.has_path(G_undir, start_node, end_node):
        undir_path = nx.shortest_path(G_undir, source=start_node, target=end_node)
        broken = []
        for i in range(len(undir_path) - 1):
            u, v = undir_path[i], undir_path[i + 1]
            if not G.has_edge(u, v):
                rev = G.get_edge_data(v, u)
                if rev:
                    broken.append((u, v, rev))
        if broken:
            print(f"Found {len(broken)} one-way bottleneck(s):")
            for idx, (u, v, info) in enumerate(broken, 1):
                wid = info["osm_id"]
                print(f"  {idx}. OSM Way {wid} ({info['highway']}) name='{info['name'] or '(unnamed)'}'")
                print(f"     https://www.openstreetmap.org/way/{wid}")
            return

    # Stage 2: Spatial gap check
    start_comp = list(nx.descendants(G, start_node) | {start_node})
    end_comp = list(nx.ancestors(G, end_node) | {end_node})
    cos_lat = math.cos(math.radians((start_node[0] + end_node[0]) / 2.0))
    tree = cKDTree([(n[0], n[1] * cos_lat) for n in end_comp])
    distances, indices = tree.query([(n[0], n[1] * cos_lat) for n in start_comp])
    min_idx = int(distances.argmin())
    a, b = start_comp[min_idx], end_comp[indices[min_idx]]
    gap_m = float(distances[min_idx]) * 111000
    print(f"Closest graph gap: {gap_m:.1f}m near ({(a[0] + b[0]) / 2:.5f}, {(a[1] + b[1]) / 2:.5f})")

    gap_box = box(min(a[1], b[1]) - 0.002, min(a[0], b[0]) - 0.002, max(a[1], b[1]) + 0.002, max(a[0], b[0]) + 0.002)
    gap_roads = gdf_raw[gdf_raw.geometry.intersects(gap_box)]
    for _, r in gap_roads.iterrows():
        wid = str(r["osm_id"])
        hway = str(r["highway"] or "")
        tags = str(r["other_tags"] or "")
        reasons = []
        if wid in blocked_ids:
            reasons.append("C9_BLOCKED")
        if hway in ("motorway", "motorway_link", "trunk", "trunk_link"):
            reasons.append(f"CLASS_BLOCKED({hway})")
        if '"motorroad"=>"yes"' in tags:
            reasons.append("MOTORROAD_YES")
        if '"microcar"=>"yes"' not in tags or hway in ("footway", "pedestrian", "bridleway", "steps"):
            if any(k in tags for k in ('"motor_vehicle"=>"no"', '"motorcar"=>"no"', '"access"=>"no"')):
                reasons.append("MOTOR_VEHICLE_NO")
            if hway in ("cycleway", "footway", "path", "pedestrian", "bridleway", "steps"):
                reasons.append(f"CYCLEWAY_NO_EXEMPTION({hway})")
        print(f"  - OSM Way {wid} ({hway}) '{r['name'] or '(unnamed)'}' | {', '.join(reasons) or 'DISCONNECTED'}")
        print(f"    https://www.openstreetmap.org/way/{wid}")
    print("=============================================================\n")


def parse_coord(raw):
    lat, lon = map(float, raw.split(","))
    return (lat, lon)


def main():
    parser = argparse.ArgumentParser(description="BromBrom OsmAnd Route Simulator & Gap Diagnostics CLI")
    parser.add_argument("--start", required=True, help="Start coordinates 'lat,lon'")
    parser.add_argument("--end", required=True, help="End coordinates 'lat,lon'")
    parser.add_argument("--via", action="append", default=[], help="Intermediate stop 'lat,lon' (repeatable)")
    parser.add_argument("--avoid-busy", "--scenic", dest="avoid_busy", action="store_true", help="Enable 'Drukke wegen vermijden'")
    parser.add_argument("--param", action="append", default=[], help="Extra routing.xml param 'key=val' (repeatable)")
    parser.add_argument("--obf", default=DEFAULT_OBF, help=f"Path to OBF map (default: {DEFAULT_OBF})")
    parser.add_argument("--routing-xml", default=DEFAULT_ROUTING_XML, help=f"Path to routing.xml (default: {DEFAULT_ROUTING_XML})")
    parser.add_argument("--mode", choices=("complex", "normal", "base"), default="complex", help="OsmAnd RouteCalculationMode (default: complex, matching Android/iOS)")
    parser.add_argument("--gap-only", action="store_true", help="Skip OsmAnd and run NetworkX gap analysis directly")
    args = parser.parse_args()

    try:
        start = parse_coord(args.start)
        end = parse_coord(args.end)
        vias = [parse_coord(v) for v in args.via]
    except Exception as e:
        print(f"Error parsing coordinates (expected 'lat,lon'): {e}", file=sys.stderr)
        sys.exit(1)

    if args.gap_only:
        pts = [start, *vias, end]
        for leg_a, leg_b in zip(pts, pts[1:]):
            diagnose_gap(leg_a[0], leg_a[1], leg_b[0], leg_b[1])
        return

    if not osmand_router_available(args.obf, args.routing_xml):
        print(
            f"Missing OsmAnd router prerequisites (java, {OSMAND_JAR}, {args.obf}, {args.routing_xml}).",
            file=sys.stderr,
        )
        sys.exit(1)

    extra_params = {}
    for item in args.param:
        k, sep, v = item.partition("=")
        extra_params[k] = v if sep else "true"

    result = run_osmand_route(
        start, end,
        vias=vias,
        avoid_busy_roads=args.avoid_busy,
        obf_path=args.obf,
        routing_xml=args.routing_xml,
        extra_params=extra_params,
        mode=args.mode,
    )

    if not result["valid"]:
        print(f"No route found by OsmAnd: {result['error']}")
        pts = [start, *vias, end]
        for leg_a, leg_b in zip(pts, pts[1:]):
            diagnose_gap(leg_a[0], leg_a[1], leg_b[0], leg_b[1])
        sys.exit(2)

    print(f"\n--- OsmAnd BromBrom Route (avoid_busy_roads={args.avoid_busy}, mode={args.mode}) ---")
    for seg in result["segments"]:
        print(
            f"  {seg['name']:<32} {seg['highway']:<14} max={seg['maxspeed']:<3} "
            f"dist={seg['distance_m']:7.1f}m osm={seg['osm_id']}"
        )
    print(f"\nTotal Distance : {result['distance_m'] / 1000.0:.2f} km")
    print(f"OsmAnd ETA     : {result['time_s'] / 60.0:.1f} min")


if __name__ == "__main__":
    main()
