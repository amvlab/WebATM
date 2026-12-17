// @vitest-environment happy-dom
/**
 * ServerManager status probe: the pill shows the latest request only, and
 * resetStatus() discards a probe that is still in flight.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

vi.mock('../core/ConnectionStatusService', () => ({
    connectionStatus: { subscribe: vi.fn() }
}));

// The module's singleton probes once at import; keep that off the network.
vi.hoisted(() => {
    globalThis.fetch = (() => new Promise(() => {})) as typeof fetch;
});

import { ServerManager } from './ServerManager';
import type { ServerStatusResponse } from '../data/types';

type Resolve = (data: ServerStatusResponse) => void;

const RUNNING: ServerStatusResponse = {
    status: 'success',
    running: true,
    message: 'Server running (Ports: 11000, 11001)'
};
const DOWN: ServerStatusResponse = {
    status: 'success',
    running: false,
    message: 'Server not accessible (Ports not listening)'
};

describe('ServerManager status probe', () => {
    let pending: Resolve[];
    let manager: ServerManager;
    let events: string[];
    const onStatus = (e: DocumentEventMap['serverStatusUpdate']): void => {
        events.push(e.detail.status);
    };

    const text = (): string | null =>
        document.getElementById('server-status-text-modal')!.textContent;
    const indicatorClasses = (): string =>
        document.getElementById('server-status-indicator-modal')!.className;

    /** Answer the n-th fetch (0-based) and let the awaiting probe continue. */
    async function reply(n: number, data: ServerStatusResponse): Promise<void> {
        pending[n](data);
        await new Promise((r) => setTimeout(r, 0));
    }

    beforeEach(async () => {
        document.body.innerHTML = `
            <span id="server-status-indicator-modal" class="status-indicator status-unknown"></span>
            <span id="server-status-text-modal">Server Status: Checking...</span>
        `;
        pending = [];
        events = [];
        vi.stubGlobal(
            'fetch',
            vi.fn(
                () =>
                    new Promise((resolve) => {
                        pending.push((data) => resolve({ json: async () => data }));
                    })
            )
        );
        document.addEventListener('serverStatusUpdate', onStatus);

        // The constructor fires an initial probe (fetch #0); settle it.
        manager = new ServerManager();
        await reply(0, DOWN);
        pending = [];
        events = [];
    });

    afterEach(() => {
        document.removeEventListener('serverStatusUpdate', onStatus);
        manager.destroy();
        vi.unstubAllGlobals();
    });

    it('POSTs the hostname when one is given, GETs otherwise', async () => {
        void manager.checkServerStatus('10.0.0.5');
        void manager.checkServerStatus();

        const calls = vi.mocked(fetch).mock.calls.slice(-2);
        expect(calls[0][1]).toMatchObject({
            method: 'POST',
            body: JSON.stringify({ hostname: '10.0.0.5' })
        });
        expect(calls[1][1]).toBeUndefined();
    });

    it('renders the probe result and swaps the indicator class', async () => {
        const done = manager.checkServerStatus('localhost');
        await reply(0, RUNNING);
        await done;

        expect(text()).toBe(RUNNING.message);
        expect(indicatorClasses()).toBe('status-indicator status-running');
        expect(manager.getServerStatus()).toBe('running');
        expect(events).toEqual(['running']);
    });

    it('drops a slow reply that a newer probe has superseded', async () => {
        void manager.checkServerStatus('slow-host');
        void manager.checkServerStatus('localhost');

        await reply(1, RUNNING);
        await reply(0, DOWN);

        expect(text()).toBe(RUNNING.message);
        expect(manager.getServerStatus()).toBe('running');
        expect(events).toEqual(['running']);
    });

    it('resetStatus() discards a probe still in flight', async () => {
        void manager.checkServerStatus('localhost');
        manager.resetStatus();
        await reply(0, RUNNING);

        expect(text()).toBe('Click "Check Status"');
        expect(indicatorClasses()).toBe('status-indicator status-unknown');
        expect(events).toEqual(['unknown']);
    });

    it('a failed stale probe does not overwrite the newer result', async () => {
        vi.mocked(fetch).mockRejectedValueOnce(new Error('network down'));
        void manager.checkServerStatus('bad-host');
        void manager.checkServerStatus('localhost');
        await reply(0, RUNNING);

        // Asserting on events, not text: the newer result would paint over a
        // stale "Connection error" and hide it.
        expect(events).toEqual(['running']);
    });
});
