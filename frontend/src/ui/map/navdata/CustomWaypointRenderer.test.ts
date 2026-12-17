import { describe, expect, it, vi } from 'vitest';
import type { Map as MapLibreMap } from 'maplibre-gl';
import { CustomWaypointRenderer, customWaypointFeatures } from './CustomWaypointRenderer';

/** Minimal MapLibre double: records sources, layers and the data set on them. */
function fakeMap() {
    const sources = new Map<string, { setData: ReturnType<typeof vi.fn> }>();
    const layers = new Map<string, { layout?: Record<string, unknown> }>();
    const map = {
        getSource: (id: string) => sources.get(id),
        addSource: (id: string) => sources.set(id, { setData: vi.fn() }),
        getLayer: (id: string) => layers.get(id),
        addLayer: (spec: { id: string; layout?: Record<string, unknown> }) => layers.set(spec.id, spec),
        setLayoutProperty: vi.fn()
    };
    const names = () => {
        const calls = sources.get('custom-waypoints')?.setData.mock.calls ?? [];
        const data = calls[calls.length - 1]?.[0] as GeoJSON.FeatureCollection;
        return data.features.map((f) => f.properties?.name);
    };
    return { map: map as unknown as MapLibreMap, raw: map, sources, layers, names };
}

describe('customWaypointFeatures', () => {
    it('builds one named point per waypoint, as [lon, lat]', () => {
        expect(customWaypointFeatures([{ name: 'ALPHA', lat: 52, lon: 4 }])).toEqual([{
            type: 'Feature',
            geometry: { type: 'Point', coordinates: [4, 52] },
            properties: { name: 'ALPHA' }
        }]);
    });

    it('wraps longitudes beyond ±180 and skips impossible latitudes', () => {
        const features = customWaypointFeatures([
            { name: 'WRAP', lat: 10, lon: 190 },
            { name: 'BAD', lat: 95, lon: 4 }
        ]);
        expect(features).toHaveLength(1);
        expect((features[0].geometry as GeoJSON.Point).coordinates).toEqual([-170, 10]);
    });
});

describe('CustomWaypointRenderer', () => {
    it('creates its layers on the first update and shows the list', () => {
        const { map, layers, names } = fakeMap();
        const renderer = new CustomWaypointRenderer(map, 13);

        renderer.update([{ name: 'ALPHA', lat: 52, lon: 4 }, { name: 'BRAVO', lat: 53, lon: 5 }]);

        expect([...layers.keys()]).toEqual(['custom-waypoints', 'custom-waypoint-labels']);
        expect(layers.get('custom-waypoint-labels')?.layout?.['text-size']).toBe(13);
        expect(names()).toEqual(['ALPHA', 'BRAVO']);
    });

    it('replaces the displayed list on every update', () => {
        const { map, names } = fakeMap();
        const renderer = new CustomWaypointRenderer(map, 12);
        renderer.update([{ name: 'ALPHA', lat: 52, lon: 4 }]);

        renderer.update([]);

        expect(names()).toEqual([]);
    });

    it('redraws the waypoints after a style change dropped the layers', () => {
        const { map, sources, layers, names } = fakeMap();
        const renderer = new CustomWaypointRenderer(map, 12);
        renderer.update([{ name: 'ALPHA', lat: 52, lon: 4 }]);
        sources.clear();
        layers.clear();

        renderer.onStyleChange();

        expect(layers.has('custom-waypoints')).toBe(true);
        expect(names()).toEqual(['ALPHA']);
    });

    it('applies a new label size to the existing layer', () => {
        const { map, raw } = fakeMap();
        const renderer = new CustomWaypointRenderer(map, 12);
        renderer.update([{ name: 'ALPHA', lat: 52, lon: 4 }]);

        renderer.setLabelSize(16);

        expect(raw.setLayoutProperty).toHaveBeenCalledWith('custom-waypoint-labels', 'text-size', 16);
    });
});
