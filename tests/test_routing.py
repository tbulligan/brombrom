import xml.etree.ElementTree as ET
import pytest
from scripts.diagnose_route import osmand_router_available, run_osmand_route

requires_osmand = pytest.mark.skipif(
    not osmand_router_available(),
    reason="Compiled NL_BromBrom_tagged.obf and OsmAndMapCreator.jar are required for OsmAnd routing tests.",
)


def _road_names(result):
    return [s["name"].lower() for s in result["segments"] if s["name"] and s["name"] != "(unnamed)"]


@requires_osmand
def test_nijkerk_almere_routing():
    res = run_osmand_route((52.2300, 5.4950), (52.3680, 5.3090))
    assert res["valid"], f"No route found: {res['error']}"
    assert res["distance_m"] < 35000.0, f"Route took detour: {res['distance_m'] / 1000.0:.2f} km"
    names = _road_names(res)
    assert not any("zeedijk" in n for n in names), f"Route used restricted Zeedijk: {names}"


@requires_osmand
def test_aquamarijnweg_routing():
    # Dordrecht (Laan der Verenigde Naties) -> Mookhoek: must avoid C9-blocked Aquamarijnweg and use Kiltunnelweg exemption
    res = run_osmand_route((51.7950, 4.6600), (51.7546, 4.6046))
    assert res["valid"], f"Expected legal Kiltunnelweg route: {res['error']}"
    names = _road_names(res)
    assert not any("aquamarijnweg" in n for n in names), f"Route used C9-blocked Aquamarijnweg: {names}"
    assert any("kiltunnelweg" in n for n in names), f"Expected Kiltunnelweg microcar=yes tube: {names}"


@requires_osmand
def test_linda_polder_balanced_and_avoid_busy():
    # Avenhorn -> Purmerend (Linda's polder corridor)
    for avoid_busy in (False, True):
        res = run_osmand_route((52.607, 4.957), (52.505, 4.959), avoid_busy_roads=avoid_busy)
        assert res["valid"], f"No route found (avoid_busy={avoid_busy}): {res['error']}"
        names = _road_names(res)
        assert not any("middenweg" in n for n in names), f"Used 80km/h Middenweg (avoid_busy={avoid_busy}): {names}"
        assert any("zomerdijk" in n or "beets" in n for n in names), f"Expected polder route (avoid_busy={avoid_busy}): {names}"


@requires_osmand
def test_friesland_avoid_busy_bypasses_leeuwarden_without_polder_detours():
    # Franeker -> Dokkum: avoid_busy_roads must bypass downtown Leeuwarden via quiet northern corridor (in real COMPLEX mode)
    res_fd = run_osmand_route((53.18545, 5.49580), (53.3250, 6.0000), avoid_busy_roads=True)
    assert res_fd["valid"], f"No route found: {res_fd['error']}"
    names_fd = _road_names(res_fd)
    assert res_fd["distance_m"] < 50000.0, f"Excessive detour on Franeker->Dokkum: {res_fd['distance_m'] / 1000.0:.2f} km"
    for city_road in ("harlingerstraatweg", "dammelaan", "groeneweg", "westerplantage", "lekkumerweg"):
        assert not any(city_road in n for n in names_fd), f"Routed through Leeuwarden ({city_road}): {names_fd}"

    # Hitzum/Franeker -> Dokkum NE with intermediate stops in Menaam & Britsum:
    # must stay on northern rural corridor (no Ritsumasyl/Leeuwarden/Lekkum/Wyns COMPLEX loop and no Salverd/Zweins detour)
    res_vias = run_osmand_route(
        (53.165, 5.515),
        (53.340, 6.025),
        vias=[(53.214, 5.658), (53.252, 5.786)],
        avoid_busy_roads=True,
    )
    assert res_vias["valid"], f"No route found: {res_vias['error']}"
    names_vias = _road_names(res_vias)
    assert res_vias["distance_m"] < 57000.0, f"Detoured on Menaam/Britsum route: {res_vias['distance_m'] / 1000.0:.2f} km"
    for bad_road in ("dammelaan", "harlingerstraatweg", "lekkumerweg", "wyns", "sylsterdyk", "mieddyk", "salverderweg", "zweinserweg"):
        assert not any(bad_road in n for n in names_vias), f"Detour hit {bad_road}: {names_vias}"
    assert any("schalsumerweg" in n for n in names_vias), f"Expected direct Peins/Schalsumerweg: {names_vias}"
    assert any("zuidermiedweg" in n for n in names_vias), f"Expected northern Zuidermiedweg corridor: {names_vias}"

    # Slappeterp -> Franeker: quiet rural tertiary 80 km/h (Schalsumerweg) must not trigger Zweins/Salverd detour
    res_sf = run_osmand_route((53.21655, 5.63095), (53.18545, 5.49580), avoid_busy_roads=True)
    assert res_sf["valid"], f"No route found: {res_sf['error']}"
    names_sf = _road_names(res_sf)
    assert res_sf["distance_m"] < 12000.0, f"Detoured on Slappeterp->Franeker: {res_sf['distance_m'] / 1000.0:.2f} km"
    assert any("schalsumerweg" in n for n in names_sf), f"Expected direct Schalsumerweg: {names_sf}"
    assert not any("salverderweg" in n or "zweinserweg" in n for n in names_sf), f"Unnecessary Zweins/Salverd detour: {names_sf}"


def test_routing_xml_priority_and_access_invariants():
    root = ET.parse("config/routing.xml").getroot()
    profile = root.find("routingProfile[@name='BromBrom']")
    assert profile is not None
    assert profile.attrib.get("baseProfile") == "moped", "baseProfile must avoid official car/bicycle HH routing tables on iOS"

    # Pruned noisy/non-microcar toggles stay absent; relevant toggles stay present
    param_ids = {p.attrib.get("id") for p in profile.findall("parameter")}
    for removed in ("prefer_unpaved", "avoid_shuttle_train", "avoid_ice_roads_fords", "goods_restrictions", "avoid_4wd_only"):
        assert removed not in param_ids, f"Unexpected parameter: {removed}"
    for kept in ("avoid_busy_roads", "avoid_tunnels", "avoid_borders", "avoid_ferries", "avoid_unpaved", "avoid_toll", "avoid_low_emission_zone"):
        assert kept in param_ids, f"Missing expected parameter: {kept}"

    # Access invariants: cemt=brombrom isolation gate must be first; hard prohibitions must precede microcar=yes
    access_el = profile.find("way[@attribute='access']")
    first_child = list(access_el)[0]
    assert first_child.tag == "ifnot" and first_child.attrib == {"t": "cemt", "v": "brombrom"}
    assert [(s.tag, s.attrib) for s in first_child] == [("select", {"value": "-1"})]

    access_rules = [
        (elem.attrib.get("t"), elem.attrib.get("v"), elem.attrib.get("value"))
        for elem in access_el
        if elem.tag == "select"
    ]
    idx_microcar_yes = access_rules.index(("microcar", "yes", "1"))
    for tag in [
        ("microcar", "no", "-1"),
        ("osmand_change", "delete", "-1"),
        ("highway", "construction", "-1"),
        ("ford", "yes", "-1"),
        ("ice_road", "yes", "-1"),
        ("4wd_only", "yes", "-1"),
    ]:
        assert access_rules.index(tag) < idx_microcar_yes, f"{tag} must precede microcar=yes"

    # Penalty transition invariants: avoid_tunnels & gravel must precede highway classes
    pen_flat = []
    for elem in profile.find("way[@attribute='penalty_transition']"):
        if elem.tag == "select":
            pen_flat.append((None, elem.attrib.get("t"), elem.attrib.get("v")))
        elif elem.tag == "if":
            for sub in elem.findall("select"):
                pen_flat.append((elem.attrib.get("param"), sub.attrib.get("t"), sub.attrib.get("v")))
    assert pen_flat.index(("avoid_tunnels", "tunnel", "yes")) < pen_flat.index((None, "highway", "primary"))
    assert pen_flat.index((None, "surface", "gravel")) < pen_flat.index((None, "highway", "primary"))

    # Priority invariants (OsmAnd first-match top-to-bottom, supporting nested tag <if>)
    prio_flat = []

    def walk_prio(node, param=None, cond=None):
        for elem in node:
            if elem.tag == "select":
                prio_flat.append((param, cond, elem.attrib.get("t"), elem.attrib.get("v"), float(elem.attrib["value"])))
            elif elem.tag == "if":
                next_param = elem.attrib.get("param", param)
                next_cond = (elem.attrib["t"], elem.attrib["v"]) if "t" in elem.attrib else cond
                walk_prio(elem, next_param, next_cond)

    walk_prio(profile.find("way[@attribute='priority']"))

    def find_idx(param, t, v, cond=None):
        for i, (p, c, kt, kv, _) in enumerate(prio_flat):
            if p == param and c == cond and kt == t and kv == v:
                return i
        raise AssertionError(f"Missing rule ({param}, cond={cond}, {t}={v})")

    # 1. Balanced default 80 km/h and safety-monotonic avoid_busy_roads ladder (80 km/h always stricter than <=70 km/h)
    def_80 = prio_flat[find_idx(None, "maxspeed", "80")][4]
    ab_90 = prio_flat[find_idx("avoid_busy_roads", "maxspeed", "90")][4]
    ab_pri_80 = prio_flat[find_idx("avoid_busy_roads", "maxspeed", "80", cond=("highway", "primary"))][4]
    ab_pri_link_80 = prio_flat[find_idx("avoid_busy_roads", "maxspeed", "80", cond=("highway", "primary_link"))][4]
    ab_sec_80 = prio_flat[find_idx("avoid_busy_roads", "maxspeed", "80", cond=("highway", "secondary"))][4]
    ab_sec_link_80 = prio_flat[find_idx("avoid_busy_roads", "maxspeed", "80", cond=("highway", "secondary_link"))][4]
    ab_other_80 = prio_flat[find_idx("avoid_busy_roads", "maxspeed", "80")][4]
    ab_70 = prio_flat[find_idx("avoid_busy_roads", "maxspeed", "70")][4]
    ab_pri = prio_flat[find_idx("avoid_busy_roads", "highway", "primary")][4]
    ab_sec = prio_flat[find_idx("avoid_busy_roads", "highway", "secondary")][4]
    assert 0.5 <= def_80 <= 0.65, f"Default maxspeed=80 priority out of range: {def_80}"
    assert 0.1 <= ab_90 <= 0.2, f"avoid_busy_roads maxspeed=90 priority out of range: {ab_90}"
    assert 0.2 <= ab_pri_80 <= 0.3 and ab_pri_link_80 == ab_pri_80
    assert 0.25 <= ab_sec_80 <= 0.35 and ab_sec_link_80 == ab_sec_80
    assert 0.42 <= ab_other_80 <= 0.5, f"avoid_busy_roads rural 80 km/h out of range: {ab_other_80}"
    assert ab_90 < ab_pri_80 < ab_sec_80 < ab_other_80 < ab_70 < ab_pri < ab_sec, (
        f"Safety-monotonic ladder violated: 90={ab_90}, pri80={ab_pri_80}, sec80={ab_sec_80}, "
        f"other80={ab_other_80}, 70={ab_70}, pri={ab_pri}, sec={ab_sec}"
    )

    # 2. No >1.0 priority (45 km/h clamp causes 30 km/h urban bias)
    for param, cond, t, v, val in prio_flat:
        assert val <= 1.0, f"Priority > 1.0: ({param}, cond={cond}, {t}={v}, {val})"

    # 3. Strictest-first ordering checks (prevents shadowing & inversions)
    assert find_idx("avoid_tunnels", "tunnel", "yes") < find_idx(None, "maxspeed", "80")
    assert find_idx("avoid_busy_roads", "maxspeed", "90") < find_idx(None, "smoothness", "horrible")
    assert find_idx(None, "smoothness", "horrible") < find_idx("avoid_busy_roads", "maxspeed", "80", cond=("highway", "primary"))
    assert find_idx("avoid_busy_roads", "maxspeed", "80", cond=("highway", "primary")) < find_idx("avoid_busy_roads", "maxspeed", "80")
    assert find_idx("avoid_busy_roads", "maxspeed", "80", cond=("highway", "secondary")) < find_idx("avoid_busy_roads", "maxspeed", "80")
    assert find_idx("avoid_busy_roads", "maxspeed", "80") < find_idx("avoid_busy_roads", "maxspeed", "70")
    assert find_idx("avoid_busy_roads", "maxspeed", "70") < find_idx("avoid_busy_roads", "highway", "primary")
    assert find_idx("avoid_busy_roads", "highway", "primary") < find_idx("avoid_busy_roads", "highway", "secondary")
    assert find_idx(None, "smoothness", "horrible") < find_idx(None, "maxspeed", "60")
    assert find_idx(None, "surface", "unpaved") < find_idx(None, "smoothness", "bad")
    assert find_idx(None, "surface", "unpaved") < find_idx("avoid_busy_roads", "highway", "primary")
    assert find_idx(None, "surface", "unpaved") < find_idx("avoid_busy_roads", "highway", "secondary")
    assert find_idx(None, "maxspeed", "80") < find_idx(None, "smoothness", "bad")
    assert find_idx(None, "surface", "unpaved") < find_idx(None, "maxspeed", "60")
    assert find_idx(None, "highway", "living_street") < find_idx(None, "maxspeed", "60")
    assert find_idx(None, "highway", "service") < find_idx(None, "maxspeed", "60")
    assert find_idx(None, "surface", "cobblestone") < find_idx("avoid_busy_roads", "maxspeed", "60")
    assert find_idx(None, "surface", "cobblestone") < find_idx(None, "maxspeed", "60")

    # 4. Traffic signals routing cost (obstacle) bumped under avoid_busy_roads and evaluated before default
    obs_rules = []
    for elem in profile.find("point[@attribute='obstacle']"):
        if elem.tag == "select":
            obs_rules.append((None, elem.attrib.get("t"), elem.attrib.get("v"), float(elem.attrib["value"])))
        elif elem.tag == "if":
            for sub in elem.findall("select"):
                obs_rules.append((elem.attrib.get("param"), sub.attrib.get("t"), sub.attrib.get("v"), float(sub.attrib["value"])))
    ab_sig = [(i, v) for i, (p, kt, kv, v) in enumerate(obs_rules) if p == "avoid_busy_roads" and kt == "highway" and kv == "traffic_signals"]
    def_sig = [(i, v) for i, (p, kt, kv, v) in enumerate(obs_rules) if p is None and kt == "highway" and kv == "traffic_signals"]
    assert ab_sig and def_sig, f"Missing traffic_signals obstacle rules: {ab_sig} vs {def_sig}"
    assert ab_sig[0][0] < def_sig[0][0], "avoid_busy_roads traffic_signals obstacle rule must precede default"
    assert ab_sig[0][1] > def_sig[0][1], f"Expected higher avoid_busy_roads traffic_signals obstacle: {ab_sig} vs {def_sig}"
