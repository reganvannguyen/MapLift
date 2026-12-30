import { describe, expect, it } from "vitest";
import opAmenity from "../../../data/processed/orchard-park/amenity.geojson?raw";
import opBuilding from "../../../data/processed/orchard-park/building.geojson?raw";
import opLevel from "../../../data/processed/orchard-park/level.geojson?raw";
import opManifest from "../../../data/processed/orchard-park/manifest.json?raw";
import opOpening from "../../../data/processed/orchard-park/opening.geojson?raw";
import opGraph from "../../../data/processed/orchard-park/routing_graph.json?raw";
import opUnit from "../../../data/processed/orchard-park/unit.geojson?raw";
import opVenue from "../../../data/processed/orchard-park/venue.geojson?raw";
import type { Position2D, VenueBundle } from "../types";
import {
  buildRoutingIndex,
  classifyTurn,
  computeRoute,
  findNearestLandmark,
  findNearestShortcut,
  generateTurnByTurnSteps,
  simplifyRouteIndices,
  type RouteResult,
} from "./index";

function makeUnitFeature(
  id: string,
  name: string,
  x0: number,
  y0: number,
  x1: number,
  y1: number,
  category = "inline",
) {
  return {
    type: "Feature" as const,
    geometry: {
      type: "Polygon" as const,
      coordinates: [
        [
          [x0, y0],
          [x1, y0],
          [x1, y1],
          [x0, y1],
          [x0, y0],
        ] as Position2D[],
      ],
    },
    properties: {
      id,
      feature_type: "unit" as const,
      level_id: "synth-l1",
      ordinal: 0,
      category,
      name,
      aliases: [],
      parent_unit_id: null,
      height_m: 3.2,
      confidence: 1,
      source: "manual_override" as const,
      review_status: "verified" as const,
      label_point: [(x0 + x1) * 0.5, (y0 + y1) * 0.5] as Position2D,
    },
  };
}

function makeWalkDistanceBundle(): VenueBundle {
  // Start at (0, 0).
  // Restroom A is only 12 m straight-line east at (12, 0), BUT behind a wall requiring a 110 m detour north.
  // Restroom B is 30 m straight-line west at (-30, 0), reachable directly via a 30 m hallway.
  return {
    manifest: {
      schema_version: "1.0.0",
      venue_id: "synth-dir",
      name: "Synth Directions Mall",
      units_of_measure: "meters",
      meters_per_pixel: 0.5,
      walking_speed_mps: 1.4,
      bounds_m: [-50, -50, 50, 60],
      geo_anchor: null,
      levels: [
        {
          id: "synth-l1",
          name: "Level 1",
          short_name: "L1",
          ordinal: 0,
          elevation_m: 0,
          ceiling_height_m: 4.5,
        },
      ],
      files: {
        venue: "venue.geojson",
        building: "building.geojson",
        level: "level.geojson",
        unit: "unit.geojson",
        opening: "opening.geojson",
        amenity: "amenity.geojson",
        routing_graph: "routing_graph.json",
      },
    },
    venue: { type: "FeatureCollection", features: [] },
    building: { type: "FeatureCollection", features: [] },
    level: { type: "FeatureCollection", features: [] },
    unit: {
      type: "FeatureCollection",
      features: [
        makeUnitFeature("u-start", "Start Store", -4, -10, 4, -2),
        makeUnitFeature("u-end", "End Store", 26, 22, 34, 30),
        makeUnitFeature("u-landmark", "Corner Coffee", 1, 22, 9, 30, "inline"),
        makeUnitFeature("u-kiosk", "Tiny Kiosk", 1, 18, 3, 20, "kiosk"),
      ],
    },
    opening: {
      type: "FeatureCollection",
      features: [
        {
          type: "Feature",
          geometry: { type: "Point", coordinates: [0, 0] },
          properties: {
            id: "o-start",
            feature_type: "opening",
            level_id: "synth-l1",
            ordinal: 0,
            category: "door",
            name: null,
            aliases: [],
            unit_id: "u-start",
            graph_node_id: "n-start",
          },
        },
        {
          type: "Feature",
          geometry: { type: "Point", coordinates: [30, 20] },
          properties: {
            id: "o-end",
            feature_type: "opening",
            level_id: "synth-l1",
            ordinal: 0,
            category: "door",
            name: null,
            aliases: [],
            unit_id: "u-end",
            graph_node_id: "n-end",
          },
        },
      ],
    },
    amenity: {
      type: "FeatureCollection",
      features: [
        {
          type: "Feature",
          geometry: { type: "Point", coordinates: [12, 0] },
          properties: {
            id: "amen-wc-close-wall",
            feature_type: "amenity",
            level_id: "synth-l1",
            ordinal: 0,
            category: "restroom",
            name: "East Restroom",
            aliases: [],
            accessible: true,
            graph_node_id: "n-wc-a",
          },
        },
        {
          type: "Feature",
          geometry: { type: "Point", coordinates: [-30, 0] },
          properties: {
            id: "amen-wc-walkable",
            feature_type: "amenity",
            level_id: "synth-l1",
            ordinal: 0,
            category: "restroom",
            name: "West Restroom",
            aliases: [],
            accessible: true,
            graph_node_id: "n-wc-b",
          },
        },
      ],
    },
    routingGraph: {
      schema_version: "1.0.0",
      venue_id: "synth-dir",
      units_of_measure: "meters",
      nodes: [
        { id: "n-start", level_id: "synth-l1", ordinal: 0, x: 0, y: 0, kind: "opening", connector_type: null, ref_id: "o-start" },
        { id: "n-mid-1", level_id: "synth-l1", ordinal: 0, x: 0, y: 10, kind: "corridor", connector_type: null, ref_id: null },
        { id: "n-corner", level_id: "synth-l1", ordinal: 0, x: 0, y: 20, kind: "corridor", connector_type: null, ref_id: null },
        { id: "n-end", level_id: "synth-l1", ordinal: 0, x: 30, y: 20, kind: "opening", connector_type: null, ref_id: "o-end" },
        { id: "n-detour", level_id: "synth-l1", ordinal: 0, x: 30, y: 50, kind: "corridor", connector_type: null, ref_id: null },
        { id: "n-wc-a", level_id: "synth-l1", ordinal: 0, x: 12, y: 0, kind: "amenity", connector_type: null, ref_id: "amen-wc-close-wall" },
        { id: "n-wc-b", level_id: "synth-l1", ordinal: 0, x: -30, y: 0, kind: "amenity", connector_type: null, ref_id: "amen-wc-walkable" },
      ],
      edges: [
        { source: "n-start", target: "n-mid-1", weight_m: 10, kind: "corridor", accessible: true },
        { source: "n-mid-1", target: "n-corner", weight_m: 10, kind: "corridor", accessible: true },
        { source: "n-corner", target: "n-end", weight_m: 30, kind: "corridor", accessible: true },
        // Long detour around wall to reach East Restroom (12 m straight line)
        { source: "n-end", target: "n-detour", weight_m: 30, kind: "corridor", accessible: true },
        { source: "n-detour", target: "n-wc-a", weight_m: 53.15, kind: "corridor", accessible: true },
        // Direct 30 m hallway to West Restroom
        { source: "n-start", target: "n-wc-b", weight_m: 30, kind: "corridor", accessible: true },
      ],
    },
  };
}

function loadOrchardParkBundle(): VenueBundle {
  return {
    manifest: JSON.parse(opManifest),
    venue: JSON.parse(opVenue),
    building: JSON.parse(opBuilding),
    level: JSON.parse(opLevel),
    unit: JSON.parse(opUnit),
    opening: JSON.parse(opOpening),
    amenity: JSON.parse(opAmenity),
    routingGraph: JSON.parse(opGraph),
  };
}

describe("geometric turn-by-turn directions", () => {
  it("classifies straight, slight, standard, and sharp left/right turns accurately", () => {
    // Heading North: (0,0) -> (0,10)
    expect(classifyTurn([0, 0], [0, 10], [0, 20])).toBe("straight");
    expect(classifyTurn([0, 0], [0, 10], [2, 20])).toBe("straight"); // ~11.3°
    expect(classifyTurn([0, 0], [0, 10], [-7, 20])).toBe("slight_left"); // ~35°
    expect(classifyTurn([0, 0], [0, 10], [7, 20])).toBe("slight_right"); // ~35°
    expect(classifyTurn([0, 0], [0, 10], [-10, 10])).toBe("turn_left"); // 90°
    expect(classifyTurn([0, 0], [0, 10], [10, 10])).toBe("turn_right"); // 90°
    expect(classifyTurn([0, 0], [0, 10], [-5, 0])).toBe("sharp_left"); // ~153°
    expect(classifyTurn([0, 0], [0, 10], [5, 0])).toBe("sharp_right"); // ~153°
  });

  it("absorbs < 3 m kiosk sidesteps and merges straight runs while summing exact distances", () => {
    const bundle = makeWalkDistanceBundle();
    const pts: Position2D[] = [
      [0, 0],
      [0, 10],
      [2.2, 12], // tiny kiosk sidestep (2.2 m off centerline)
      [0, 14],
      [0, 20],
      [15, 20], // straight segment split
      [30, 20],
    ];
    const kept = simplifyRouteIndices(pts, 3.2);
    expect(kept).toEqual([0, 4, 6]);

    let exactLen = 0;
    for (let i = 1; i < pts.length; i += 1) {
      exactLen += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
    }

    const fakeRoute: Extract<RouteResult, { status: "ok" }> = {
      status: "ok",
      startFeatureId: "u-start",
      endFeatureId: "u-end",
      startNodeId: "n-start",
      endNodeId: "n-end",
      nodeIds: [],
      pointsM: pts,
      totalDistanceM: exactLen,
      estimatedWalkSec: 38,
      solveTimeMs: 0.2,
      waypoints: [],
    };

    const steps = generateTurnByTurnSteps(bundle, fakeRoute, "Start Store", "End Store");
    expect(steps.map((s) => s.maneuver)).toEqual(["start", "turn_right", "arrive"]);
    expect(steps[1].instruction).toContain("Turn right");
    expect(steps[1].landmarkName).toBe("Corner Coffee");

    const sumDist = steps.reduce((acc, s) => acc + s.distanceM, 0);
    expect(Math.abs(sumDist - exactLen)).toBeLessThan(0.01);
  });

  it("excludes Start and Destination from landmark selection and prefers non-kiosk units", () => {
    const bundle = makeWalkDistanceBundle();
    const lm = findNearestLandmark([0, 20], bundle, new Set(["u-start", "u-end"]));
    expect(lm).toBe("Corner Coffee");

    const excludedAll = findNearestLandmark(
      [0, 20],
      bundle,
      new Set(["u-start", "u-end", "u-landmark", "u-kiosk"]),
    );
    expect(excludedAll).toBeNull();
  });

  it("picks the shortest real hallway walk distance for nearest restroom shortcut", () => {
    const bundle = makeWalkDistanceBundle();
    const index = buildRoutingIndex(bundle);

    const match = findNearestShortcut(bundle, index, "u-start", "restroom");
    expect(match).not.toBeNull();
    expect(match!.featureId).toBe("amen-wc-walkable");
    expect(match!.route.totalDistanceM).toBe(30);
  });

  it("produces landmark-aware steps and shortcut matches on the real Orchard Park Mall bundle", () => {
    const bundle = loadOrchardParkBundle();
    const index = buildRoutingIndex(bundle);
    expect(index.entranceIds.length).toBeGreaterThanOrEqual(2);

    const firstEnt = index.entranceIds[0];
    const lastEnt = index.entranceIds[index.entranceIds.length - 1];
    const route = computeRoute(bundle, index, firstEnt, lastEnt);
    expect(route.status).toBe("ok");
    if (route.status === "ok") {
      const steps = generateTurnByTurnSteps(bundle, route, "Entrance A", "Entrance B");
      expect(steps.length).toBeGreaterThanOrEqual(3);
      expect(steps[0].maneuver).toBe("start");
      expect(steps[steps.length - 1].maneuver).toBe("arrive");

      const sumDist = steps.reduce((acc, s) => acc + s.distanceM, 0);
      expect(Math.abs(sumDist - route.totalDistanceM)).toBeLessThan(0.5);
      expect(steps.some((s) => s.landmarkName !== null)).toBe(true);
    }

    const nearestAmenity = findNearestShortcut(bundle, index, firstEnt, "amenity");
    expect(nearestAmenity).not.toBeNull();
    expect(nearestAmenity!.route.totalDistanceM).toBeGreaterThan(0);

    const someUnitId = bundle.unit.features.find((f) =>
      index.featureToNodeIds.has(f.properties.id),
    )?.properties.id;
    expect(someUnitId).toBeDefined();
    const nearestEntrance = findNearestShortcut(bundle, index, someUnitId!, "entrance");
    expect(nearestEntrance).not.toBeNull();
    expect(index.entranceIds).toContain(nearestEntrance!.featureId);
  });
});
