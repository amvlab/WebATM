import { describe, it, expect, vi } from 'vitest';
import type { Map as MapLibreMap } from 'maplibre-gl';
import { restoreViewOnIdle, saveView } from './viewRestore';

type Listener = () => void;

/** Minimal map: a camera plus on/off/fire for the two events the helper uses. */
function makeMap(camera = { lng: 4.76, lat: 52.3, zoom: 6, pitch: 0, bearing: 0 }) {
    const listeners = new Map<string, Set<Listener>>();
    const fire = (type: string) => [...(listeners.get(type) ?? [])].forEach((l) => l());
    const map = {
        getCenter: () => ({ lng: camera.lng, lat: camera.lat }),
        getZoom: () => camera.zoom,
        getPitch: () => camera.pitch,
        getBearing: () => camera.bearing,
        on: (type: string, l: Listener) => {
            if (!listeners.has(type)) listeners.set(type, new Set());
            listeners.get(type)!.add(l);
        },
        off: (type: string, l: Listener) => listeners.get(type)?.delete(l),
        jumpTo: vi.fn(),
    };
    return {
        map: map as unknown as MapLibreMap,
        jumpTo: map.jumpTo,
        fire,
        /** Move the camera the way a drag / flyTo / PAN command would. */
        moveTo: (lng: number, lat: number) => {
            camera.lng = lng;
            camera.lat = lat;
            fire('move');
        },
        listenerCount: () => [...listeners.values()].reduce((n, set) => n + set.size, 0),
    };
}

describe('restoreViewOnIdle', () => {
    it('re-applies the saved view once, on the first idle', () => {
        const { map, jumpTo, fire, listenerCount } = makeMap();
        const view = saveView(map);
        const onRestored = vi.fn();

        restoreViewOnIdle(map, view, onRestored);
        fire('idle');
        fire('idle');

        expect(jumpTo).toHaveBeenCalledExactlyOnceWith(view);
        expect(onRestored).toHaveBeenCalledOnce();
        expect(listenerCount()).toBe(0);
    });

    it('is dropped when the camera moves away before the map goes idle', () => {
        const { map, jumpTo, fire, moveTo, listenerCount } = makeMap();
        const onRestored = vi.fn();

        restoreViewOnIdle(map, saveView(map), onRestored);
        moveTo(-73.78, 40.64);
        fire('idle');

        expect(jumpTo).not.toHaveBeenCalled();
        expect(onRestored).not.toHaveBeenCalled();
        expect(listenerCount()).toBe(0);
    });

    it('survives move events that leave the camera unchanged (map.resize())', () => {
        const { map, jumpTo, fire } = makeMap();
        const view = saveView(map);

        restoreViewOnIdle(map, view);
        fire('move');
        fire('idle');

        expect(jumpTo).toHaveBeenCalledExactlyOnceWith(view);
    });

    it('does nothing after being cancelled', () => {
        const { map, jumpTo, fire, listenerCount } = makeMap();

        const cancel = restoreViewOnIdle(map, saveView(map));
        cancel();
        fire('idle');

        expect(jumpTo).not.toHaveBeenCalled();
        expect(listenerCount()).toBe(0);
    });
});
