import type { Position2D, VenueBundle } from "../types";
import { findShortestPath, type PathSearchOptions, type RoutingIndex } from "./astar";
import { extractWaypoints, type RouteResult } from "./routeLookup";

export type ShortcutKind = "restroom" | "food_court" | "amenity" | "entrance";

export interface NearestFeatureMatch {
  featureId: string;
  route: Extract<RouteResult, { status: "ok" }>;
}

const RESTROOM_RE = /restroom|washroom|bathroom/i;
const FOOD_COURT_RE = /food\s*court|dining/i;

/**
 * Returns candidate feature IDs for quick navigation shortcuts from the loaded bundle.
 */
export function getShortcutCandidateIds(bundle: VenueBundle, kind: ShortcutKind): string[] {
  if (kind === "restroom") {
    return bundle.amenity.features
      .filter((f) => {
        const p = f.properties;
        if (!p.graph_node_id) return false;
        return p.category === "restroom" || RESTROOM_RE.test(p.name ?? "");
      })
      .map((f) => f.properties.id);
  }

  if (kind === "food_court") {
    const ids: string[] = [];
    for (const f of bundle.amenity.features) {
      const p = f.properties;
      if (!p.graph_node_id) continue;
      if (
        p.category === "food_court" ||
        FOOD_COURT_RE.test(p.name ?? "") ||
        p.aliases.some((a) => FOOD_COURT_RE.test(a))
      ) {
        ids.push(p.id);
      }
    }
    for (const f of bundle.unit.features) {
      const p = f.properties;
      if (
        p.category === "food_court" ||
        FOOD_COURT_RE.test(p.name ?? "") ||
        p.aliases.some((a) => FOOD_COURT_RE.test(a))
      ) {
        ids.push(p.id);
      }
    }
    return ids;
  }

  if (kind === "amenity") {
    return bundle.amenity.features
      .filter((f) => Boolean(f.properties.graph_node_id))
      .map((f) => f.properties.id);
  }

  return bundle.opening.features
    .filter((f) => f.properties.category === "entrance" && Boolean(f.properties.graph_node_id))
    .map((f) => f.properties.id);
}

/**
 * Runs a single multi-target A* pass over real walkable hallway distance to find the
 * closest reachable candidate feature from `fromFeatureId`.
 */
export function findNearestFeatureByWalk(
  bundle: VenueBundle,
  index: RoutingIndex,
  fromFeatureId: string,
  candidateIds: string[],
  options: PathSearchOptions = {},
): NearestFeatureMatch | null {
  const startNodes = index.featureToNodeIds.get(fromFeatureId) ?? [];
  if (startNodes.length === 0) {
    return null;
  }

  const nodeToFeatureId = new Map<string, string>();
  const goalNodes: string[] = [];
  const seenGoals = new Set<string>();

  for (const cid of candidateIds) {
    if (cid === fromFeatureId) continue;
    const nodes = index.featureToNodeIds.get(cid) ?? [];
    for (const nid of nodes) {
      if (!index.nodesById.has(nid)) continue;
      if (!nodeToFeatureId.has(nid)) {
        nodeToFeatureId.set(nid, cid);
      }
      if (!seenGoals.has(nid)) {
        seenGoals.add(nid);
        goalNodes.push(nid);
      }
    }
  }

  if (goalNodes.length === 0) {
    return null;
  }

  const raw = findShortestPath(index, startNodes, goalNodes, options);
  if (!raw.found || !raw.startNodeId || !raw.endNodeId) {
    return null;
  }

  const matchedFeatureId = nodeToFeatureId.get(raw.endNodeId);
  if (!matchedFeatureId) {
    return null;
  }

  const pointsM: Position2D[] = raw.nodeIds.map((nid) => {
    const node = index.nodesById.get(nid)!;
    return [node.x, node.y];
  });
  const walkSpeed = Math.max(0.5, bundle.manifest.walking_speed_mps || 1.35);
  const estimatedWalkSec = Math.max(5, Math.round(raw.totalDistanceM / walkSpeed));

  return {
    featureId: matchedFeatureId,
    route: {
      status: "ok",
      startFeatureId: fromFeatureId,
      endFeatureId: matchedFeatureId,
      startNodeId: raw.startNodeId,
      endNodeId: raw.endNodeId,
      nodeIds: raw.nodeIds,
      pointsM,
      totalDistanceM: raw.totalDistanceM,
      estimatedWalkSec,
      solveTimeMs: raw.solveTimeMs,
      waypoints: extractWaypoints(pointsM),
    },
  };
}

/**
 * Convenience wrapper returning the nearest reachable shortcut destination of the given kind.
 */
export function findNearestShortcut(
  bundle: VenueBundle,
  index: RoutingIndex,
  fromFeatureId: string,
  kind: ShortcutKind,
  options: PathSearchOptions = {},
): NearestFeatureMatch | null {
  const candidates = getShortcutCandidateIds(bundle, kind).filter((id) => id !== fromFeatureId);
  if (candidates.length === 0) {
    return null;
  }
  return findNearestFeatureByWalk(bundle, index, fromFeatureId, candidates, options);
}
