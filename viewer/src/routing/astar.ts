import type { GraphEdgeKind, GraphNode, Position2D, VenueBundle } from "../types";

export interface AdjacencyEdge {
  to: string;
  weightM: number;
  kind: GraphEdgeKind;
  accessible: boolean;
}

export interface RoutingIndex {
  nodesById: Map<string, GraphNode>;
  adjacency: Map<string, AdjacencyEdge[]>;
  featureToNodeIds: Map<string, string[]>;
  entranceIds: string[];
  entranceCoordsM: Map<string, Position2D>;
}

export interface PathSearchOptions {
  accessibleOnly?: boolean;
}

export interface RawPathResult {
  found: boolean;
  nodeIds: string[];
  totalDistanceM: number;
  solveTimeMs: number;
  startNodeId: string | null;
  endNodeId: string | null;
}

interface HeapItem {
  id: string;
  f: number;
}

class MinHeap {
  private data: HeapItem[] = [];

  get size(): number {
    return this.data.length;
  }

  push(item: HeapItem): void {
    this.data.push(item);
    this.siftUp(this.data.length - 1);
  }

  pop(): HeapItem | undefined {
    if (this.data.length === 0) return undefined;
    const top = this.data[0];
    const last = this.data.pop()!;
    if (this.data.length > 0) {
      this.data[0] = last;
      this.siftDown(0);
    }
    return top;
  }

  private siftUp(index: number): void {
    let i = index;
    while (i > 0) {
      const parent = (i - 1) >> 1;
      if (this.data[i].f >= this.data[parent].f) break;
      [this.data[i], this.data[parent]] = [this.data[parent], this.data[i]];
      i = parent;
    }
  }

  private siftDown(index: number): void {
    let i = index;
    const n = this.data.length;
    while (true) {
      const left = (i << 1) + 1;
      const right = left + 1;
      let smallest = i;
      if (left < n && this.data[left].f < this.data[smallest].f) smallest = left;
      if (right < n && this.data[right].f < this.data[smallest].f) smallest = right;
      if (smallest === i) break;
      [this.data[i], this.data[smallest]] = [this.data[smallest], this.data[i]];
      i = smallest;
    }
  }
}

function addMapping(map: Map<string, string[]>, key: string, nodeId: string): void {
  const existing = map.get(key);
  if (existing) {
    if (!existing.includes(nodeId)) {
      existing.push(nodeId);
    }
  } else {
    map.set(key, [nodeId]);
  }
}

export function buildRoutingIndex(bundle: VenueBundle): RoutingIndex {
  const nodesById = new Map<string, GraphNode>();
  const adjacency = new Map<string, AdjacencyEdge[]>();
  const featureToNodeIds = new Map<string, string[]>();
  const entranceIds: string[] = [];
  const entranceCoordsM = new Map<string, Position2D>();

  for (const node of bundle.routingGraph.nodes) {
    nodesById.set(node.id, node);
    adjacency.set(node.id, []);
  }

  for (const edge of bundle.routingGraph.edges) {
    const srcEdges = adjacency.get(edge.source);
    const dstEdges = adjacency.get(edge.target);
    if (!srcEdges || !dstEdges) continue;
    srcEdges.push({
      to: edge.target,
      weightM: edge.weight_m,
      kind: edge.kind,
      accessible: edge.accessible,
    });
    dstEdges.push({
      to: edge.source,
      weightM: edge.weight_m,
      kind: edge.kind,
      accessible: edge.accessible,
    });
  }

  for (const feat of bundle.opening.features) {
    const p = feat.properties;
    if (!p.graph_node_id || !nodesById.has(p.graph_node_id)) continue;
    addMapping(featureToNodeIds, p.id, p.graph_node_id);
    if (p.unit_id) {
      addMapping(featureToNodeIds, p.unit_id, p.graph_node_id);
    }
    if (p.category === "entrance") {
      entranceIds.push(p.id);
      entranceCoordsM.set(p.id, feat.geometry.coordinates);
    }
  }

  for (const feat of bundle.amenity.features) {
    const p = feat.properties;
    if (!p.graph_node_id || !nodesById.has(p.graph_node_id)) continue;
    addMapping(featureToNodeIds, p.id, p.graph_node_id);
  }

  return {
    nodesById,
    adjacency,
    featureToNodeIds,
    entranceIds,
    entranceCoordsM,
  };
}

/**
 * Multi-source, multi-target A* pathfinder with admissible Euclidean heuristic.
 * Automatically picks the shortest pair of openings for multi-door anchor stores.
 */
export function findShortestPath(
  index: RoutingIndex,
  startNodeIds: string[],
  goalNodeIds: string[],
  options: PathSearchOptions = {},
): RawPathResult {
  const t0 = performance.now();
  const validStarts = startNodeIds.filter((id) => index.nodesById.has(id));
  const validGoals = goalNodeIds.filter((id) => index.nodesById.has(id));

  if (validStarts.length === 0 || validGoals.length === 0) {
    return {
      found: false,
      nodeIds: [],
      totalDistanceM: 0,
      solveTimeMs: performance.now() - t0,
      startNodeId: null,
      endNodeId: null,
    };
  }

  const goalSet = new Set(validGoals);
  const goalCoords: Array<[number, number]> = validGoals.map((id) => {
    const n = index.nodesById.get(id)!;
    return [n.x, n.y];
  });

  // Check immediate overlap (e.g. two features sharing a node).
  for (const sId of validStarts) {
    if (goalSet.has(sId)) {
      return {
        found: true,
        nodeIds: [sId],
        totalDistanceM: 0,
        solveTimeMs: performance.now() - t0,
        startNodeId: sId,
        endNodeId: sId,
      };
    }
  }

  const heuristic = (nodeId: string): number => {
    const node = index.nodesById.get(nodeId)!;
    let best = Infinity;
    for (let i = 0; i < goalCoords.length; i += 1) {
      const [gx, gy] = goalCoords[i];
      const d = Math.hypot(node.x - gx, node.y - gy);
      if (d < best) best = d;
    }
    return best;
  };

  const accessibleOnly = options.accessibleOnly === true;
  const gScore = new Map<string, number>();
  const cameFrom = new Map<string, string>();
  const closed = new Set<string>();
  const heap = new MinHeap();

  for (const sId of validStarts) {
    gScore.set(sId, 0);
    heap.push({ id: sId, f: heuristic(sId) });
  }

  while (heap.size > 0) {
    const current = heap.pop()!;
    if (closed.has(current.id)) continue;

    if (goalSet.has(current.id)) {
      const nodeIds: string[] = [current.id];
      let cursor = current.id;
      while (cameFrom.has(cursor)) {
        cursor = cameFrom.get(cursor)!;
        nodeIds.push(cursor);
      }
      nodeIds.reverse();
      return {
        found: true,
        nodeIds,
        totalDistanceM: gScore.get(current.id) ?? 0,
        solveTimeMs: performance.now() - t0,
        startNodeId: nodeIds[0],
        endNodeId: nodeIds[nodeIds.length - 1],
      };
    }

    closed.add(current.id);
    const curG = gScore.get(current.id) ?? Infinity;
    const edges = index.adjacency.get(current.id);
    if (!edges) continue;

    for (let i = 0; i < edges.length; i += 1) {
      const edge = edges[i];
      if (accessibleOnly && !edge.accessible) continue;
      if (closed.has(edge.to)) continue;
      const tentativeG = curG + edge.weightM;
      const prevG = gScore.get(edge.to);
      if (prevG === undefined || tentativeG < prevG) {
        cameFrom.set(edge.to, current.id);
        gScore.set(edge.to, tentativeG);
        heap.push({ id: edge.to, f: tentativeG + heuristic(edge.to) });
      }
    }
  }

  return {
    found: false,
    nodeIds: [],
    totalDistanceM: 0,
    solveTimeMs: performance.now() - t0,
    startNodeId: null,
    endNodeId: null,
  };
}
