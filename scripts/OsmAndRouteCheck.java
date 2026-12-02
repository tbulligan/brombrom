import java.io.*;
import java.util.*;
import net.osmand.binary.*;
import net.osmand.data.LatLon;
import net.osmand.router.*;

/**
 * Runs OsmAnd's real RoutePlannerFrontEnd against a compiled BromBrom OBF + routing.xml.
 * Invoked directly via JDK 17+ single-file source launcher:
 *   java -Xmx2G -cp "tools/OsmAndMapCreator/OsmAndMapCreator.jar:tools/OsmAndMapCreator/lib/*" \
 *     scripts/OsmAndRouteCheck.java <obf> <routing.xml> <startLat,lon> <endLat,lon> [--json] [--mode=complex|normal|base] [via=lat,lon ...] [key=val ...]
 */
public class OsmAndRouteCheck {
    private static final long BROMBROM_ID_OFFSET = 50_000_000_000L;

    private static String jsonStr(String s) {
        if (s == null) return "null";
        StringBuilder sb = new StringBuilder("\"");
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '\\') sb.append("\\\\");
            else if (c == '"') sb.append("\\\"");
            else if (c == '\n') sb.append("\\n");
            else if (c == '\r') sb.append("\\r");
            else if (c == '\t') sb.append("\\t");
            else if (c < 0x20) sb.append(String.format("\\u%04x", (int) c));
            else sb.append(c);
        }
        return sb.append('"').toString();
    }

    private static LatLon parseLatLon(String raw) {
        String[] parts = raw.split(",");
        return new LatLon(Double.parseDouble(parts[0].trim()), Double.parseDouble(parts[1].trim()));
    }

    public static void main(String[] args) throws Exception {
        if (args.length < 4) {
            System.err.println("Usage: OsmAndRouteCheck <obf> <routing.xml> <startLat,lon> <endLat,lon> [--json] [--mode=complex|normal|base] [via=lat,lon ...] [key=val ...]");
            System.exit(1);
        }
        File obfFile = new File(args[0]);
        File xmlFile = new File(args[1]);
        LatLon start = parseLatLon(args[2]);
        LatLon end = parseLatLon(args[3]);

        boolean jsonOut = false;
        RoutePlannerFrontEnd.RouteCalculationMode calcMode = RoutePlannerFrontEnd.RouteCalculationMode.COMPLEX;
        Map<String, String> params = new LinkedHashMap<>();
        List<LatLon> intermediates = new ArrayList<>();
        for (int i = 4; i < args.length; i++) {
            if ("--json".equals(args[i])) {
                jsonOut = true;
            } else if (args[i].startsWith("--mode=")) {
                String rawMode = args[i].substring(7).toUpperCase(Locale.US);
                try {
                    calcMode = RoutePlannerFrontEnd.RouteCalculationMode.valueOf(rawMode);
                } catch (IllegalArgumentException ex) {
                    System.err.println("Invalid mode '" + rawMode + "' (expected complex, normal, or base)");
                    System.exit(1);
                }
            } else if (args[i].startsWith("--")) {
                System.err.println("Unknown flag: " + args[i]);
                System.exit(1);
            } else if (args[i].startsWith("via=")) {
                intermediates.add(parseLatLon(args[i].substring(4)));
            } else {
                String[] kv = args[i].split("=", 2);
                params.put(kv[0], kv.length > 1 ? kv[1] : "true");
            }
        }

        // Redirect OsmAnd's internal System.out route diagnostics to stderr so stdout stays clean.
        PrintStream out = System.out;
        System.setOut(System.err);

        RoutingConfiguration.Builder builder;
        try (InputStream is = new FileInputStream(xmlFile)) {
            builder = RoutingConfiguration.parseFromInputStream(is);
        }
        RoutingConfiguration.RoutingMemoryLimits mem = new RoutingConfiguration.RoutingMemoryLimits(512, 512);
        RoutingConfiguration cfg = builder.build("BromBrom", mem, params);

        RouteResultPreparation.RouteCalcResult res = null;
        String searchError = null;
        try (RandomAccessFile raf = new RandomAccessFile(obfFile, "r")) {
            BinaryMapIndexReader reader = new BinaryMapIndexReader(raf, obfFile);
            try {
                RoutePlannerFrontEnd planner = new RoutePlannerFrontEnd();
                planner.setUseFastRecalculation(false);
                RoutingContext ctx = planner.buildRoutingContext(
                    cfg, null, new BinaryMapIndexReader[]{reader},
                    calcMode
                );
                res = planner.searchRoute(ctx, start, end, intermediates.isEmpty() ? null : intermediates);
            } catch (RuntimeException ex) {
                searchError = ex.getMessage() != null ? ex.getMessage() : ex.toString();
            } finally {
                reader.close();
            }
        }

        if (res == null || !res.isCorrect()) {
            String err = searchError != null ? searchError : (res.getError() != null ? res.getError() : "No route found");
            if (jsonOut) {
                out.println("{\"valid\":false,\"error\":" + jsonStr(err) + ",\"distance_m\":0,\"time_s\":0,\"segments\":[]}");
            } else {
                out.println("INVALID: " + err);
            }
            return;
        }

        List<RouteSegmentResult> segs = res.getList();
        double totalDist = 0.0;
        double totalTime = 0.0;
        List<String[]> merged = new ArrayList<>();
        String lastName = null, lastHw = null;
        int lastSpeed = -1;
        long lastOsmId = 0;
        double runDist = 0.0;

        for (RouteSegmentResult seg : segs) {
            totalDist += seg.getDistance();
            totalTime += seg.getSegmentTime();
            RouteDataObject obj = seg.getObject();
            String name = obj.getName();
            if (name == null || name.isEmpty()) name = "(unnamed)";
            String hw = obj.getHighway() != null ? obj.getHighway() : "";
            int sp = Math.round(obj.getMaximumSpeed(seg.isForwardDirection()) * 3.6f);
            long rawId = obj.getId() >> 6;
            long osmId = rawId >= BROMBROM_ID_OFFSET ? rawId - BROMBROM_ID_OFFSET : rawId;

            if (!name.equals(lastName) || !hw.equals(lastHw) || sp != lastSpeed) {
                if (lastName != null) {
                    merged.add(new String[]{lastName, lastHw, String.valueOf(lastSpeed), String.format(Locale.US, "%.1f", runDist), String.valueOf(lastOsmId)});
                }
                lastName = name;
                lastHw = hw;
                lastSpeed = sp;
                lastOsmId = osmId;
                runDist = seg.getDistance();
            } else {
                runDist += seg.getDistance();
            }
        }
        if (lastName != null) {
            merged.add(new String[]{lastName, lastHw, String.valueOf(lastSpeed), String.format(Locale.US, "%.1f", runDist), String.valueOf(lastOsmId)});
        }

        if (jsonOut) {
            StringBuilder sb = new StringBuilder();
            sb.append(String.format(Locale.US,
                "{\"valid\":true,\"error\":null,\"distance_m\":%.1f,\"time_s\":%.1f,\"raw_segments\":%d,\"segments\":[",
                totalDist, totalTime, segs.size()));
            for (int i = 0; i < merged.size(); i++) {
                String[] m = merged.get(i);
                if (i > 0) sb.append(',');
                sb.append("{\"name\":").append(jsonStr(m[0]))
                  .append(",\"highway\":").append(jsonStr(m[1]))
                  .append(",\"maxspeed\":").append(m[2])
                  .append(",\"distance_m\":").append(m[3])
                  .append(",\"osm_id\":").append(m[4]).append('}');
            }
            sb.append("]}");
            out.println(sb.toString());
        } else {
            for (String[] m : merged) {
                out.printf(Locale.US, "  %-32s %-14s max=%-3s dist=%7sm osm=%s%n", m[0], m[1], m[2], m[3], m[4]);
            }
            out.printf(Locale.US, "TOTAL: %.2f km, %.1f min (segments=%d, params=%s)%n",
                totalDist / 1000.0, totalTime / 60.0, segs.size(), params);
        }
    }
}
