import { AppState, SimInfo, AircraftData, ServerStatus, DisplayOptions, CommandDict, Shape, PolygonShape, PolylineShape, PolyData, PolylineData } from '../data/types';
import { AUTO_MODEL_SENTINEL } from '../data/aircraftCategories';
import { ShapeStore, ShapeChangeListener, polyDataToShape, polylineDataToShape } from './ShapeStore';
import { logger } from '../utils/Logger';
import { normalizeLongitude } from '../utils/geo';

type StateListener<T> = (newValue: T, oldValue: T) => void;

/** One aircraft's fields picked out of the parallel ACDATA arrays. */
export interface AircraftSnapshot {
    id: string;
    lat: number;
    lon: number;
    alt: number;
    tas: number;
    actype: string;
    trk: number;
    vs: number;
    inconf: boolean;
    tcpamax: number;
}

export class StateManager {
    private state: AppState;
    // Listener sets are heterogeneous across keys; StateListener<never>
    // accepts any key-specific listener, and notifyListeners restores the
    // key-specific type before invoking.
    private listeners: Map<keyof AppState, Set<StateListener<never>>> = new Map();
    private shapeStore = new ShapeStore();

    constructor() {
        this.state = {
            simInfo: null,
            aircraftData: null,
            aircraftTrailHistory: null,
            customWaypoints: [],
            selectedAircraft: null,
            activeNode: null,
            serverStatus: 'unknown',
            cmddict: null,
            aircraftModelOverrides: {},
            aircraftScaleOverrides: {},
            displayOptions: {
                headerFontSize: 20,
                consoleFontSize: 11,  // Applies to both console and echo
                panelFontSize: 11,
                speedType: 'tas',
                speedUnit: 'knots',
                altitudeUnit: 'fl',
                verticalSpeedUnit: 'ft/min',
                sizesVisible: false,
                colorsVisible: false,
                unitsVisible: false,
                aircraftIconColor: '#00ff00',
                aircraftLabelColor: '#0066cc',
                aircraftSelectedColor: '#ff6600',
                aircraftConflictColor: '#ffa000',
                aircraftTrailColor: '#0066cc',
                trailConflictColor: '#ffa000',
                protectedZonesColor: '#00ff00',
                routeLabelsColor: '#ff00ff',
                routePointsColor: '#ff00ff',
                routeLinesColor: '#ff00ff',
                shapeFillColor: '#ff00ff',
                shapeLinesColor: '#ff00ff',
                shapeLabelsColor: '#ff00ff',
                showAircraft: true,
                showAircraftLabels: true,
                showAircraftId: true,
                showAircraftSpeed: true,
                showAircraftAltitude: true,
                showAircraftType: true,
                showAircraftTrails: false,
                showProtectedZones: false,
                showRoutes: true,
                showRouteLines: true,
                showRouteLabels: true,
                showRoutePoints: true,
                showShapes: true,
                showShapeFill: true,
                showShapeLines: true,
                showShapeLabels: true,
                // Waypoint labels off: there are far too many to label at once.
                showAirports: true,
                showAirportIcons: true,
                showAirportLabels: true,
                // Heliports are noisy (OurAirports has tens of thousands), so off by default.
                showHeliports: false,
                showWaypoints: true,
                showWaypointIcons: true,
                showWaypointLabels: false,
                showRunways: true,
                showRunwayLabels: true,
                showPavement: true,
                snapToNavaids: true,
                showSearchBar: true,
                airportColor: '#4da3ff',
                heliportColor: '#e0823c',
                waypointColor: '#9aa7b4',
                // Runways share the pavement colour so the whole airport
                // surface reads as one material (labels carry the contrast).
                runwayColor: '#5a6470',
                pavementColor: '#5a6470',
                aircraftIconSize: 0.8,
                mapLabelsTextSize: 12,
                aircraftShape: 'chevron',
                renderMode: '2d', // deprecated, kept for backwards compatibility
                show3DOverlay: false, // 2D is always active
                aircraft3DModelQuality: 'medium',
                aircraft3DScale: 2.0,
                selectedAircraftModel: AUTO_MODEL_SENTINEL,
                threeDVisible: false
            }
        };
    }

    getState(): Readonly<AppState> {
        return { ...this.state };
    }

    subscribe<K extends keyof AppState>(
        key: K,
        listener: StateListener<AppState[K]>
    ): () => void {
        if (!this.listeners.has(key)) {
            this.listeners.set(key, new Set());
        }
        this.listeners.get(key)!.add(listener);

        return () => {
            const keyListeners = this.listeners.get(key);
            if (keyListeners) {
                keyListeners.delete(listener);
                if (keyListeners.size === 0) {
                    this.listeners.delete(key);
                }
            }
        };
    }

    private notifyListeners<K extends keyof AppState>(
        key: K,
        newValue: AppState[K],
        oldValue: AppState[K]
    ): void {
        const keyListeners = this.listeners.get(key);
        if (keyListeners) {
            keyListeners.forEach(listener => {
                try {
                    (listener as StateListener<AppState[K]>)(newValue, oldValue);
                } catch (error) {
                    logger.error('StateManager', `Error in state listener for ${String(key)}:`, error);
                }
            });
        }
    }

    updateState<K extends keyof AppState>(
        key: K,
        value: AppState[K]
    ): void {
        const oldValue = this.state[key];
        if (oldValue !== value) {
            this.state[key] = value;
            this.notifyListeners(key, value, oldValue);
        }
    }

    updateSimInfo(simInfo: SimInfo): void {
        this.updateState('simInfo', simInfo);
    }

    /** Per-aircraft 3D model override, or null if none is set. */
    getAircraftModelOverride(acid: string): string | null {
        return this.state.aircraftModelOverrides[acid] ?? null;
    }

    /** Set the per-aircraft 3D model override; null clears it. */
    setAircraftModelOverride(acid: string, modelFile: string | null): void {
        const current = this.state.aircraftModelOverrides;
        const existing = current[acid] ?? null;
        if (existing === modelFile) return;

        const next = { ...current };
        if (modelFile === null) {
            delete next[acid];
        } else {
            next[acid] = modelFile;
        }
        this.updateState('aircraftModelOverrides', next);
    }

    /** Per-aircraft 3D scale override, or null if none is set. */
    getAircraftScaleOverride(acid: string): number | null {
        const value = this.state.aircraftScaleOverrides[acid];
        return typeof value === 'number' ? value : null;
    }

    /** Set the per-aircraft 3D scale override; null clears it. */
    setAircraftScaleOverride(acid: string, scale: number | null): void {
        const current = this.state.aircraftScaleOverrides;
        const existing = typeof current[acid] === 'number' ? current[acid] : null;
        if (existing === scale) return;

        const next = { ...current };
        if (scale === null) {
            delete next[acid];
        } else {
            next[acid] = scale;
        }
        this.updateState('aircraftScaleOverrides', next);
    }

    updateAircraftData(aircraftData: AircraftData): void {
        // BlueSky stops wrapping longitude after creation, so an aircraft
        // crossing the antimeridian reports lon beyond ±180 forever — which
        // every isValidCoordinate consumer would then drop (frozen 2D icon,
        // removed 3D mesh). Wrap once here so all consumers see [-180, 180].
        if (aircraftData.lon?.some((lon) => lon > 180 || lon < -180)) {
            aircraftData = { ...aircraftData, lon: aircraftData.lon.map(normalizeLongitude) };
        }
        this.updateState('aircraftData', aircraftData);
    }

    setSelectedAircraft(aircraftId: string | null): void {
        this.updateState('selectedAircraft', aircraftId);
    }

    setActiveNode(nodeId: string | null): void {
        const oldNodeId = this.state.activeNode;

        // Shapes belong to a node, so clear them on a switch — but not on
        // the first null -> node set, which would drop the initial shapes.
        if (oldNodeId !== nodeId && oldNodeId !== null) {
            logger.info('StateManager', `Switching from node "${oldNodeId}" to "${nodeId}" - clearing shapes`);
            this.clearAllShapes();
        }

        this.updateState('activeNode', nodeId);
    }

    updateServerStatus(status: ServerStatus): void {
        this.updateState('serverStatus', status);
    }

    getServerStatus(): ServerStatus {
        return this.state.serverStatus;
    }

    updateDisplayOptions(options: Partial<DisplayOptions>): void {
        const previous = this.state.displayOptions;
        this.updateState('displayOptions', { ...previous, ...options });

        // When the user changes the global 3D model selection, drop all
        // per-aircraft overrides — the new global choice should win. Only
        // an actual value change counts: panels re-commit unchanged values
        // (e.g. on input blur), which must not wipe overrides.
        if (
            options.selectedAircraftModel !== undefined
            && options.selectedAircraftModel !== previous.selectedAircraftModel
            && Object.keys(this.state.aircraftModelOverrides).length > 0
        ) {
            this.updateState('aircraftModelOverrides', {});
        }

        // Same policy for the global 3D scale.
        if (
            options.aircraft3DScale !== undefined
            && options.aircraft3DScale !== previous.aircraft3DScale
            && Object.keys(this.state.aircraftScaleOverrides).length > 0
        ) {
            this.updateState('aircraftScaleOverrides', {});
        }
    }

    getDisplayOptions(): DisplayOptions {
        return { ...this.state.displayOptions };
    }

    updateCommandDict(cmddict: CommandDict): void {
        this.updateState('cmddict', cmddict);
    }

    getCommandDict(): CommandDict | null {
        return this.state.cmddict;
    }

    getSimulationState(): { state: string; speed: number; time: number } {
        const simInfo = this.state.simInfo;
        if (!simInfo) {
            return { state: 'UNKNOWN', speed: 0, time: 0 };
        }

        // Index = BlueSky's sim state constant (bs.INIT, HOLD, OP, END).
        const stateNames = ['INIT', 'HOLD', 'OP', 'END'];

        return {
            state: stateNames[simInfo.state] || 'UNKNOWN',
            speed: simInfo.speed,
            time: simInfo.simt
        };
    }

    getSimulationTime(): number {
        return this.state.simInfo?.simt || 0;
    }

    getAircraftById(aircraftId: string): AircraftSnapshot | null {
        const { aircraftData } = this.state;
        if (!aircraftData) return null;

        const index = aircraftData.id.indexOf(aircraftId);
        if (index === -1) return null;

        return {
            id: aircraftId,
            lat: aircraftData.lat[index],
            lon: aircraftData.lon[index],
            alt: aircraftData.alt[index],
            tas: aircraftData.tas[index],
            actype: aircraftData.actype?.[index] || '',
            trk: aircraftData.trk[index],
            vs: aircraftData.vs[index],
            inconf: aircraftData.inconf[index],
            tcpamax: aircraftData.tcpamax[index]
        };
    }

    reset(): void {
        const oldState = this.state;

        // RESET only resets the simulation: server status, user display
        // preferences and the command dictionary are kept.
        this.state = {
            ...oldState,
            simInfo: null,
            aircraftData: null,
            aircraftTrailHistory: null,
            customWaypoints: [],
            selectedAircraft: null,
            activeNode: null,
            // Keyed by aircraft ID, which means nothing after a reset.
            aircraftModelOverrides: {},
            aircraftScaleOverrides: {},
        };

        this.clearAllShapes();

        (Object.keys(oldState) as Array<keyof AppState>).forEach(key => {
            if (oldState[key] !== this.state[key]) {
                this.notifyListeners(key, this.state[key], oldState[key]);
            }
        });
    }

    // ==================== Shape Management ====================
    // Thin facade over ShapeStore so existing callers keep their API.

    subscribeToShapes(listener: ShapeChangeListener): () => void {
        return this.shapeStore.subscribe(listener);
    }

    public notifyShapeListeners(): void {
        this.shapeStore.notifyListeners();
    }

    public convertServerPolyToClientShape(data: PolyData, nodeId?: string): PolygonShape {
        return polyDataToShape(data, nodeId);
    }

    public convertServerPolylineToClientShape(data: PolylineData, nodeId?: string): PolylineShape {
        return polylineDataToShape(data, nodeId);
    }

    addShape(shape: Shape, notify: boolean = true): void {
        this.shapeStore.add(shape, notify);
    }

    addShapes(shapes: Shape[]): void {
        this.shapeStore.addBatch(shapes);
    }

    addPolyData(data: PolyData, nodeId?: string): void {
        this.shapeStore.addPolyData(data, nodeId);
    }

    addPolylineData(data: PolylineData, nodeId?: string): void {
        this.shapeStore.addPolylineData(data, nodeId);
    }

    deleteShape(name: string): boolean {
        return this.shapeStore.delete(name);
    }

    getShape(name: string): Shape | undefined {
        return this.shapeStore.get(name);
    }

    getAllShapes(): Map<string, Shape> {
        return this.shapeStore.getAll();
    }

    getShapesByType<T extends Shape['type']>(type: T): Shape[] {
        return this.shapeStore.getByType(type);
    }

    getShapesByNode(nodeId: string): Shape[] {
        return this.shapeStore.getByNode(nodeId);
    }

    clearAllShapes(): void {
        this.shapeStore.clear();
    }

    clearShapesForNode(nodeId: string): void {
        this.shapeStore.clearForNode(nodeId);
    }

    setShapeVisibility(name: string, visible: boolean): void {
        this.shapeStore.setVisibility(name, visible);
    }

    getShapeCount(): number {
        return this.shapeStore.size;
    }
}

export default StateManager;