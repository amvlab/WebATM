import { describe, it, expect } from 'vitest';
import { parseNumericField, machMisreadOfKnots, MIN_CAS_KNOTS } from './aircraftCreationValidation';

describe('parseNumericField', () => {
    it('parses plain and fractional numbers, ignoring whitespace', () => {
        expect(parseNumericField('52', 'Latitude')).toEqual({ ok: true, value: 52 });
        expect(parseNumericField(' 4.75 ', 'Longitude')).toEqual({ ok: true, value: 4.75 });
        expect(parseNumericField('-12.5', 'Latitude')).toEqual({ ok: true, value: -12.5 });
        expect(parseNumericField('0', 'Heading')).toEqual({ ok: true, value: 0 });
    });

    it('rejects empty and whitespace-only input', () => {
        expect(parseNumericField('', 'Altitude')).toEqual({
            ok: false, message: 'Altitude must be a number'
        });
        expect(parseNumericField('   ', 'Speed').ok).toBe(false);
    });

    it('rejects non-numeric input that parseFloat would let through as NaN', () => {
        // The regression this guards: parseFloat('abc') = NaN passed the old
        // range checks (NaN comparisons are all false) and was sent to
        // BlueSky inside a CRE command.
        expect(parseNumericField('abc', 'Latitude')).toEqual({
            ok: false, message: 'Latitude must be a number'
        });
        expect(parseNumericField('NaN', 'Latitude').ok).toBe(false);
        expect(parseNumericField('Infinity', 'Altitude').ok).toBe(false);
    });

    it('rejects trailing garbage instead of truncating like parseFloat', () => {
        expect(parseNumericField('10k', 'Altitude').ok).toBe(false);
        expect(parseNumericField('52.3N', 'Latitude').ok).toBe(false);
        expect(parseNumericField('3,5', 'Speed').ok).toBe(false);
    });

    it('enforces an inclusive range when given', () => {
        const range = { min: -90, max: 90 };
        expect(parseNumericField('90', 'Latitude', range)).toEqual({ ok: true, value: 90 });
        expect(parseNumericField('-90', 'Latitude', range)).toEqual({ ok: true, value: -90 });
        expect(parseNumericField('90.1', 'Latitude', range)).toEqual({
            ok: false, message: 'Latitude must be between -90 and 90'
        });
        expect(parseNumericField('-91', 'Latitude', range).ok).toBe(false);
    });
});

describe('parseNumericField with an open-ended range', () => {
    it('enforces only the bound that is given', () => {
        expect(parseNumericField('-1', 'Speed', { min: 0 })).toEqual({
            ok: false,
            message: 'Speed must be at least 0'
        });
        expect(parseNumericField('0', 'Speed', { min: 0 })).toEqual({ ok: true, value: 0 });
        expect(parseNumericField('1e9', 'Speed', { min: 0 })).toEqual({ ok: true, value: 1e9 });
        expect(parseNumericField('5', 'Speed', { max: 4 })).toEqual({
            ok: false,
            message: 'Speed must be at most 4'
        });
    });
});

describe('machMisreadOfKnots', () => {
    // Values observed on a live BlueSky: CRE at 1/2/3 kt spawns at Mach
    // 0.51/1.03/1.54, while 0 and 4 kt are flown as CAS.
    it('flags the whole-knot speeds BlueSky reads as Mach', () => {
        expect(machMisreadOfKnots(1)).toBeCloseTo(0.51, 2);
        expect(machMisreadOfKnots(2)).toBeCloseTo(1.03, 2);
        expect(machMisreadOfKnots(3)).toBeCloseTo(1.54, 2);
    });

    it('passes zero and anything from MIN_CAS_KNOTS up', () => {
        expect(MIN_CAS_KNOTS).toBe(4);
        expect(machMisreadOfKnots(0)).toBeNull();
        expect(machMisreadOfKnots(4)).toBeNull();
        expect(machMisreadOfKnots(250)).toBeNull();
    });
});
