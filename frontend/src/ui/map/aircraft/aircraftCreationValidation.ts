/**
 * Strict numeric parsing for the Create Aircraft modal fields, extracted from
 * AircraftCreationForm so it can be unit-tested without a DOM.
 */
import { KTS } from '../../../data/DataProcessor';

export type NumericFieldResult =
    | { ok: true; value: number }
    | { ok: false; message: string };

/** Inclusive bounds; either side may be left open. */
export interface NumericRange {
    min?: number;
    max?: number;
}

/**
 * Parse a numeric form field strictly, with an optional inclusive range.
 *
 * Uses Number() rather than parseFloat so trailing garbage ("10k", "52.3N")
 * and non-finite values are rejected: BlueSky accepts `CRE ...,NaN,...`
 * (Python's float("nan") parses) and turns it into a broken aircraft.
 */
export function parseNumericField(
    raw: string,
    label: string,
    range: NumericRange = {}
): NumericFieldResult {
    const trimmed = raw.trim();
    const value = trimmed === '' ? NaN : Number(trimmed);
    if (!Number.isFinite(value)) {
        return { ok: false, message: `${label} must be a number` };
    }
    const { min = -Infinity, max = Infinity } = range;
    if (value < min || value > max) {
        const bounds =
            max === Infinity ? `at least ${min}` : min === -Infinity ? `at most ${max}` : `between ${min} and ${max}`;
        return { ok: false, message: `${label} must be ${bounds}` };
    }
    return { ok: true, value };
}

const CASMACH_THRESHOLD_MS = 2.0; // BlueSky's default `casmach_threshold`

/** Lowest whole-knot speed BlueSky reads as CAS at the default threshold. */
export const MIN_CAS_KNOTS = Math.ceil(CASMACH_THRESHOLD_MS / KTS);

/**
 * The Mach number BlueSky flies a CRE speed of `knots` at, or null when it
 * is read as CAS: `vcasormach` (bluesky/tools/aero.py) treats anything
 * between 0.1 m/s and the CAS/Mach threshold as Mach, so 1, 2 and 3 kt
 * become Mach 0.51, 1.03 and 1.54.
 */
export function machMisreadOfKnots(knots: number): number | null {
    const ms = knots * KTS;
    return ms > 0.1 && ms < CASMACH_THRESHOLD_MS ? ms : null;
}
