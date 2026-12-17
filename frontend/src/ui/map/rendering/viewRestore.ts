import type { Map as MapLibreMap } from 'maplibre-gl';

/** Camera snapshot taken before a Three.js layer change disturbs the viewport. */
export interface SavedView {
    center: { lng: number; lat: number };
    zoom: number;
    pitch: number;
    bearing: number;
}

export function saveView(map: MapLibreMap): SavedView {
    return { center: map.getCenter(), zoom: map.getZoom(), pitch: map.getPitch(), bearing: map.getBearing() };
}

function isSameView(a: SavedView, b: SavedView): boolean {
    const close = (x: number, y: number) => Math.abs(x - y) < 1e-6;
    return close(a.center.lng, b.center.lng) && close(a.center.lat, b.center.lat)
        && close(a.zoom, b.zoom) && close(a.pitch, b.pitch) && close(a.bearing, b.bearing);
}

/**
 * Re-apply `view` on the map's next 'idle', unless the camera moves away from
 * it first: with traffic streaming, 'idle' may not fire until the data stops,
 * and a late restore would undo a drag or PAN made meanwhile. The camera is
 * compared because resize() fires move events without changing it.
 *
 * @param map - Map whose camera to restore.
 * @param view - Snapshot from {@link saveView}.
 * @param onRestored - Called right after the view was re-applied.
 * @returns Function that cancels the pending restore.
 */
export function restoreViewOnIdle(map: MapLibreMap, view: SavedView, onRestored?: () => void): () => void {
    const cancel = () => {
        map.off('idle', restore);
        map.off('move', dropIfMoved);
    };
    const restore = () => {
        cancel();
        map.jumpTo(view);
        onRestored?.();
    };
    const dropIfMoved = () => {
        if (!isSameView(saveView(map), view)) cancel();
    };
    map.on('idle', restore);
    map.on('move', dropIfMoved);
    return cancel;
}
