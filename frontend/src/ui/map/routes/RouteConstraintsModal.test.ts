// @vitest-environment happy-dom
/**
 * Tests for RouteConstraintsModal close/submit semantics: every way of
 * closing the modal (Cancel button, X, backdrop, Escape all funnel through
 * ModalManager.close) must report exactly one cancel while a route is
 * pending, and a successful submit must report complete - not cancel.
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { RouteConstraintsModal } from './RouteConstraintsModal';
import { modalManager } from '../../ModalManager';
import type { App } from '../../../core/App';

const MODAL_ID = 'route-constraints-modal';

function buildModalDom(): void {
    document.body.innerHTML =
        `<div id="${MODAL_ID}" class="modal" style="display: none;">` +
        `  <button id="${MODAL_ID}-close"></button>` +
        '  <span id="route-constraints-target"></span>' +
        '  <input type="checkbox" id="route-constraints-bulk-toggle" checked>' +
        '  <div id="route-constraints-bulk-inputs">' +
        '    <input type="number" id="route-constraints-bulk-alt">' +
        '    <input type="number" id="route-constraints-bulk-spd">' +
        '  </div>' +
        '  <table id="route-constraints-table"><tbody></tbody></table>' +
        '  <button id="submit-route-constraints-btn"></button>' +
        '  <button id="cancel-route-constraints-btn"></button>' +
        '</div>';
    modalManager.registerModal(MODAL_ID);
}

describe('RouteConstraintsModal', () => {
    let sendCommand: ReturnType<typeof vi.fn<(cmd: string) => Promise<boolean>>>;
    let onComplete: ReturnType<typeof vi.fn<() => void>>;
    let onCancel: ReturnType<typeof vi.fn<() => void>>;

    function makeModal(): RouteConstraintsModal {
        const app = {
            sendCommand,
            getConsole: () => null,
        } as unknown as App;
        return new RouteConstraintsModal(app, onComplete, onCancel);
    }

    beforeEach(() => {
        buildModalDom();
        sendCommand = vi.fn<(cmd: string) => Promise<boolean>>(async () => true);
        onComplete = vi.fn<() => void>();
        onCancel = vi.fn<() => void>();
        vi.stubGlobal('alert', vi.fn());
    });

    it('reports a single cancel when the modal is closed while a route is pending', () => {
        const modal = makeModal();
        modal.show('KL204', [{ lat: 52, lng: 4 }], 'ft', 'knots');
        expect(modalManager.isOpen(MODAL_ID)).toBe(true);

        // Any close path (X, backdrop, Escape) funnels through here.
        modalManager.close(MODAL_ID);
        expect(onCancel).toHaveBeenCalledTimes(1);
        expect(onComplete).not.toHaveBeenCalled();

        // A second close (already closed) must not cancel again.
        modalManager.close(MODAL_ID);
        expect(onCancel).toHaveBeenCalledTimes(1);
    });

    it('the Cancel button closes the modal and cancels the pending route', () => {
        const modal = makeModal();
        modal.show('KL204', [{ lat: 52, lng: 4 }], 'ft', 'knots');

        (document.getElementById('cancel-route-constraints-btn') as HTMLButtonElement).click();
        expect(modalManager.isOpen(MODAL_ID)).toBe(false);
        expect(onCancel).toHaveBeenCalledTimes(1);
        expect(onComplete).not.toHaveBeenCalled();
    });

    it('submit sends ADDWPT per waypoint, completes, and does not cancel', async () => {
        const modal = makeModal();
        modal.show('KL204', [{ lat: 52, lng: 4 }], 'ft', 'knots');

        (document.getElementById('submit-route-constraints-btn') as HTMLButtonElement).click();
        await vi.waitFor(() => expect(onComplete).toHaveBeenCalledTimes(1));

        expect(sendCommand).toHaveBeenCalledWith('ADDWPT KL204 52.000000,4.000000');
        expect(modalManager.isOpen(MODAL_ID)).toBe(false);
        expect(onCancel).not.toHaveBeenCalled();
    });

    it('sends a real-world longitude for a waypoint drawn past the date line', async () => {
        const modal = makeModal();
        modal.show('KL204', [{ lat: -17, lng: 178 }, { lat: -14, lng: 188 }], 'ft', 'knots');

        (document.getElementById('submit-route-constraints-btn') as HTMLButtonElement).click();
        await vi.waitFor(() => expect(onComplete).toHaveBeenCalledTimes(1));

        expect(sendCommand).toHaveBeenCalledWith('ADDWPT KL204 -17.000000,178.000000');
        expect(sendCommand).toHaveBeenCalledWith('ADDWPT KL204 -14.000000,-172.000000');
    });

    it('a second submit click while commands are still sending is ignored', async () => {
        const resolvers: Array<(ok: boolean) => void> = [];
        sendCommand = vi.fn<(cmd: string) => Promise<boolean>>(
            () => new Promise<boolean>(resolve => { resolvers.push(resolve); })
        );
        const modal = makeModal();
        modal.show('KL204', [{ lat: 52, lng: 4 }], 'ft', 'knots');

        const submitBtn = document.getElementById('submit-route-constraints-btn') as HTMLButtonElement;
        submitBtn.click();
        submitBtn.click(); // double-click: must not start a second send loop
        expect(sendCommand).toHaveBeenCalledTimes(1);
        expect(submitBtn.disabled).toBe(true);

        resolvers[0](true);
        await vi.waitFor(() => expect(onComplete).toHaveBeenCalledTimes(1));
        expect(sendCommand).toHaveBeenCalledTimes(1);
        expect(submitBtn.disabled).toBe(false);
        expect(onCancel).not.toHaveBeenCalled();
    });

    it('closing the modal mid-send is not reported as a cancel', async () => {
        const resolvers: Array<(ok: boolean) => void> = [];
        sendCommand = vi.fn<(cmd: string) => Promise<boolean>>(
            () => new Promise<boolean>(resolve => { resolvers.push(resolve); })
        );
        const modal = makeModal();
        modal.show('KL204', [{ lat: 52, lng: 4 }], 'ft', 'knots');

        (document.getElementById('submit-route-constraints-btn') as HTMLButtonElement).click();
        modalManager.close(MODAL_ID);
        expect(onCancel).not.toHaveBeenCalled();

        resolvers[0](true);
        await vi.waitFor(() => expect(onComplete).toHaveBeenCalledTimes(1));
        expect(onCancel).not.toHaveBeenCalled();
    });

    it('bulk constraints apply to every waypoint on submit', async () => {
        const modal = makeModal();
        modal.show(
            'KL204',
            [{ lat: 52, lng: 4 }, { lat: 53, lng: 5 }],
            'ft',
            'knots'
        );

        (document.getElementById('route-constraints-bulk-alt') as HTMLInputElement).value = '20000';
        (document.getElementById('route-constraints-bulk-spd') as HTMLInputElement).value = '300';

        (document.getElementById('submit-route-constraints-btn') as HTMLButtonElement).click();
        await vi.waitFor(() => expect(onComplete).toHaveBeenCalledTimes(1));

        expect(sendCommand).toHaveBeenCalledWith('ADDWPT KL204 52.000000,4.000000,20000,300');
        expect(sendCommand).toHaveBeenCalledWith('ADDWPT KL204 53.000000,5.000000,20000,300');
        expect(onCancel).not.toHaveBeenCalled();
    });

    it('a speed-only constraint keeps an empty altitude slot instead of dropping the speed', async () => {
        const modal = makeModal();
        modal.show('KL204', [{ lat: 52, lng: 4 }], 'ft', 'knots');

        (document.getElementById('route-constraints-bulk-spd') as HTMLInputElement).value = '300';

        (document.getElementById('submit-route-constraints-btn') as HTMLButtonElement).click();
        await vi.waitFor(() => expect(onComplete).toHaveBeenCalledTimes(1));

        expect(sendCommand).toHaveBeenCalledWith('ADDWPT KL204 52.000000,4.000000,,300');
    });

    it('an altitude-only constraint omits the speed argument', async () => {
        const modal = makeModal();
        modal.show('KL204', [{ lat: 52, lng: 4 }], 'ft', 'knots');

        (document.getElementById('route-constraints-bulk-alt') as HTMLInputElement).value = '20000';

        (document.getElementById('submit-route-constraints-btn') as HTMLButtonElement).click();
        await vi.waitFor(() => expect(onComplete).toHaveBeenCalledTimes(1));

        expect(sendCommand).toHaveBeenCalledWith('ADDWPT KL204 52.000000,4.000000,20000');
    });

    it('a failed send keeps the modal open and a retry resumes with the unsent waypoints only', async () => {
        // First waypoint sends, second fails (connection dropped), then the
        // connection recovers for the retry.
        sendCommand = vi.fn<(cmd: string) => Promise<boolean>>()
            .mockResolvedValueOnce(true)
            .mockResolvedValueOnce(false)
            .mockResolvedValue(true);
        const modal = makeModal();
        modal.show('KL204', [{ lat: 52, lng: 4 }, { lat: 53, lng: 5 }], 'ft', 'knots');

        const submitBtn = document.getElementById('submit-route-constraints-btn') as HTMLButtonElement;
        submitBtn.click();
        await vi.waitFor(() => expect(sendCommand).toHaveBeenCalledTimes(2));
        await vi.waitFor(() => expect(submitBtn.disabled).toBe(false));

        // The route must survive the failure: modal stays open, no callback.
        expect(modalManager.isOpen(MODAL_ID)).toBe(true);
        expect(onComplete).not.toHaveBeenCalled();
        expect(onCancel).not.toHaveBeenCalled();

        // Retry: only the failed waypoint is re-sent — the first one is
        // already in BlueSky and re-sending it would duplicate it.
        submitBtn.click();
        await vi.waitFor(() => expect(onComplete).toHaveBeenCalledTimes(1));
        expect(sendCommand).toHaveBeenCalledTimes(3);
        expect(sendCommand).toHaveBeenNthCalledWith(2, 'ADDWPT KL204 53.000000,5.000000');
        expect(sendCommand).toHaveBeenNthCalledWith(3, 'ADDWPT KL204 53.000000,5.000000');
        expect(modalManager.isOpen(MODAL_ID)).toBe(false);
        expect(onCancel).not.toHaveBeenCalled();
    });

    it('a send that throws keeps the modal open for a retry as well', async () => {
        sendCommand = vi.fn<(cmd: string) => Promise<boolean>>()
            .mockRejectedValueOnce(new Error('socket error'))
            .mockResolvedValue(true);
        const modal = makeModal();
        modal.show('KL204', [{ lat: 52, lng: 4 }], 'ft', 'knots');

        const submitBtn = document.getElementById('submit-route-constraints-btn') as HTMLButtonElement;
        submitBtn.click();
        await vi.waitFor(() => expect(sendCommand).toHaveBeenCalledTimes(1));
        await vi.waitFor(() => expect(submitBtn.disabled).toBe(false));

        expect(modalManager.isOpen(MODAL_ID)).toBe(true);
        expect(onComplete).not.toHaveBeenCalled();
        expect(onCancel).not.toHaveBeenCalled();

        submitBtn.click();
        await vi.waitFor(() => expect(onComplete).toHaveBeenCalledTimes(1));
        expect(onCancel).not.toHaveBeenCalled();
    });

    it('a failure after the modal was closed mid-send reports a single cancel', async () => {
        const resolvers: Array<(ok: boolean) => void> = [];
        sendCommand = vi.fn<(cmd: string) => Promise<boolean>>(
            () => new Promise<boolean>(resolve => { resolvers.push(resolve); })
        );
        const modal = makeModal();
        modal.show('KL204', [{ lat: 52, lng: 4 }], 'ft', 'knots');

        (document.getElementById('submit-route-constraints-btn') as HTMLButtonElement).click();
        modalManager.close(MODAL_ID);
        expect(onCancel).not.toHaveBeenCalled(); // suppressed while sending

        resolvers[0](false); // ...but the send then fails with the modal gone
        await vi.waitFor(() => expect(onCancel).toHaveBeenCalledTimes(1));
        expect(onComplete).not.toHaveBeenCalled();
    });

    it('a fresh show() after a failed send restarts from the first waypoint', async () => {
        sendCommand = vi.fn<(cmd: string) => Promise<boolean>>()
            .mockResolvedValueOnce(true)
            .mockResolvedValueOnce(false)
            .mockResolvedValue(true);
        const modal = makeModal();
        modal.show('KL204', [{ lat: 52, lng: 4 }, { lat: 53, lng: 5 }], 'ft', 'knots');

        const submitBtn = document.getElementById('submit-route-constraints-btn') as HTMLButtonElement;
        submitBtn.click();
        await vi.waitFor(() => expect(sendCommand).toHaveBeenCalledTimes(2));

        // Abandon the pending route and draw a new one: the resume index
        // must not leak into the new route.
        modalManager.close(MODAL_ID);
        expect(onCancel).toHaveBeenCalledTimes(1);
        modal.show('PH101', [{ lat: 50, lng: 3 }], 'ft', 'knots');
        submitBtn.click();
        await vi.waitFor(() => expect(onComplete).toHaveBeenCalledTimes(1));
        expect(sendCommand).toHaveBeenLastCalledWith('ADDWPT PH101 50.000000,3.000000');
    });

    it('converts constraints from the captured units to feet and knots', async () => {
        const modal = makeModal();
        modal.show('KL204', [{ lat: 52, lng: 4 }], 'fl', 'km/h');

        (document.getElementById('route-constraints-bulk-alt') as HTMLInputElement).value = '100';
        (document.getElementById('route-constraints-bulk-spd') as HTMLInputElement).value = '555.6';

        (document.getElementById('submit-route-constraints-btn') as HTMLButtonElement).click();
        await vi.waitFor(() => expect(onComplete).toHaveBeenCalledTimes(1));

        // FL100 -> 10000 ft; 555.6 km/h -> 300 kt
        expect(sendCommand).toHaveBeenCalledWith('ADDWPT KL204 52.000000,4.000000,10000,300');
    });
});
