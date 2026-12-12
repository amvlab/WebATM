import { modalManager } from '../../ModalManager';
import { SpeedUnit, AltitudeUnit } from '../../../data/types';
import { DataProcessor } from '../../../data/DataProcessor';
import {
    OPENAP_AIRCRAFT_TYPES,
    isOpenapAircraftType,
    hasOpenapTypeCandidates
} from '../../../data/aircraftTypes';
import { logger } from '../../../utils/Logger';
import { Dropdown, rankByPrefixThenContains } from '../../../utils/dropdown';
import {
    parseNumericField,
    machMisreadOfKnots,
    MIN_CAS_KNOTS,
    NumericRange
} from './aircraftCreationValidation';

/**
 * Form values captured for map-based creation: everything except the
 * position/heading, which the user draws on the map afterwards.
 */
export interface AircraftCreationData {
    id: string;
    actype: string;
    altDisplay: number;
    altUnit: AltitudeUnit;
    spdDisplay: number;
    spdUnit: SpeedUnit;
}

const INPUT_IDS = [
    'aircraft-id-input',
    'aircraft-type-input',
    'aircraft-lat-input',
    'aircraft-lon-input',
    'aircraft-hdg-input',
    'aircraft-alt-input',
    'aircraft-spd-input'
];

const ALTITUDE_FIELD: Record<AltitudeUnit, { label: string; placeholder: string }> = {
    m: { label: 'Altitude (m)', placeholder: 'e.g. 3048' },
    km: { label: 'Altitude (km)', placeholder: 'e.g. 3.0' },
    fl: { label: 'Flight Level (FL)', placeholder: 'e.g. 100 (for FL100)' },
    ft: { label: 'Altitude (ft)', placeholder: 'e.g. 10000' }
};

/** Send `CRE acid,type,lat,lon,hdg,alt,spd` (whole feet and knots) and echo it in the console. */
export function sendCreCommand(
    data: AircraftCreationData,
    lat: number,
    lon: number,
    heading: number
): void {
    const altFeet = Math.round(DataProcessor.altitudeToFeet(data.altDisplay, data.altUnit));
    const speedKnots = Math.round(DataProcessor.speedToKnots(data.spdDisplay, data.spdUnit));
    const command = `CRE ${data.id},${data.actype},${lat},${lon},${heading},${altFeet},${speedKnots}`;

    if (!window.app) {
        logger.error('AircraftCreationForm', 'Cannot send command: app not available');
        return;
    }
    logger.info('AircraftCreationForm', 'Creating aircraft:', command);
    window.app.sendCommand(command);
    window.app.getConsole()?.displaySentCommand(command);
}

/**
 * The Create Aircraft modal: validation, unit labels, type autocomplete and
 * advisory warnings. Manual mode sends the CRE itself; map mode hands the
 * validated data to onStartDrawing, which runs the map drawing flow.
 */
export class AircraftCreationForm {
    private creationMode: 'manual' | 'map' = 'manual';

    private typeDropdown: Dropdown<string> | null = null;

    constructor(private readonly onStartDrawing: (data: AircraftCreationData) => void) {
        this.setupModalHandlers();
    }

    private getCurrentAltitudeUnit(): AltitudeUnit {
        const altitudeUnitSelect = document.getElementById('altitude-unit-select') as HTMLSelectElement;
        return (altitudeUnitSelect?.value as AltitudeUnit) || 'ft';
    }

    private getCurrentSpeedUnit(): SpeedUnit {
        const speedUnitSelect = document.getElementById('speed-unit-select') as HTMLSelectElement;
        return (speedUnitSelect?.value as SpeedUnit) || 'knots';
    }

    private setupModalHandlers(): void {
        document.getElementById('create-aircraft-submit')
            ?.addEventListener('click', () => this.onSubmitClick());
        document.getElementById('start-aircraft-drawing')
            ?.addEventListener('click', () => this.onStartDrawingClick());
        document.getElementById('aircraft-creation-mode')
            ?.addEventListener('change', () => this.updateCreationMode());

        // Advisory, non-blocking warnings, refreshed as the user types.
        const idInput = document.getElementById('aircraft-id-input');
        idInput?.addEventListener('input', () => this.updateAircraftIdWarning());
        idInput?.addEventListener('blur', () => this.updateAircraftIdWarning());
        document.getElementById('aircraft-spd-input')
            ?.addEventListener('input', () => this.updateSpeedWarning());

        this.setupAircraftTypeAutocomplete();

        INPUT_IDS.forEach(inputId => {
            document.getElementById(inputId)?.addEventListener('keypress', (e) => {
                if (e instanceof KeyboardEvent && e.key === 'Enter') {
                    this.onSubmitClick();
                }
            });
        });
    }

    public showModal(): void {
        if (!modalManager.open('create-aircraft-modal')) return;

        this.updateCreationMode();
        this.updateUnitLabels();
        // The speed unit may have changed since the value was typed.
        this.updateSpeedWarning();

        logger.debug('AircraftCreationForm', 'Showing aircraft creation modal');
    }

    /** Match the altitude/speed labels to the current display units. */
    private updateUnitLabels(): void {
        const altUnit = this.getCurrentAltitudeUnit();
        const spdUnit = this.getCurrentSpeedUnit();

        const altLabel = document.getElementById('aircraft-alt-label');
        const altInput = document.getElementById('aircraft-alt-input') as HTMLInputElement;
        if (altLabel && altInput) {
            const { label, placeholder } = ALTITUDE_FIELD[altUnit] ?? ALTITUDE_FIELD.ft;
            altLabel.textContent = `${label}:`;
            altInput.placeholder = placeholder;
        }

        const setText = (id: string, text: string) => {
            const element = document.getElementById(id);
            if (element) element.textContent = text;
        };
        setText('aircraft-spd-label', `Calibrated Airspeed (${spdUnit}):`);
        setText('aircraft-alt-help', `Initial altitude in ${altUnit}`);
        setText('aircraft-spd-help', `Initial speed in ${spdUnit}`);
    }

    private closeModal(): void {
        modalManager.close('create-aircraft-modal');

        INPUT_IDS.forEach(inputId => {
            const input = document.getElementById(inputId) as HTMLInputElement;
            if (input) input.value = '';
        });

        this.setFieldWarning('aircraft-id-input', null);
        this.setFieldWarning('aircraft-spd-input', null);
        this.typeDropdown?.hide();
        const typeWarning = document.getElementById('aircraft-type-warning');
        if (typeWarning) typeWarning.style.display = 'none';

        const modeSelect = document.getElementById('aircraft-creation-mode') as HTMLSelectElement;
        if (modeSelect) modeSelect.value = 'manual';

        logger.debug('AircraftCreationForm', 'Closed aircraft creation modal');
    }

    private updateCreationMode(): void {
        const modeSelect = document.getElementById('aircraft-creation-mode') as HTMLSelectElement;
        const mode = modeSelect?.value || 'manual';
        this.creationMode = mode as 'manual' | 'map';

        const manual = mode === 'manual';
        const show = (id: string, display: string | false) => {
            const element = document.getElementById(id);
            if (element) element.style.display = display || 'none';
        };
        show('manual-position-fields', manual && 'block');
        show('create-aircraft-submit', manual && 'inline-block');
        show('map-drawing-instruction', !manual && 'block');
        show('start-aircraft-drawing', !manual && 'inline-block');
    }

    /** Enter mirrors the visible button: Create Aircraft (manual) or Start Drawing (map). */
    private onSubmitClick(): void {
        if (this.creationMode === 'manual') {
            this.createAircraftManual();
        } else {
            this.onStartDrawingClick();
        }
    }

    /**
     * Read and validate the fields shared by manual and map mode. Alerts,
     * focuses the offending field and returns null when one is invalid.
     */
    private readFormData(): AircraftCreationData | null {
        const idInput = document.getElementById('aircraft-id-input') as HTMLInputElement;
        const typeInput = document.getElementById('aircraft-type-input') as HTMLInputElement;

        const id = idInput?.value.trim();
        if (!id) {
            alert('Please enter an aircraft ID');
            idInput?.focus();
            return null;
        }
        this.updateAircraftIdWarning();

        const actype = typeInput?.value.trim();
        if (!actype) {
            alert('Please enter an aircraft type');
            typeInput?.focus();
            return null;
        }

        // BlueSky accepts negative values and flies them: underground, or
        // backwards at a negative airspeed.
        const altDisplay = this.readNumericInput('aircraft-alt-input', 'Altitude', { min: 0 });
        if (altDisplay === null) return null;
        const spdDisplay = this.readNumericInput('aircraft-spd-input', 'Speed', { min: 0 });
        if (spdDisplay === null) return null;

        return {
            id,
            actype,
            altDisplay,
            altUnit: this.getCurrentAltitudeUnit(),
            spdDisplay,
            spdUnit: this.getCurrentSpeedUnit()
        };
    }

    /** Read a numeric input (see parseNumericField); alerts, focuses it and returns null when invalid. */
    private readNumericInput(inputId: string, label: string, range?: NumericRange): number | null {
        const input = document.getElementById(inputId) as HTMLInputElement;
        const result = parseNumericField(input?.value ?? '', label, range);
        if (!result.ok) {
            alert(result.message);
            input?.focus();
            return null;
        }
        return result.value;
    }

    private onStartDrawingClick(): void {
        const data = this.readFormData();
        if (!data) return;

        this.closeModal();
        this.onStartDrawing(data);
    }

    private setupAircraftTypeAutocomplete(): void {
        const typeInput = document.getElementById('aircraft-type-input') as HTMLInputElement;
        const wrapper = typeInput?.closest('.actype-input-wrapper') as HTMLElement | null;
        if (!typeInput || !wrapper) return;

        this.typeDropdown = new Dropdown<string>({
            container: wrapper,
            rootClass: 'modal-actype-dropdown',
            itemClass: 'modal-actype-dropdown-item',
            renderItem: (type) => type,
            onSelect: (type) => {
                typeInput.value = type;
                this.typeDropdown?.hide();
                this.updateAircraftTypeWarning();
                typeInput.focus();
            }
        });

        typeInput.addEventListener('input', () => {
            this.updateAircraftTypeDropdown();
            this.updateAircraftTypeWarning();
        });

        typeInput.addEventListener('focus', () => this.updateAircraftTypeDropdown());

        // On keydown, so preventDefault also cancels the Enter-as-submit keypress.
        typeInput.addEventListener('keydown', (e: KeyboardEvent) => {
            if (this.typeDropdown?.handleKey(e.key)) {
                e.preventDefault();
            }
        });

        // Hide dropdown on blur (with a small delay so mousedown selection
        // fires). The field has settled, so the warning check turns strict.
        typeInput.addEventListener('blur', () => {
            setTimeout(() => {
                this.typeDropdown?.hide();
                this.updateAircraftTypeWarning(true);
            }, 150);
        });
    }

    private updateAircraftTypeDropdown(): void {
        const typeInput = document.getElementById('aircraft-type-input') as HTMLInputElement;
        if (!typeInput || !this.typeDropdown) return;

        const upperPartial = typeInput.value.trim().toUpperCase();
        const filtered = rankByPrefixThenContains(OPENAP_AIRCRAFT_TYPES, upperPartial);

        // Hide if exact-only match (nothing left to pick) or no matches at all
        // (let the user type a custom type freely).
        if (filtered.length === 0 || (filtered.length === 1 && filtered[0] === upperPartial)) {
            this.typeDropdown.hide();
            return;
        }

        this.typeDropdown.setItems(filtered);
    }

    /**
     * Advisory warning for a type outside the openap list (custom types are
     * allowed). While typing (`settled` false) it stays hidden as long as the
     * value can still complete to an openap type ("A3" towards "A320").
     */
    private updateAircraftTypeWarning(settled = false): void {
        const typeInput = document.getElementById('aircraft-type-input') as HTMLInputElement;
        const warning = document.getElementById('aircraft-type-warning') as HTMLElement;
        if (!typeInput || !warning) return;

        const value = typeInput.value.trim();
        const ok =
            value.length === 0 ||
            isOpenapAircraftType(value) ||
            (!settled && hasOpenapTypeCandidates(value));

        if (ok) {
            warning.style.display = 'none';
        } else {
            warning.textContent = `openap library does not include "${value.toUpperCase()}"`;
            warning.style.display = 'block';
        }
    }

    private aircraftExists(aircraftId: string): boolean {
        const ids = window.app?.getState().aircraftData?.id;
        if (!ids) return false;

        const upperCaseId = aircraftId.toUpperCase();
        return ids.some(existingId => existingId.toUpperCase() === upperCaseId);
    }

    /**
     * Refresh the duplicate-ID warning. Advisory only: a duplicate CRE may be
     * intentional, and BlueSky answers it with its own error.
     */
    private updateAircraftIdWarning(): void {
        const idInput = document.getElementById('aircraft-id-input') as HTMLInputElement;
        const id = idInput?.value.trim();
        this.setFieldWarning(
            'aircraft-id-input',
            id && this.aircraftExists(id) ? `Aircraft "${id.toUpperCase()}" already exists` : null
        );
    }

    /**
     * Warn when BlueSky would read the entered speed as a Mach number (see
     * machMisreadOfKnots). Advisory only: the threshold is a BlueSky setting
     * (CASMACHTHR) that the server may have changed.
     */
    private updateSpeedWarning(): void {
        const input = document.getElementById('aircraft-spd-input') as HTMLInputElement;
        const knots = Math.round(DataProcessor.speedToKnots(Number(input?.value), this.getCurrentSpeedUnit()));
        const mach = machMisreadOfKnots(knots);
        this.setFieldWarning(
            'aircraft-spd-input',
            mach === null
                ? null
                : `BlueSky reads ${knots} kt as Mach ${mach.toFixed(2)}: speeds under ` +
                  `${MIN_CAS_KNOTS} kt are taken as a Mach number. Use 0 or at least ${MIN_CAS_KNOTS} kt.`
        );
    }

    /**
     * Show (or with null, hide) an orange advisory warning under an input.
     * The <small> element is created on first use, right after the input.
     */
    private setFieldWarning(inputId: string, message: string | null): void {
        const input = document.getElementById(inputId) as HTMLInputElement;
        if (!input) return;

        const warningId = inputId.replace(/-input$/, '-warning');
        let warning = document.getElementById(warningId);

        input.style.borderColor = message ? '#ff9800' : '';
        input.style.borderWidth = message ? '2px' : '';

        if (!message) {
            if (warning) warning.style.display = 'none';
            return;
        }
        if (!warning) {
            warning = document.createElement('small');
            warning.id = warningId;
            warning.className = 'modal-field-warning';
            input.insertAdjacentElement('afterend', warning);
        }
        warning.textContent = message;
        warning.style.display = 'block';
    }

    private createAircraftManual(): void {
        const data = this.readFormData();
        if (!data) return;

        const latitude = this.readNumericInput('aircraft-lat-input', 'Latitude', { min: -90, max: 90 });
        if (latitude === null) return;
        const longitude = this.readNumericInput('aircraft-lon-input', 'Longitude', { min: -180, max: 180 });
        if (longitude === null) return;
        const heading = this.readNumericInput('aircraft-hdg-input', 'Heading', { min: 0, max: 360 });
        if (heading === null) return;

        sendCreCommand(data, latitude, longitude, heading);
        this.closeModal();
    }
}
