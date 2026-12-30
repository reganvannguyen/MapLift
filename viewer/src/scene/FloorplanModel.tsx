import type { ThreeEvent } from "@react-three/fiber";
import { useCallback, useEffect, useMemo, useRef } from "react";
import * as THREE from "three";
import type { AmenityProperties, OpeningProperties, UnitProperties, VenueBundle } from "../types";
import {
  BUILDING_SLAB_DEPTH,
  CORRIDOR_SLAB_HEIGHT,
  VISUAL_HEIGHT_SCALE,
} from "./features";
import {
  buildEdgesGeometry,
  buildExtrudedPolygonalGeometries,
  geoPointToWorld,
  type VenueTransform,
} from "./geometry";

export { BUILDING_SLAB_DEPTH, CORRIDOR_SLAB_HEIGHT, VISUAL_HEIGHT_SCALE };

interface ExtrudedMeshData {
  key: string;
  geometry: THREE.ExtrudeGeometry;
  edges: THREE.EdgesGeometry;
}

interface UnitMeshItem extends ExtrudedMeshData {
  featureId: string;
  category: UnitProperties["category"];
  elevationM: number;
}

interface UnitStyle {
  color: string;
  edgeColor: string;
  opacity: number;
}

const UNIT_STYLES: Record<string, UnitStyle> = {
  anchor: { color: "#b6c8dc", edgeColor: "#1e2f42", opacity: 0.86 },
  kiosk: { color: "#ead7b5", edgeColor: "#6e502a", opacity: 0.92 },
  unoccupied: { color: "#e2e8f0", edgeColor: "#64748b", opacity: 0.72 },
  inline: { color: "#dbe4ee", edgeColor: "#33465c", opacity: 0.88 },
  room: { color: "#dbe4ee", edgeColor: "#33465c", opacity: 0.88 },
};

const STATE_STYLES: Record<"start" | "destination" | "selected" | "hovered", UnitStyle> = {
  start: { color: "#34d399", edgeColor: "#047857", opacity: 0.94 },
  destination: { color: "#fb7185", edgeColor: "#be123c", opacity: 0.94 },
  selected: { color: "#60a5fa", edgeColor: "#1d4ed8", opacity: 0.94 },
  hovered: { color: "#93c5fd", edgeColor: "#2563eb", opacity: 0.92 },
};

const AMENITY_COLORS: Record<string, string> = {
  food_court: "#d97706",
  restroom: "#7c3aed",
  info: "#0d9488",
  atm: "#059669",
  stairs: "#475569",
  elevator: "#2563eb",
};

const CLICK_DRAG_THRESHOLD_PX = 5;

type HighlightState = "start" | "destination" | "selected" | "hovered" | null;

function resolveHighlightState(
  featureId: string,
  hoveredId: string | null,
  selectedId: string | null,
  startId: string | null,
  destinationId: string | null,
): HighlightState {
  if (featureId === startId) return "start";
  if (featureId === destinationId) return "destination";
  if (featureId === selectedId) return "selected";
  if (featureId === hoveredId) return "hovered";
  return null;
}

function getUnitStyle(category: string, state: HighlightState): UnitStyle {
  if (state !== null) {
    return STATE_STYLES[state];
  }
  return UNIT_STYLES[category] ?? UNIT_STYLES.inline;
}

function getAmenityColor(category: string, state: HighlightState): string {
  if (state === "start") return "#059669";
  if (state === "destination") return "#e11d48";
  if (state === "selected") return "#2563eb";
  if (state === "hovered") return "#38bdf8";
  return AMENITY_COLORS[category] ?? "#6366f1";
}

function getEntranceColor(state: HighlightState): string {
  if (state === "start") return "#059669";
  if (state === "destination") return "#e11d48";
  if (state === "selected") return "#1d4ed8";
  if (state === "hovered") return "#38bdf8";
  return "#0284c7";
}

interface FloorplanModelProps {
  bundle: VenueBundle;
  transform: VenueTransform;
  wallOpacity?: number;
  hoveredId: string | null;
  selectedId: string | null;
  startId: string | null;
  destinationId: string | null;
  onHoverChange: (id: string | null) => void;
  onSelect: (id: string) => void;
}

export function FloorplanModel({
  bundle,
  transform,
  wallOpacity = 0.88,
  hoveredId,
  selectedId,
  startId,
  destinationId,
  onHoverChange,
  onSelect,
}: FloorplanModelProps) {
  const pointerDownRef = useRef<{ x: number; y: number } | null>(null);

  const { buildingItems, corridorItems, unitItems, entrances, amenities } = useMemo(() => {
    const elevationMap = new Map<string, number>();
    for (const lv of bundle.manifest.levels) {
      elevationMap.set(lv.id, lv.elevation_m);
    }

    const bItems: ExtrudedMeshData[] = [];
    for (const feat of bundle.building.features) {
      const geoms = buildExtrudedPolygonalGeometries(
        feat.geometry,
        BUILDING_SLAB_DEPTH,
        transform,
      );
      geoms.forEach((geometry, idx) => {
        bItems.push({
          key: `bldg-${feat.properties.id}-${idx}`,
          geometry,
          edges: buildEdgesGeometry(geometry, 25),
        });
      });
    }

    const cItems: Array<ExtrudedMeshData & { elevationM: number }> = [];
    for (const feat of bundle.level.features) {
      const walkable = feat.properties.walkable_area;
      if (!walkable || walkable.coordinates.length === 0) {
        continue;
      }
      const elev = feat.properties.elevation_m;
      const geoms = buildExtrudedPolygonalGeometries(walkable, CORRIDOR_SLAB_HEIGHT, transform);
      geoms.forEach((geometry, idx) => {
        cItems.push({
          key: `corr-${feat.properties.id}-${idx}`,
          geometry,
          edges: buildEdgesGeometry(geometry, 30),
          elevationM: elev,
        });
      });
    }

    const uItems: UnitMeshItem[] = [];
    for (const feat of bundle.unit.features) {
      const baseHeight = Math.max(0.5, feat.properties.height_m || 3.2);
      const height = baseHeight * VISUAL_HEIGHT_SCALE;
      const elev = elevationMap.get(feat.properties.level_id) ?? 0;
      const geoms = buildExtrudedPolygonalGeometries(feat.geometry, height, transform);
      geoms.forEach((geometry, idx) => {
        uItems.push({
          key: `unit-${feat.properties.id}-${idx}`,
          featureId: feat.properties.id,
          geometry,
          edges: buildEdgesGeometry(geometry, 24),
          category: feat.properties.category,
          elevationM: elev,
        });
      });
    }

    const entList: Array<{ key: string; props: OpeningProperties; pos: [number, number, number] }> =
      [];
    for (const feat of bundle.opening.features) {
      if (feat.properties.category !== "entrance") {
        continue;
      }
      const elev = elevationMap.get(feat.properties.level_id) ?? 0;
      const [x, y] = feat.geometry.coordinates;
      entList.push({
        key: feat.properties.id,
        props: feat.properties,
        pos: geoPointToWorld(x, y, elev + CORRIDOR_SLAB_HEIGHT, transform),
      });
    }

    const amList: Array<{ key: string; props: AmenityProperties; pos: [number, number, number] }> =
      [];
    for (const feat of bundle.amenity.features) {
      const elev = elevationMap.get(feat.properties.level_id) ?? 0;
      const [x, y] = feat.geometry.coordinates;
      amList.push({
        key: feat.properties.id,
        props: feat.properties,
        pos: geoPointToWorld(x, y, elev + CORRIDOR_SLAB_HEIGHT, transform),
      });
    }

    return {
      buildingItems: bItems,
      corridorItems: cItems,
      unitItems: uItems,
      entrances: entList,
      amenities: amList,
    };
  }, [bundle, transform]);

  useEffect(() => {
    return () => {
      for (const item of buildingItems) {
        item.geometry.dispose();
        item.edges.dispose();
      }
      for (const item of corridorItems) {
        item.geometry.dispose();
        item.edges.dispose();
      }
      for (const item of unitItems) {
        item.geometry.dispose();
        item.edges.dispose();
      }
    };
  }, [buildingItems, corridorItems, unitItems]);

  useEffect(() => {
    document.body.style.cursor = hoveredId ? "pointer" : "auto";
    return () => {
      document.body.style.cursor = "auto";
    };
  }, [hoveredId]);

  const handlePointerDown = useCallback((event: ThreeEvent<PointerEvent>) => {
    event.stopPropagation();
    pointerDownRef.current = { x: event.clientX, y: event.clientY };
  }, []);

  const makeClickHandler = useCallback(
    (featureId: string) => (event: ThreeEvent<MouseEvent>) => {
      event.stopPropagation();
      const down = pointerDownRef.current;
      if (down) {
        const moved = Math.hypot(event.clientX - down.x, event.clientY - down.y);
        if (moved > CLICK_DRAG_THRESHOLD_PX) {
          return;
        }
      }
      onSelect(featureId);
    },
    [onSelect],
  );

  const makeHoverOver = useCallback(
    (featureId: string) => (event: ThreeEvent<PointerEvent>) => {
      event.stopPropagation();
      onHoverChange(featureId);
    },
    [onHoverChange],
  );

  const makeHoverOut = useCallback(
    (featureId: string) => (event: ThreeEvent<PointerEvent>) => {
      event.stopPropagation();
      if (hoveredId === featureId) {
        onHoverChange(null);
      }
    },
    [hoveredId, onHoverChange],
  );

  return (
    <group name="maplift-floorplan">
      {/* Base building slab (y = -1.2 .. 0.0) */}
      <group rotation={[-Math.PI / 2, 0, 0]} position={[0, -BUILDING_SLAB_DEPTH, 0]}>
        {buildingItems.map((item) => (
          <group key={item.key}>
            <mesh geometry={item.geometry} receiveShadow>
              <meshStandardMaterial color="#e8e4da" roughness={0.95} metalness={0} />
            </mesh>
            <lineSegments geometry={item.edges}>
              <lineBasicMaterial color="#94a3b8" transparent opacity={0.75} />
            </lineSegments>
          </group>
        ))}
      </group>

      {/* Walkable indoor corridors (y = elev .. elev + 0.14) */}
      {corridorItems.map((item) => (
        <group
          key={item.key}
          rotation={[-Math.PI / 2, 0, 0]}
          position={[0, item.elevationM, 0]}
        >
          <mesh geometry={item.geometry} receiveShadow>
            <meshStandardMaterial
              color="#fdfcfa"
              roughness={0.88}
              metalness={0}
              polygonOffset
              polygonOffsetFactor={-1}
              polygonOffsetUnits={-1}
            />
          </mesh>
          <lineSegments geometry={item.edges}>
            <lineBasicMaterial color="#cbd5e1" transparent opacity={0.65} />
          </lineSegments>
        </group>
      ))}

      {/* Translucent extruded units with picking & state highlights */}
      {unitItems.map((item) => {
        const state = resolveHighlightState(
          item.featureId,
          hoveredId,
          selectedId,
          startId,
          destinationId,
        );
        const style = getUnitStyle(item.category, state);
        const isEmphasized = state !== null;
        const effectiveOpacity = isEmphasized
          ? Math.min(0.96, Math.max(0.55, wallOpacity + 0.08))
          : item.category === "unoccupied"
            ? Math.max(0.15, wallOpacity * 0.8)
            : item.category === "kiosk"
              ? Math.min(1, wallOpacity + 0.04)
              : wallOpacity;
        return (
          <group
            key={item.key}
            rotation={[-Math.PI / 2, 0, 0]}
            position={[0, item.elevationM + CORRIDOR_SLAB_HEIGHT, 0]}
          >
            <mesh
              geometry={item.geometry}
              castShadow
              receiveShadow
              onPointerOver={makeHoverOver(item.featureId)}
              onPointerOut={makeHoverOut(item.featureId)}
              onPointerDown={handlePointerDown}
              onClick={makeClickHandler(item.featureId)}
            >
              <meshStandardMaterial
                color={style.color}
                transparent={effectiveOpacity < 0.995}
                opacity={effectiveOpacity}
                roughness={isEmphasized ? 0.42 : 0.5}
                metalness={isEmphasized ? 0.08 : 0.04}
                depthWrite={effectiveOpacity >= 0.72}
                polygonOffset
                polygonOffsetFactor={1}
                polygonOffsetUnits={1}
              />
            </mesh>
            <lineSegments geometry={item.edges}>
              <lineBasicMaterial
                color={style.edgeColor}
                transparent
                opacity={isEmphasized ? 1 : 0.9}
              />
            </lineSegments>
          </group>
        );
      })}

      {/* Exterior entrance beacons */}
      {entrances.map(({ key, pos }) => {
        const state = resolveHighlightState(key, hoveredId, selectedId, startId, destinationId);
        const color = getEntranceColor(state);
        const scale =
          state === "start" || state === "destination" || state === "selected"
            ? 1.22
            : state === "hovered"
              ? 1.12
              : 1;
        return (
          <group
            key={key}
            position={pos}
            scale={[scale, scale, scale]}
            name={`entrance-${key}`}
            onPointerOver={makeHoverOver(key)}
            onPointerOut={makeHoverOut(key)}
            onPointerDown={handlePointerDown}
            onClick={makeClickHandler(key)}
          >
            <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.14, 0]}>
              <circleGeometry args={[3.6, 24]} />
              <meshBasicMaterial color={color} transparent opacity={0.28} />
            </mesh>
            <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.16, 0]}>
              <ringGeometry args={[2.9, 3.8, 24]} />
              <meshBasicMaterial color={color} side={THREE.DoubleSide} />
            </mesh>
            <mesh position={[0, 6.9, 0]}>
              <cylinderGeometry args={[0.5, 0.5, 13.5, 12]} />
              <meshStandardMaterial color={color} transparent opacity={0.85} roughness={0.32} />
            </mesh>
            <mesh position={[0, 15.2, 0]}>
              <octahedronGeometry args={[2.3, 0]} />
              <meshStandardMaterial color={color} roughness={0.26} metalness={0.14} />
            </mesh>
          </group>
        );
      })}

      {/* Indoor amenity markers */}
      {amenities.map(({ key, props, pos }) => {
        const state = resolveHighlightState(key, hoveredId, selectedId, startId, destinationId);
        const color = getAmenityColor(props.category, state);
        const scale =
          state === "start" || state === "destination" || state === "selected"
            ? 1.22
            : state === "hovered"
              ? 1.12
              : 1;
        return (
          <group
            key={key}
            position={pos}
            scale={[scale, scale, scale]}
            name={`amenity-${key}`}
            onPointerOver={makeHoverOver(key)}
            onPointerOut={makeHoverOut(key)}
            onPointerDown={handlePointerDown}
            onClick={makeClickHandler(key)}
          >
            <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.18, 0]}>
              <ringGeometry args={[2.0, 2.8, 24]} />
              <meshBasicMaterial color="#ffffff" side={THREE.DoubleSide} />
            </mesh>
            <mesh position={[0, 3.1, 0]}>
              <cylinderGeometry args={[1.8, 1.8, 6.0, 20]} />
              <meshStandardMaterial color={color} roughness={0.35} metalness={0.08} />
            </mesh>
            <mesh position={[0, 6.9, 0]}>
              <sphereGeometry args={[1.65, 16, 12]} />
              <meshStandardMaterial color={color} roughness={0.28} metalness={0.1} />
            </mesh>
          </group>
        );
      })}
    </group>
  );
}
