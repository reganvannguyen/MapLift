import { describe, expect, it } from "vitest";
import opAmenity from "../../../data/processed/orchard-park/amenity.geojson?raw";
import opBuilding from "../../../data/processed/orchard-park/building.geojson?raw";
import opLevel from "../../../data/processed/orchard-park/level.geojson?raw";
import opManifest from "../../../data/processed/orchard-park/manifest.json?raw";
import opOpening from "../../../data/processed/orchard-park/opening.geojson?raw";
import opGraph from "../../../data/processed/orchard-park/routing_graph.json?raw";
import opUnit from "../../../data/processed/orchard-park/unit.geojson?raw";
import opVenue from "../../../data/processed/orchard-park/venue.geojson?raw";
import type { VenueBundle } from "../types";
import { buildRoutingIndex, computeRoute, findShortestPath, formatWalkDuration } from "./index";

function makeSyntheticBundle(): VenueBundle {
  return {
    manifest: {
      schema_version: "1.0.0",
      venue_id: "synth",
      name: "Synth Mall",
      units_of_measure: "meters",
      meters_per_pixel: 0.5,
      walking_speed_mps: 1.5,
      bounds_m: [0, 0, 100, 100],
      geo_anchor: null,
      levels: [
        {
          id: "synth-l1",
          name: "Main",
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
        {
          type: "Feature",
          geometry: {
            type: "Polygon",
            coordinates: [
              [
                [10, 10],
                [40, 10],
                [40, 30],
                [10, 30],
                [10, 10],
              ],
            ],
          },
          properties: {
            id: "unit-anchor",
            feature_type: "unit",
            level_id: "synth-l1",
            ordinal: 0,
            category: "anchor",
            name: "Big Anchor",
            aliases: [],
            parent_unit_id: null,
            height_m: 4.2,
            confidence: 1,
            source: "manual_override",
            review_status: "verified",
            label_point: [25, 20],
          },
        },
        {
          type: "Feature",
          geometry: {
            type: "Polygon",
            coordinates: [
              [
                [80, 80],
                [90, 80],
                [90, 90],
                [80, 90],
                [80, 80],
              ],
            ],
          },
          properties: {
            id: "unit-ext",
            feature_type: "unit",
            level_id: "synth-l1",
            ordinal: 0,
            category: "inline",
            name: "Exterior Clinic",
            aliases: [],
            parent_unit_id: null,
            height_m: 3.2,
            confidence: 1,
            source: "ocr",
            review_status: "confident",
            label_point: [85, 85],
          },
        },
      ],
    },
    opening: {
      type: "FeatureCollection",
      features: [
        {
          type: "Feature",
          geometry: { type: "Point", coordinates: [10, 20] },
          properties: {
            id: "open-anchor-west",
            feature_type: "opening",
            level_id: "synth-l1",
            ordinal: 0,
            category: "door",
            name: null,
            aliases: [],
            unit_id: "unit-anchor",
            graph_node_id: "n-west",
          },
        },
        {
          type: "Feature",
          geometry: { type: "Point", coordinates: [40, 20] },
          properties: {
            id: "open-anchor-east",
            feature_type: "opening",
            level_id: "synth-l1",
            ordinal: 0,
            category: "door",
            name: null,
            aliases: [],
            unit_id: "unit-anchor",
            graph_node_id: "n-east",
          },
        },
        {
          type: "Feature",
          geometry: { type: "Point", coordinates: [5, 20] },
          properties: {
            id: "open-ent-west",
            feature_type: "opening",
            level_id: "synth-l1",
            ordinal: 0,
            category: "entrance",
            name: "West Gate",
            aliases: [],
            unit_id: null,
            graph_node_id: "n-ent-west",
          },
        },
        {
          type: "Feature",
          geometry: { type: "Point", coordinates: [70, 20] },
          properties: {
            id: "open-ent-east",
            feature_type: "opening",
            level_id: "synth-l1",
            ordinal: 0,
            category: "entrance",
            name: "East Gate",
            aliases: [],
            unit_id: null,
            graph_node_id: "n-ent-east",
          },
        },
      ],
    },
    amenity: {
      type: "FeatureCollection",
      features: [
        {
          type: "Feature",
          geometry: { type: "Point", coordinates: [55, 20] },
          properties: {
            id: "amen-wc",
            feature_type: "amenity",
            level_id: "synth-l1",
            ordinal: 0,
            category: "restroom",
            name: "Restroom",
            aliases: [],
            accessible: true,
            graph_node_id: "n-wc",
          },
        },
      ],
    },
    routingGraph: {
      schema_version: "1.0.0",
      venue_id: "synth",
      units_of_measure: "meters",
      nodes: [
        { id: "n-ent-west", level_id: "synth-l1", ordinal: 0, x: 5, y: 20, kind: "entrance", connector_type: null, ref_id: "open-ent-west" },
        { id: "n-west", level_id: "synth-l1", ordinal: 0, x: 10, y: 20, kind: "opening", connector_type: null, ref_id: "open-anchor-west" },
        { id: "n-east", level_id: "synth-l1", ordinal: 0, x: 40, y: 20, kind: "opening", connector_type: null, ref_id: "open-anchor-east" },
        { id: "n-wc", level_id: "synth-l1", ordinal: 0, x: 55, y: 20, kind: "amenity", connector_type: null, ref_id: "amen-wc" },
        { id: "n-mid-top", level_id: "synth-l1", ordinal: 0, x: 60, y: 35, kind: "corridor", connector_type: null, ref_id: null },
        { id: "n-ent-east", level_id: "synth-l1", ordinal: 0, x: 70, y: 20, kind: "entrance", connector_type: null, ref_id: "open-ent-east" },
        { id: "n-iso", level_id: "synth-l1", ordinal: 0, x: 95, y: 95, kind: "corridor", connector_type: null, ref_id: null },
      ],
      edges: [
        { source: "n-ent-west", target: "n-west", weight_m: 5, kind: "door_connector", accessible: true },
        { source: "n-west", target: "n-east", weight_m: 50, kind: "corridor", accessible: true },
        { source: "n-east", target: "n-wc", weight_m: 15, kind: "corridor", accessible: true },
        // Short stairs edge vs longer accessible ramp
        { source: "n-wc", target: "n-ent-east", weight_m: 15, kind: "vertical_transition", accessible: false },
        { source: "n-wc", target: "n-mid-top", weight_m: 16, kind: "corridor", accessible: true },
        { source: "n-mid-top", target: "n-ent-east", weight_m: 18, kind: "corridor", accessible: true },
      ],
    },
  };
}

describe("client-side A* routing", () => {
  it("picks the shorter opening automatically for multi-door anchors", () => {
    const bundle = makeSyntheticBundle();
    const index = buildRoutingIndex(bundle);

    const toWest = computeRoute(bundle, index, "unit-anchor", "open-ent-west");
    expect(toWest.status).toBe("ok");
    if (toWest.status === "ok") {
      expect(toWest.startNodeId).toBe("n-west");
      expect(toWest.totalDistanceM).toBe(5);
    }

    const toWc = computeRoute(bundle, index, "unit-anchor", "amen-wc");
    expect(toWc.status).toBe("ok");
    if (toWc.status === "ok") {
      expect(toWc.startNodeId).toBe("n-east");
      expect(toWc.totalDistanceM).toBe(15);
    }
  });

  it("respects accessibleOnly filtering when stairs are marked inaccessible", () => {
    const bundle = makeSyntheticBundle();
    const index = buildRoutingIndex(bundle);

    const normal = findShortestPath(index, ["n-wc"], ["n-ent-east"]);
    expect(normal.found).toBe(true);
    expect(normal.totalDistanceM).toBe(15);

    const accessible = findShortestPath(index, ["n-wc"], ["n-ent-east"], {
      accessibleOnly: true,
    });
    expect(accessible.found).toBe(true);
    expect(accessible.totalDistanceM).toBe(34);
    expect(accessible.nodeIds).toContain("n-mid-top");
  });

  it("reports unreachable disconnected nodes cleanly", () => {
    const bundle = makeSyntheticBundle();
    const index = buildRoutingIndex(bundle);

    const res = findShortestPath(index, ["n-ent-west"], ["n-iso"]);
    expect(res.found).toBe(false);
    expect(res.nodeIds).toEqual([]);
  });

  it("flags exterior-only units and suggests the nearest mall entrance", () => {
    const bundle = makeSyntheticBundle();
    const index = buildRoutingIndex(bundle);

    const res = computeRoute(bundle, index, "open-ent-west", "unit-ext");
    expect(res.status).toBe("exterior_only");
    if (res.status === "exterior_only") {
      expect(res.whichEnd).toBe("end");
      expect(res.nearestEntranceId).toBe("open-ent-east");
      expect(res.message).toContain("Exterior Clinic");
    }
  });

  it("formats walk durations cleanly", () => {
    expect(formatWalkDuration(25)).toBe("< 1 min");
    expect(formatWalkDuration(120)).toBe("2 min");
    expect(formatWalkDuration(290)).toBe("5 min");
  });

  it("solves routes across the real Orchard Park Mall bundle in under 10 ms", () => {
    const bundle: VenueBundle = {
      manifest: JSON.parse(opManifest),
      venue: JSON.parse(opVenue),
      building: JSON.parse(opBuilding),
      level: JSON.parse(opLevel),
      unit: JSON.parse(opUnit),
      opening: JSON.parse(opOpening),
      amenity: JSON.parse(opAmenity),
      routingGraph: JSON.parse(opGraph),
    };
    const index = buildRoutingIndex(bundle);
    expect(index.entranceIds.length).toBeGreaterThanOrEqual(2);

    const firstEnt = index.entranceIds[0];
    const lastEnt = index.entranceIds[index.entranceIds.length - 1];
    const route = computeRoute(bundle, index, firstEnt, lastEnt);
    expect(route.status).toBe("ok");
    if (route.status === "ok") {
      expect(route.totalDistanceM).toBeGreaterThan(50);
      expect(route.solveTimeMs).toBeLessThan(10);
      expect(route.waypoints.length).toBeGreaterThanOrEqual(2);
    }
  });
});
