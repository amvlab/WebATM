// @vitest-environment happy-dom
/**
 * Tests for ConsoleMapPicker's navaid snapping.
 *
 * Coordinate picks (lat/lon) land on the snapped navaid; heading picks (hdg,
 * gated to CRE) aim the bearing at the snapped navaid so the user can point a
 * new aircraft straight at a known airport/waypoint - mirroring the
 * Draw-Aircraft flow (AircraftCreationManager), which snaps both clicks.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { ConsoleMapPicker, GeoContext } from './ConsoleMapPicker';
import type { MapDisplay } from './map/MapDisplay';
import type { Console } from './Console';
import type { NavaidSnapper, SnapResult } from './map/navdata/NavaidSnapper';
import type { MapMouseEvent } from 'maplibre-gl';

import { computeBearing as bearing } from '../utils/geo';

function createFakeMap() {
    const handlers: Record<string, Array<(e: unknown) => void>> = {};
    const sources: Record<string, { setData: ReturnType<typeof vi.fn> }> = {};
    const layers: Record<string, unknown> = {};
    return {
        getCanvas: () => ({ style: { cursor: '' } }),
        on: vi.fn((event: string, handler: (e: unknown) => void) => {
            (handlers[event] ??= []).push(handler);
        }),
        off: vi.fn((event: string, handler: (e: unknown) => void) => {
            handlers[event] = (handlers[event] ?? []).filter(h => h !== handler);
        }),
        fire(event: string, e: unknown) {
            (handlers[event] ?? []).forEach(h => h(e));
        },
        getSource: (id: string) => sources[id],
        addSource: (id: string) => {
            sources[id] = { setData: vi.fn() };
        },
        removeSource: (id: string) => {
            delete sources[id];
        },
        getLayer: (id: string) => layers[id],
        addLayer: (spec: { id: string }) => {
            layers[spec.id] = spec;
        },
        removeLayer: (id: string) => {
            delete layers[id];
        },
        getZoom: () => 8,
        project: ([lng, lat]: [number, number]) => ({ x: lng, y: lat }),
        queryRenderedFeatures: () => []
    };
}

function clickEvent(lat: number, lng: number): MapMouseEvent {
    return {
        lngLat: { lat, lng },
        point: { x: lng, y: lat },
        originalEvent: { preventDefault: vi.fn() }
    } as unknown as MapMouseEvent;
}

/** Shape of the GeoJSON handed to a guide-line source's setData(). */
interface LineFeatureCollection {
    features: Array<{ geometry: { coordinates: Array<[number, number]> } }>;
}

/** Last [start, end] coordinates pushed to the heading guide-line source. */
function lastGuideCoords(
    map: ReturnType<typeof createFakeMap>
): Array<[number, number]> | null {
    const src = map.getSource('console-picker-hdg-guide');
    if (!src) return null;
    const calls = src.setData.mock.calls;
    if (calls.length === 0) return null;
    const data = calls[calls.length - 1][0] as unknown as LineFeatureCollection;
    return data.features[0].geometry.coordinates;
}

const hdgContext: GeoContext = {
    kind: 'hdg',
    currentArgIndex: 4,
    // acid, type, lat, lon, hdg, alt, spd
    params: ['acid', 'type', 'lat', 'lon', 'hdg', 'alt', 'spd'],
    // parts[0] is the command token; arg i lives at parts[i + 1].
    parts: ['CRE', 'AC', 'B738', '52.000000', '4.000000', ''],
    command: 'CRE'
};

const latContext: GeoContext = {
    kind: 'lat',
    currentArgIndex: 2,
    params: ['acid', 'type', 'lat', 'lon', 'hdg', 'alt', 'spd'],
    parts: ['CRE', 'AC', 'B738', ''],
    command: 'CRE'
};

const polyContext: GeoContext = {
    kind: 'lat',
    currentArgIndex: 1,
    params: ['name', 'lat', 'lon'],
    parts: ['POLY', 'AREA1', ''],
    command: 'POLY'
};

describe('ConsoleMapPicker navaid snapping', () => {
    let map: ReturnType<typeof createFakeMap>;
    let snapper: { snap: ReturnType<typeof vi.fn>; highlight: ReturnType<typeof vi.fn>; clearHighlight: ReturnType<typeof vi.fn> };
    let consoleInstance: { insertGeoValue: ReturnType<typeof vi.fn>; clearInput: ReturnType<typeof vi.fn> };
    let picker: ConsoleMapPicker;

    beforeEach(() => {
        document.body.innerHTML = '<div class="console-input-container"></div>';
        map = createFakeMap();
        snapper = { snap: vi.fn(() => null), highlight: vi.fn(), clearHighlight: vi.fn() };
        consoleInstance = { insertGeoValue: vi.fn(), clearInput: vi.fn() };
        const mapDisplay = { getMap: () => map } as unknown as MapDisplay;
        picker = new ConsoleMapPicker(
            mapDisplay,
            consoleInstance as unknown as Console,
            snapper as unknown as NavaidSnapper
        );
    });

    afterEach(() => {
        // Release the document-level Escape listener a POLY session binds,
        // so one test's picker can never act on another test's key events.
        picker.disable();
    });

    it('aims a heading pick at the snapped navaid', () => {
        const snapResult: SnapResult = { lat: 53, lng: 5, ident: 'EHAM', kind: 'airport' };
        snapper.snap.mockReturnValue(snapResult);

        picker.enable(hdgContext);
        map.fire('click', clickEvent(10, 10)); // raw click far from the navaid

        const expected = Math.round(bearing(52, 4, 53, 5)).toString();
        expect(consoleInstance.insertGeoValue).toHaveBeenCalledWith(expected, 4, 1);
    });

    it('falls back to the raw cursor for headings when nothing snaps', () => {
        snapper.snap.mockReturnValue(null);

        picker.enable(hdgContext);
        map.fire('click', clickEvent(10, 10));

        const expected = Math.round(bearing(52, 4, 10, 10)).toString();
        expect(consoleInstance.insertGeoValue).toHaveBeenCalledWith(expected, 4, 1);
    });

    it('normalizes a near-due-north heading pick to 0, not 360', () => {
        snapper.snap.mockReturnValue(null);

        picker.enable(hdgContext);
        // Just west of due north from the typed origin (52, 4): the raw
        // bearing is ~359.8, which must be inserted as 0 - matching the
        // Draw-Aircraft tool (AircraftCreationManager uses roundedBearing).
        expect(bearing(52, 4, 70, 3.8)).toBeGreaterThan(359);
        map.fire('click', clickEvent(70, 3.8));

        expect(consoleInstance.insertGeoValue).toHaveBeenCalledWith('0', 4, 1);
    });

    it('highlights snap candidates while a heading is being picked', () => {
        picker.enable(hdgContext);
        map.fire('mousemove', clickEvent(11, 11));
        expect(snapper.highlight).toHaveBeenCalled();
    });

    it('snaps the heading guide-line endpoint to the navaid on mousemove', () => {
        snapper.snap.mockReturnValue({ lat: 53, lng: 5, ident: 'EHAM', kind: 'airport' });

        picker.enable(hdgContext);
        map.fire('mousemove', clickEvent(10, 10)); // raw cursor far from the navaid

        // Guide runs origin (lon,lat) -> snapped navaid (lng,lat), not the cursor.
        expect(lastGuideCoords(map)).toEqual([
            [4, 52],
            [5, 53]
        ]);
    });

    it('draws the heading guide-line to the raw cursor when nothing snaps', () => {
        snapper.snap.mockReturnValue(null);

        picker.enable(hdgContext);
        map.fire('mousemove', clickEvent(10, 10));

        expect(lastGuideCoords(map)).toEqual([
            [4, 52],
            [10, 10]
        ]);
    });

    it('lands a coordinate pick on the snapped navaid', () => {
        const snapResult: SnapResult = { lat: 51.5, lng: 4.25, ident: 'EHRD', kind: 'airport' };
        snapper.snap.mockReturnValue(snapResult);

        picker.enable(latContext);
        map.fire('click', clickEvent(10, 10));

        expect(consoleInstance.insertGeoValue).toHaveBeenCalledWith(
            '51.500000,4.250000',
            2,
            2
        );
    });

    describe('views that straddle the date line', () => {
        it('wraps a coordinate picked on a repeated world copy', () => {
            picker.enable(latContext);
            map.fire('click', clickEvent(-13.8, 188));

            expect(consoleInstance.insertGeoValue).toHaveBeenCalledWith(
                '-13.800000,-172.000000',
                2,
                2
            );
        });

        it('keeps the next POLY vertex next to the previous one', () => {
            picker.enable({
                kind: 'lat',
                currentArgIndex: 3,
                params: ['name', 'lat', 'lon', 'lat', 'lon'],
                parts: ['POLY', 'AREA1', '5.000000', '175.000000', ''],
                command: 'POLY'
            });
            map.fire('click', clickEvent(-5, 185));

            expect(consoleInstance.insertGeoValue).toHaveBeenCalledWith(
                '-5.000000,185.000000',
                3,
                2
            );
        });

        it('does not measure a re-picked coordinate from the value it replaces', () => {
            picker.enable({
                kind: 'lat',
                currentArgIndex: 1,
                params: ['name', 'lat', 'lon'],
                parts: ['DEFWPT', 'OCEAN', '-13.800000', '-174.000000'],
                command: 'DEFWPT'
            });
            map.fire('click', clickEvent(-17, 178));

            expect(consoleInstance.insertGeoValue).toHaveBeenCalledWith(
                '-17.000000,178.000000',
                1,
                2
            );
        });

        it('draws the heading guide-line the short way to the cursor', () => {
            picker.enable({
                ...hdgContext,
                parts: ['CRE', 'AC', 'B738', '-13.800000', '-172.000000', '']
            });
            map.fire('mousemove', clickEvent(-13.8, 190));

            expect(lastGuideCoords(map)).toEqual([
                [-172, -13.8],
                [-170, -13.8]
            ]);
        });
    });

    it('disable() leaves a drawing banner it did not show untouched', () => {
        // Banner put up by a route/shape drawing manager, not the picker.
        document.body.insertAdjacentHTML(
            'beforeend',
            '<div id="drawing-banner" style="display: flex;">' +
                '<span id="drawing-banner-text">Drawing route</span></div>'
        );

        picker.enable(latContext); // non-POLY pick uses the inline hint
        picker.disable();

        const banner = document.getElementById('drawing-banner') as HTMLElement;
        expect(banner.style.display).toBe('flex');
        expect(banner.querySelector('span')?.textContent).toBe('Drawing route');
    });

    it('disable() still hides the banner the picker itself showed', () => {
        document.body.insertAdjacentHTML(
            'beforeend',
            '<div id="drawing-banner" style="display: none;">' +
                '<span id="drawing-banner-text"></span></div>'
        );

        picker.enable(polyContext); // POLY-family pick owns the banner
        const banner = document.getElementById('drawing-banner') as HTMLElement;
        expect(banner.style.display).toBe('flex');

        picker.disable();
        expect(banner.style.display).toBe('none');
    });

    describe('POLY Escape handling', () => {
        function pressEscape(): KeyboardEvent {
            const e = new KeyboardEvent('keydown', {
                key: 'Escape',
                cancelable: true
            });
            document.dispatchEvent(e);
            return e;
        }

        it('leaves a typed-only POLY command intact on Escape', () => {
            // The user typed every coordinate by hand (no map clicks), then
            // pressed Escape - e.g. just to dismiss the autocomplete. The
            // input must survive, exactly as it does for CRE and every other
            // command; only the console's own handler should act.
            picker.enable(polyContext);

            const e = pressEscape();

            expect(consoleInstance.clearInput).not.toHaveBeenCalled();
            expect(e.defaultPrevented).toBe(false);
        });

        it('cancels a click-drawing in progress on Escape', () => {
            picker.enable(polyContext);
            map.fire('click', clickEvent(52.5, 4.5)); // one map-clicked vertex

            const e = pressEscape();

            expect(consoleInstance.clearInput).toHaveBeenCalledTimes(1);
            expect(e.defaultPrevented).toBe(true);
        });

        it('forgets clicked vertices when the session ends', () => {
            picker.enable(polyContext);
            map.fire('click', clickEvent(52.5, 4.5));
            picker.disable();

            // New session, typed-only: the old session's click must not make
            // Escape destructive again.
            picker.enable(polyContext);
            pressEscape();

            expect(consoleInstance.clearInput).not.toHaveBeenCalled();
        });

        it('a CRE coordinate pick never arms the Escape cancel', () => {
            picker.enable(latContext); // CRE lat/lon slot
            map.fire('click', clickEvent(52.5, 4.5));

            const e = pressEscape();

            expect(consoleInstance.clearInput).not.toHaveBeenCalled();
            expect(e.defaultPrevented).toBe(false);
        });
    });
});
