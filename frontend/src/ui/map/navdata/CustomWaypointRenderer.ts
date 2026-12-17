import type { Map as MapLibreMap } from 'maplibre-gl';
import { CustomWaypoint } from '../../../data/types';
import { normalizeLongitude } from '../../../utils/geo';
import {
    ensureGeoJSONSource,
    ensureLayer,
    isValidCoordinate,
    updateSourceWithRecovery
} from '../../../utils/maplibre';

const SOURCE_ID = 'custom-waypoints';
const LABELS_LAYER_ID = 'custom-waypoint-labels';
// Distinct from the grey navdata waypoints and the filled route waypoints.
const COLOR = '#e6399b';

/** GeoJSON point features for the waypoints with a drawable position. */
export function customWaypointFeatures(waypoints: CustomWaypoint[]): GeoJSON.Feature[] {
    const features: GeoJSON.Feature[] = [];
    for (const { name, lat, lon } of waypoints) {
        const wrappedLon = normalizeLongitude(lon);
        if (!isValidCoordinate(lat, wrappedLon)) continue;
        features.push({
            type: 'Feature',
            geometry: { type: 'Point', coordinates: [wrappedLon, lat] },
            properties: { name }
        });
    }
    return features;
}

/**
 * Draws the waypoints the user defined with BlueSky's DEFWPT command: a ring
 * with the waypoint name next to it.
 */
export class CustomWaypointRenderer {
    private waypoints: CustomWaypoint[] = [];

    constructor(private map: MapLibreMap, private labelSize: number) {}

    /** Replace the displayed waypoints with the given complete list. */
    public update(waypoints: CustomWaypoint[]): void {
        this.waypoints = waypoints;
        this.onStyleChange();
    }

    public setLabelSize(labelSize: number): void {
        this.labelSize = labelSize;
        if (this.map.getLayer(LABELS_LAYER_ID)) {
            this.map.setLayoutProperty(LABELS_LAYER_ID, 'text-size', labelSize);
        }
    }

    /** Draw the list, recreating the source and layers a style swap dropped. */
    public onStyleChange(): void {
        updateSourceWithRecovery(
            this.map,
            SOURCE_ID,
            customWaypointFeatures(this.waypoints),
            () => this.setupLayers()
        );
    }

    private setupLayers(): void {
        ensureGeoJSONSource(this.map, SOURCE_ID);
        ensureLayer(this.map, {
            id: SOURCE_ID,
            source: SOURCE_ID,
            type: 'circle',
            paint: {
                'circle-radius': 5,
                'circle-color': COLOR,
                'circle-opacity': 0.25,
                'circle-stroke-color': COLOR,
                'circle-stroke-width': 2
            }
        });
        ensureLayer(this.map, {
            id: LABELS_LAYER_ID,
            source: SOURCE_ID,
            type: 'symbol',
            layout: {
                'text-field': ['get', 'name'],
                'text-font': ['Open Sans Regular'],
                'text-size': this.labelSize,
                'text-anchor': 'left',
                'text-offset': [0.8, 0]
            },
            paint: {
                'text-color': COLOR,
                'text-halo-color': '#ffffff',
                'text-halo-width': 1
            }
        });
    }
}
