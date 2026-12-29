import { useEffect, useMemo } from "react";
import * as THREE from "three";
import type { AmenityProperties, OpeningProperties, UnitProperties, VenueBundle } from "../types";
import {
  buildEdgesGeometry,
  buildExtrudedPolygonalGeometries,
  geoPointToWorld,
  type VenueTransform,
} from "./geometry";

interface ExtrudedMeshData {
  key: string;
  geometry: THREE.ExtrudeGeometry;
  edges: THREE.EdgesGeometry;
}

interface UnitMeshItem extends ExtrudedMeshData {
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

const AMENITY_COLORS: Record<string, string> = {
  food_court: "#d97706",
  restroom: "#7c3aed",
  info: "#0d9488",
  atm: "#059669",
  stairs: "#475569",
  elevator: "#2563eb",
};

/**
 * Visual vertical exaggeration so walls read with crisp architectural depth across
 * a 400+ m mall overview while exported `height_m` remains true 1:1 metric scale.
 */
export const VISUAL_HEIGHT_SCALE = 2.8;
const CORRIDOR_SLAB_HEIGHT = 0.14;
const BUILDING_SLAB_DEPTH = 1.2;

function getUnitStyle(category: string): UnitStyle {
  return UNIT_STYLES[category] ?? UNIT_STYLES.inline;
}

function getAmenityColor(category: string): string {
  return AMENITY_COLORS[category] ?? "#6366f1";
}

interface FloorplanModelProps {
  bundle: VenueBundle;
  transform: VenueTransform;
}

export function FloorplanModel({ bundle, transform }: FloorplanModelProps) {
  const { buildingItems, corridorItems, unitItems, levelElevationMap, entrances, amenities } =
    useMemo(() => {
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
        levelElevationMap: elevationMap,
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

  void levelElevationMap;

  return (
    <group name="maplift-floorplan">
      {/* Base building slab (y = -0.3 .. 0.0) */}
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

      {/* Walkable indoor corridors (y = elev .. elev + 0.08) */}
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

      {/* Translucent extruded units with crisp CAD edge linework */}
      {unitItems.map((item) => {
        const style = getUnitStyle(item.category);
        return (
          <group
            key={item.key}
            rotation={[-Math.PI / 2, 0, 0]}
            position={[0, item.elevationM + CORRIDOR_SLAB_HEIGHT, 0]}
          >
            <mesh geometry={item.geometry} castShadow receiveShadow>
              <meshStandardMaterial
                color={style.color}
                transparent
                opacity={style.opacity}
                roughness={0.5}
                metalness={0.04}
                depthWrite
                polygonOffset
                polygonOffsetFactor={1}
                polygonOffsetUnits={1}
              />
            </mesh>
            <lineSegments geometry={item.edges}>
              <lineBasicMaterial color={style.edgeColor} transparent opacity={0.9} />
            </lineSegments>
          </group>
        );
      })}

      {/* Exterior entrance beacons */}
      {entrances.map(({ key, pos }) => (
        <group key={key} position={pos} name={`entrance-${key}`}>
          <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.14, 0]}>
            <circleGeometry args={[3.6, 24]} />
            <meshBasicMaterial color="#0284c7" transparent opacity={0.28} />
          </mesh>
          <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.16, 0]}>
            <ringGeometry args={[2.9, 3.8, 24]} />
            <meshBasicMaterial color="#0369a1" side={THREE.DoubleSide} />
          </mesh>
          <mesh position={[0, 6.9, 0]}>
            <cylinderGeometry args={[0.5, 0.5, 13.5, 12]} />
            <meshStandardMaterial color="#0284c7" transparent opacity={0.8} roughness={0.35} />
          </mesh>
          <mesh position={[0, 15.2, 0]}>
            <octahedronGeometry args={[2.3, 0]} />
            <meshStandardMaterial color="#0284c7" roughness={0.28} metalness={0.12} />
          </mesh>
        </group>
      ))}

      {/* Indoor amenity markers */}
      {amenities.map(({ key, props, pos }) => {
        const color = getAmenityColor(props.category);
        return (
          <group key={key} position={pos} name={`amenity-${key}`}>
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
