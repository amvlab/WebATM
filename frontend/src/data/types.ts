// Core simulation data
export interface SimInfo {
    speed: number;
    simdt: number;
    simt: number;
    simutc: string;
    ntraf: number;
    state: number;
    scenname: string;
    sender_id: string;
}

/**
 * Generic entity data structure
 * Base interface for all moving entities (aircraft, birds, drones, vehicles, etc.)
 */
export interface EntityData {
    id: string[];           // Entity identifiers
    lat: number[];          // Latitudes
    lon: number[];          // Longitudes
    alt: number[];          // Altitudes
    trk: number[];          // Track/heading angles
    vs: number[];           // Vertical speeds
    rpz?: number[];         // Radius of Protected Zone (in meters) - optional, applies to any entity type
}

/**
 * Aircraft-specific data
 * Extends EntityData with aircraft-specific properties
 */
export interface AircraftData extends EntityData {
    simt?: number;          // Sim time the frame was sampled at (seconds)
    tas: number[];          // True Airspeed
    cas?: number[];         // Calibrated Airspeed (optional - may not be sent by backend yet)
    gs?: number[];          // Ground Speed (optional - may not be sent by backend yet)
    actype?: string[];
    inconf: boolean[];      // In conflict status
    tcpamax: number[];      // Time to closest point of approach
    nconf_cur: number;      // Current number of conflicts
    nconf_tot: number;      // Total conflicts detected
    nlos_cur: number;       // Current number of loss of separation events
    nlos_tot: number;       // Total loss of separation events
}

export interface RouteData {
    acid: string;
    iactwp: number;
    aclat: number;
    aclon: number;
    wplat: number[];
    wplon: number[];
    wpalt: number[];
    wpspd: number[];
    wpname: string[];
  }

//   Command and Control Types
export interface CommandResult {
    success: boolean;
    command: string;
  }

  // TODO: standardise with other commands
export interface McreCommand {
    args: string;
    bbox?: number[]
  }
export interface Command {
    command: string;
  }

/**
 * Command dictionary mapping command names to their argument descriptions
 * Example: {'CRE': 'acid,type,lat,lon,hdg,alt,spd', 'HELP': 'cmd,subcmd'}
 */
export interface CommandDict {
  [commandName: string]: string;
}

/**
 * Command dictionary data received from backend via WebSocket
 */
export interface CommandDictData {
  cmddict: CommandDict;
}


//   Network and Connection Types

/**
 * Individual node data structure
 */
export interface NodeData {
  node_num: number;
  status: string;
  time: string;
  server_id_hex?: string;
  server_id?: string;
  [key: string]: unknown;
}

/**
 * Server information
 */
export interface ServerData {
  server_id: string;
  [key: string]: unknown;
}

/**
 * Complete node information from backend
 */
export interface NodeInfo {
  total_nodes: number;
  active_node: string | null;
  nodes: {
    [nodeId: string]: NodeData;
  };
  servers: {
    [serverId: string]: ServerData;
  };
}
export interface ConnectionStatus {
  connected: boolean;
  server: string;
  timestamp: number;
}

/**
 * Detail payload for the `serverStatusUpdate` CustomEvent dispatched on
 * `document`. The event-name-to-payload mapping lives in the
 * DocumentEventMap augmentation in types/globals.d.ts.
 */
export interface ServerStatusUpdateDetail {
  status: ServerStatus;
  message: string;
}

export interface ServerConfig {
  host: string;
  port: number;
  timeout?: number;
}

//   UI and Visualization Types

/**
 * Server data format for polygon shapes (POLY/POLYALT commands)
 * This is how the BlueSky proxy sends polygon data to the client
 */
export interface PolyData {
  name: string;
  lat: number[];
  lon: number[];
  color?: string | number[];  // BlueSky COLOUR sends [r, g, b] 0-255 arrays
  top?: number;      // Top altitude in metres (POLYALT/BOX/CIRCLE; amvlab BlueSky only)
  bottom?: number;   // Bottom altitude in metres (POLYALT/BOX/CIRCLE; amvlab BlueSky only)
}

/**
 * Server data format for polyline shapes (POLYLINE commands)
 * This is how the BlueSky proxy sends polyline data to the client
 */
export interface PolylineData {
  name: string;
  lat: number[];
  lon: number[];
  color?: string | number[];  // BlueSky COLOUR sends [r, g, b] 0-255 arrays
  width?: number;
}

// Client-side shape type system for rendering

/**
 * Shape type enum - extensible for future shape types
 */
export type ShapeType = 'polygon' | 'polyline' | 'circle' | 'rectangle';

/**
 * Base shape interface - all shapes extend this
 */
export interface BaseShape {
  type: ShapeType;
  name: string;
  visible: boolean;
  nodeId?: string;  // Which simulation node this shape belongs to
}

/**
 * Polygon shape - for POLY and POLYALT commands
 * Represents filled areas like zones, regions, restricted areas
 */
export interface PolygonShape extends BaseShape {
  type: 'polygon';
  coordinates: Array<{lat: number, lng: number}>;

  // Altitude constraints (for POLYALT/BOX/CIRCLE volumes) in metres, matching
  // BlueSky's Shape.top/bottom and MapLibre's fill-extrusion units. Present
  // only when the server (amvlab BlueSky) publishes a finite vertical extent;
  // absent for vanilla BlueSky, which renders the shape flat.
  topAltitude?: number;    // Top altitude in metres
  bottomAltitude?: number; // Bottom altitude in metres

  // Styling
  fillColor?: string;
  fillOpacity?: number;
  strokeColor?: string;
  strokeWidth?: number;
  label?: string;
}

/**
 * Polyline shape - for POLYLINE commands
 * Represents paths, routes, boundaries
 */
export interface PolylineShape extends BaseShape {
  type: 'polyline';
  coordinates: Array<{lat: number, lng: number}>;

  // Styling
  color?: string;
  width?: number;
  dashArray?: number[];  // For dashed lines [dash, gap]
  label?: string;
}

/**
 * Circle shape - for future CIRCLE commands
 * Represents circular areas
 */
export interface CircleShape extends BaseShape {
  type: 'circle';
  center: {lat: number, lng: number};
  radius: number;  // In nautical miles or meters
  radiusUnit?: 'nm' | 'm' | 'km';

  // Styling
  fillColor?: string;
  fillOpacity?: number;
  strokeColor?: string;
  strokeWidth?: number;
  label?: string;
}

/**
 * Rectangle shape - for future BOX commands
 * Represents rectangular areas
 */
export interface RectangleShape extends BaseShape {
  type: 'rectangle';
  topLeft: {lat: number, lng: number};
  bottomRight: {lat: number, lng: number};

  // Styling
  fillColor?: string;
  fillOpacity?: number;
  strokeColor?: string;
  strokeWidth?: number;
  label?: string;
}

/**
 * Union type for all shapes
 */
export type Shape = PolygonShape | PolylineShape | CircleShape | RectangleShape;

//   Application State Types

export interface AppState {
  simInfo: SimInfo | null;
  aircraftData: AircraftData | null;
  // Server-recorded trail history from the last socket connect.
  aircraftTrailHistory: AircraftTrailHistory | null;
  // The active node's DEFWPT waypoints (complete list, replaced on change).
  customWaypoints: CustomWaypoint[];
  selectedAircraft: string | null;
  activeNode: string | null;
  serverStatus: ServerStatus;
  displayOptions: DisplayOptions;
  cmddict: CommandDict | null;
  // Per-aircraft 3D model overrides, keyed by aircraft ID.
  // Not persisted across sessions. A missing/empty entry means the
  // aircraft uses the global auto/fixed resolution.
  aircraftModelOverrides: Record<string, string>;
  // Per-aircraft 3D scale overrides, keyed by aircraft ID. Cleared
  // whenever the global aircraft3DScale changes so the new global
  // setting wins.
  aircraftScaleOverrides: Record<string, number>;
}

/**
 * Flown-track history of every current aircraft, sent on socket connect
 * (`trails` event) from the proxy's `TrailManager.snapshot()`. The proxy
 * records trails from the moment each aircraft enters the simulation, so a
 * browser that joins mid-run still gets the complete tracks.
 */
export interface AircraftTrailHistory {
  /** Sim time of the newest stored sample; null when no trail exists. */
  simt: number | null;
  /** [lon, lat] points per aircraft id, oldest first. */
  trails: Record<string, [number, number][]>;
}

/** A waypoint the user defined with BlueSky's DEFWPT command. */
export interface CustomWaypoint {
  name: string;
  lat: number;
  lon: number;
}

/**
 * The active node's complete DEFWPT waypoint list (`defwpt` event): sent on
 * socket connect, on every change, and emptied on reset/disconnect.
 */
export interface CustomWaypointData {
  waypoints: CustomWaypoint[];
}

/**
 * State snapshot sent on socket connect (`initial_data` event), built by
 * the proxy's `DataManager.get_current_data()`. Field names match the
 * backend payload. The proxy clears these caches to empty objects on
 * disconnect, so consumers must treat `{}` as "no data". The payload also
 * carries `node_info`, which the client deliberately ignores on load (see
 * SocketManager).
 */
export interface InitialData {
  sim_data?: SimInfo;
  traffic_data?: AircraftData;
  cmddict?: CommandDict;
  poly_data?: ShapeBatchData<PolyData>;
  polyline_data?: ShapeBatchData<PolylineData>;
}

/**
 * Batched shape payload sent in initial_data: shapes keyed by name.
 */
export interface ShapeBatchData<T extends PolyData | PolylineData = PolyData | PolylineData> {
  polys: { [name: string]: T };
}

/**
 * Echo message payload from the BlueSky server.
 * flags: 0 = info (default), 1 = error, 2 = warning.
 */
export interface EchoData {
  text: string;
  flags?: number;
  sender?: string;
}

/**
 * A GUI/client command line the simulation forwarded over BlueSky's STACK
 * topic (e.g. a PAN/ZOOM line from a scenario file), relayed by the proxy as
 * the `stack_command` Socket.IO event for the CommandHandler to execute.
 */
export interface StackCommandData {
  command: string;
  timestamp?: number;
}

// Modal and UI Component Types

export interface ModalOptions {
  id: string;
  title?: string;
  closable?: boolean;
  backdrop?: boolean;
}

export interface ModalState {
  isOpen: boolean;
  element: HTMLElement | null;
}

export type ModalEventType = 'open' | 'close' | 'beforeOpen' | 'beforeClose';

export interface ModalEventHandler {
  (event: ModalEventType, modalId: string): void;
}

// Server Management Types

export type ServerStatus = 'running' | 'stopped' | 'starting' | 'stopping' | 'restarting' | 'unknown' | 'error';

/**
 * Response shape of GET/POST /api/server/status (the BlueSky port probe).
 */
export interface ServerStatusResponse {
  status: 'success' | 'error';
  running?: boolean;
  message: string;
  hostname?: string;
}

export interface ServerControlResponse {
  success: boolean;
  message: string;
  status?: ServerStatus;
  error?: string;
}

export interface LogEntry {
  timestamp: string;
  level: string;
  message: string;
  source?: string;
}

export interface ServerLogData {
  status: string;
  logs: {
    combined: string;
  };
  message?: string;
}

export interface LogUpdateData {
  status: string;
  new_content?: string;
  message?: string;
}

/**
 * One line of live server-process log output (integrated build only).
 * `seq` is a monotonic, gap-free sequence number assigned server-side at
 * ingest; the client renders in `seq` order and de-duplicates replays by it.
 * `seq` is only meaningful within one `ServerLogBatch.stream`.
 */
export interface ServerLogLine {
  seq: number;
  t: number;
  line: string;
}

/**
 * Batch of server log lines pushed over the `server_log` Socket.IO event.
 * `replay` marks a history replay sent to a late-joining client. `stream`
 * identifies the backend boot that produced the lines: it changes when the
 * backend restarts (seqs restart at 1), telling the client to reset its
 * buffer instead of de-duplicating the new boot's lines away.
 */
export interface ServerLogBatch {
  lines: ServerLogLine[];
  replay?: boolean;
  stream?: string;
}

// Settings Modal Types

export interface ServerConfigResponse {
  success: boolean;
  server_ip: string;
  message?: string;
  error?: string;
}

export interface MapStyleSettings {
  style: string;
  satelliteEnabled: boolean;
  labelsEnabled: boolean;
}

export interface SettingsModalData {
  serverIp: string;
  mapStyle: MapStyleSettings;
  connectionStatus: boolean;
}

// Panel Layout Storage Types

export interface PanelLayoutState {
  leftPanel: string;
  rightPanel: string;
  consoleContainer: string;
  consoleSection: string;
  echoSection: string;
  timestamp: number;
  version: string;
}

// Display Options Types

export type SpeedType = 'cas' | 'tas' | 'gs';
export type SpeedUnit = 'm/s' | 'km/h' | 'mph' | 'knots';
export type AltitudeUnit = 'm' | 'km' | 'ft' | 'fl';
export type VerticalSpeedUnit = 'm/s' | 'm/min' | 'ft/min';
export type AircraftShapeType = 'chevron' | 'triangle' | 'aircraft' | 'drone';
// Note: RenderMode is deprecated, kept for backwards compatibility
// Use show3DOverlay instead - 2D is always active, 3D is an optional overlay
export type RenderMode = '2d' | '3d';

export interface DisplayOptions {
  // Text sizes
  headerFontSize: number;   // Header text size (14-32px)
  consoleFontSize: number;  // Console and echo text size (8-20px)
  panelFontSize: number;    // Panel text size (8-20px)

  // Speed display preference
  speedType: SpeedType;

  // Units
  speedUnit: SpeedUnit;
  altitudeUnit: AltitudeUnit;
  verticalSpeedUnit: VerticalSpeedUnit;

  // Collapsible sections state
  sizesVisible: boolean;
  colorsVisible: boolean;
  unitsVisible: boolean;

  // Color customization
  aircraftIconColor: string;
  aircraftLabelColor: string;
  aircraftSelectedColor: string;
  aircraftConflictColor: string;
  aircraftTrailColor: string;
  trailConflictColor: string;
  protectedZonesColor: string;
  routeLabelsColor: string;
  routePointsColor: string;
  routeLinesColor: string;
  shapeFillColor: string;
  shapeLinesColor: string;
  shapeLabelsColor: string;

  // Future map options (stored but not functional yet)
  showAircraft: boolean;
  showAircraftLabels: boolean;
  showAircraftId: boolean;
  showAircraftSpeed: boolean;
  showAircraftAltitude: boolean;
  showAircraftType: boolean;
  showAircraftTrails: boolean;
  showProtectedZones: boolean;
  showRoutes: boolean;
  showRouteLines: boolean;
  showRouteLabels: boolean;
  showRoutePoints: boolean;
  showShapes: boolean;
  showShapeFill: boolean;
  showShapeLines: boolean;
  showShapeLabels: boolean;
  // Navigation data overlay (airports + navaids from OurAirports open data,
  // served as vector tiles - see script/navdata/)
  showAirports: boolean;
  showAirportIcons: boolean;
  showAirportLabels: boolean;
  showHeliports: boolean;
  showWaypoints: boolean;
  showWaypointIcons: boolean;
  showWaypointLabels: boolean;
  showRunways: boolean;
  showRunwayLabels: boolean;
  // Taxiways & aprons: rendered from the basemap's OpenMapTiles 'aeroway'
  // layer when available, else from the navdata archive's OSM-built layers.
  showPavement: boolean;
  // Snap drawing/creation clicks to the nearest navaid (airport/heliport/waypoint).
  snapToNavaids: boolean;
  // Show the airport/waypoint "go to" search bar at the top of the map.
  showSearchBar: boolean;
  airportColor: string;
  heliportColor: string;
  waypointColor: string;
  runwayColor: string;
  pavementColor: string;
  aircraftIconSize: number;
  mapLabelsTextSize: number;
  aircraftShape: AircraftShapeType;

  // Rendering mode - deprecated, use show3DOverlay instead
  // Kept for backwards compatibility with stored settings
  renderMode: RenderMode;

  // 3D Overlay toggle. When true, 3D models are rendered as an overlay
  // on top of the 2D view. 2D rendering is always active regardless.
  show3DOverlay: boolean;

  // 3D-specific options (only used when show3DOverlay === true)
  aircraft3DModelQuality?: 'low' | 'medium' | 'high';
  aircraft3DScale: number;
  selectedAircraftModel: string;
  threeDVisible: boolean;
}

/**
 * Aircraft model metadata for 3D model selection
 */
export interface AircraftModelInfo {
  filename: string;     // Model file name (e.g., "737.gltf")
  displayName: string;  // Human-readable name (e.g., "Boeing 737")
  description?: string; // Optional description
  fileSize?: number;    // File size in bytes
  isDefault?: boolean;  // Whether this is the default model
}