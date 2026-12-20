/**
 * TypeScript spatial data contracts matching docs/schema.md (schema version 1.0.0).
 *
 * All coordinates are expressed in local meters (1 unit = 1 meter, +X right / +Y up)
 * with an optional WGS84 geo_anchor for future GPS / WebXR / AR alignment.
 */

export type Position2D = [number, number];

export interface GeoJSONPoint {
  type: "Point";
  coordinates: Position2D;
}

export interface GeoJSONPolygon {
  type: "Polygon";
  coordinates: Position2D[][];
}

export interface GeoJSONMultiPolygon {
  type: "MultiPolygon";
  coordinates: Position2D[][][];
}

export type GeoJSONGeometry = GeoJSONPoint | GeoJSONPolygon | GeoJSONMultiPolygon;

export interface GeoJSONFeature<G extends GeoJSONGeometry, P> {
  type: "Feature";
  geometry: G;
  properties: P;
}

export interface GeoJSONFeatureCollection<G extends GeoJSONGeometry, P> {
  type: "FeatureCollection";
  features: GeoJSONFeature<G, P>[];
}

export interface GeoAnchor {
  lat: number;
  lon: number;
  bearing_deg: number;
}

export interface LevelManifestEntry {
  id: string;
  name: string;
  short_name: string;
  ordinal: number;
  elevation_m: number;
  ceiling_height_m: number;
}

export interface ManifestFiles {
  venue: string;
  building: string;
  level: string;
  unit: string;
  opening: string;
  amenity: string;
  routing_graph: string;
}

export interface VenueManifest {
  schema_version: string;
  venue_id: string;
  name: string;
  units_of_measure: "meters";
  meters_per_pixel: number;
  walking_speed_mps: number;
  bounds_m: [number, number, number, number];
  geo_anchor: GeoAnchor | null;
  levels: LevelManifestEntry[];
  files: ManifestFiles;
}

export type FeatureType = "venue" | "building" | "level" | "unit" | "opening" | "amenity";

export type UnitCategory =
  | "inline"
  | "anchor"
  | "kiosk"
  | "room"
  | "unoccupied"
  | "food_court"
  | "restroom"
  | "service"
  | string;

export type LabelSource = "ocr" | "nearby_label" | "manual_override" | "unlabeled";
export type ReviewStatus = "confident" | "needs_review" | "missing" | "verified";

export type GraphNodeKind = "corridor" | "opening" | "entrance" | "amenity" | "vertical_connector";
export type ConnectorType = "stairs" | "elevator" | "escalator";
export type GraphEdgeKind = "corridor" | "door_connector" | "vertical_transition";

export interface BaseFeatureProperties {
  id: string;
  feature_type: FeatureType;
  category: string;
  name: string | null;
  aliases: string[];
}

export interface VenueProperties extends BaseFeatureProperties {
  feature_type: "venue";
}

export interface BuildingProperties extends BaseFeatureProperties {
  feature_type: "building";
  venue_id: string;
}

export interface LevelProperties extends BaseFeatureProperties {
  feature_type: "level";
  building_id: string;
  short_name: string;
  ordinal: number;
  elevation_m: number;
  ceiling_height_m: number;
  walkable_area: GeoJSONMultiPolygon;
}

export interface UnitProperties extends BaseFeatureProperties {
  feature_type: "unit";
  level_id: string;
  ordinal: number;
  category: UnitCategory;
  parent_unit_id: string | null;
  height_m: number;
  confidence: number;
  source: LabelSource;
  review_status: ReviewStatus;
  label_point: Position2D;
}

export interface OpeningProperties extends BaseFeatureProperties {
  feature_type: "opening";
  level_id: string;
  ordinal: number;
  category: "door" | "entrance" | string;
  unit_id: string | null;
  graph_node_id: string;
}

export interface AmenityProperties extends BaseFeatureProperties {
  feature_type: "amenity";
  level_id: string;
  ordinal: number;
  category: "restroom" | "food_court" | "info" | "atm" | "stairs" | "elevator" | string;
  accessible: boolean;
  graph_node_id: string;
}

export type VenueCollection = GeoJSONFeatureCollection<
  GeoJSONPolygon | GeoJSONMultiPolygon,
  VenueProperties
>;
export type BuildingCollection = GeoJSONFeatureCollection<
  GeoJSONPolygon | GeoJSONMultiPolygon,
  BuildingProperties
>;
export type LevelCollection = GeoJSONFeatureCollection<
  GeoJSONPolygon | GeoJSONMultiPolygon,
  LevelProperties
>;
export type UnitCollection = GeoJSONFeatureCollection<
  GeoJSONPolygon | GeoJSONMultiPolygon,
  UnitProperties
>;
export type OpeningCollection = GeoJSONFeatureCollection<GeoJSONPoint, OpeningProperties>;
export type AmenityCollection = GeoJSONFeatureCollection<GeoJSONPoint, AmenityProperties>;

export interface GraphNode {
  id: string;
  level_id: string;
  ordinal: number;
  x: number;
  y: number;
  kind: GraphNodeKind;
  connector_type: ConnectorType | null;
  ref_id: string | null;
}

export interface GraphEdge {
  source: string;
  target: string;
  weight_m: number;
  kind: GraphEdgeKind;
  accessible: boolean;
}

export interface RoutingGraph {
  schema_version: string;
  venue_id: string;
  units_of_measure: "meters";
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export interface VenueBundle {
  manifest: VenueManifest;
  venue: VenueCollection;
  building: BuildingCollection;
  level: LevelCollection;
  unit: UnitCollection;
  opening: OpeningCollection;
  amenity: AmenityCollection;
  routingGraph: RoutingGraph;
}

export interface ViewerUrlParams {
  venue: string;
  from: string | null;
  to: string | null;
  embed: boolean;
}
