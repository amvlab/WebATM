// @vitest-environment happy-dom
/**
 * Tests for SocketManager's handling of the `initial_data` snapshot and the
 * poly/polyline shape events, against a mocked socket.io client.
 *
 * The snapshot field names must match the backend payload built by
 * `DataManager.get_current_data()` (`sim_data`, `traffic_data`, ...), and
 * fields cleared to `{}` on proxy disconnect must be treated as absent.
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';

type EventCallback = (data: unknown) => void;

const mockSocket = vi.hoisted(() => ({
    listeners: new Map<string, EventCallback>(),
    on(event: string, cb: EventCallback) {
        this.listeners.set(event, cb);
    },
    fire(event: string, data?: unknown) {
        this.listeners.get(event)?.(data);
    },
    // The Manager (socket.io) - carries the reconnect lifecycle events.
    io: {
        listeners: new Map<string, EventCallback>(),
        on(event: string, cb: EventCallback) {
            this.listeners.set(event, cb);
        },
        fire(event: string, data?: unknown) {
            this.listeners.get(event)?.(data);
        },
    },
    emit: vi.fn(),
    connect: vi.fn(),
    disconnect: vi.fn(),
    removeAllListeners: vi.fn(),
    connected: true,
}));

vi.mock('socket.io-client', () => ({
    io: vi.fn(() => mockSocket),
}));

import { SocketManager } from './SocketManager';
import { StateManager } from './StateManager';
import { AircraftData, NodeInfo, SimInfo } from '../data/types';
import { connectionStatus } from './ConnectionStatusService';

const simInfo = (): SimInfo => ({
    speed: 1, simdt: 0.05, simt: 10, simutc: '', ntraf: 1, state: 2, scenname: 'test',
}) as unknown as SimInfo;

const aircraftData = (): AircraftData => ({
    id: ['KL204'], lat: [52.3], lon: [4.8], alt: [3000], tas: [250], trk: [90], vs: [0],
}) as unknown as AircraftData;

describe('SocketManager initial_data snapshot', () => {
    let stateManager: StateManager;

    beforeEach(() => {
        mockSocket.listeners.clear();
        mockSocket.io.listeners.clear();
        stateManager = new StateManager();
        new SocketManager(stateManager);
    });

    it('applies sim_data and traffic_data from the snapshot', () => {
        mockSocket.fire('initial_data', {
            sim_data: simInfo(),
            traffic_data: aircraftData(),
        });

        expect(stateManager.getState().simInfo?.scenname).toBe('test');
        expect(stateManager.getState().aircraftData?.id).toEqual(['KL204']);
    });

    it('ignores fields cleared to empty objects (proxy disconnected)', () => {
        mockSocket.fire('initial_data', {
            sim_data: {},
            traffic_data: {},
            cmddict: {},
            poly_data: {},
            polyline_data: {},
        });

        expect(stateManager.getState().simInfo).toBeNull();
        expect(stateManager.getState().aircraftData).toBeNull();
        expect(stateManager.getState().cmddict).toBeNull();
        expect(stateManager.getShapeCount()).toBe(0);
    });

    it('loads cmddict and batched shapes from the snapshot', () => {
        mockSocket.fire('initial_data', {
            cmddict: { CRE: { help: 'create' } },
            poly_data: { polys: { zone1: { name: 'zone1', lat: [52, 52.1, 52.2], lon: [4, 4.1, 4.2] } } },
            polyline_data: { polys: { line1: { name: 'line1', lat: [52, 53], lon: [4, 5] } } },
        });

        expect(stateManager.getState().cmddict).toHaveProperty('CRE');
        expect(stateManager.getShape('zone1')?.type).toBe('polygon');
        expect(stateManager.getShape('line1')?.type).toBe('polyline');
    });
});

describe('SocketManager shape events', () => {
    let stateManager: StateManager;

    beforeEach(() => {
        mockSocket.listeners.clear();
        mockSocket.io.listeners.clear();
        stateManager = new StateManager();
        new SocketManager(stateManager);
    });

    it('stores valid shapes from a poly dictionary payload and skips invalid ones', () => {
        mockSocket.fire('poly', {
            polys: {
                good: { name: 'good', lat: [52, 52.1, 52.2], lon: [4, 4.1, 4.2] },
                bad: { name: 'bad', lat: [], lon: [] },
            },
        });

        expect(stateManager.getShape('good')).toBeDefined();
        expect(stateManager.getShape('bad')).toBeUndefined();
    });

    it('ignores an empty polyline envelope', () => {
        mockSocket.fire('polyline', { polys: {} });
        expect(stateManager.getShapeCount()).toBe(0);
    });
});

describe('SocketManager defwpt (custom waypoints)', () => {
    let stateManager: StateManager;

    beforeEach(() => {
        mockSocket.listeners.clear();
        mockSocket.io.listeners.clear();
        stateManager = new StateManager();
        new SocketManager(stateManager);
    });

    it('replaces the stored waypoints with each complete list', () => {
        const listener = vi.fn();
        stateManager.subscribe('customWaypoints', listener);
        const alpha = { name: 'ALPHA', lat: 52, lon: 4 };

        mockSocket.fire('defwpt', { waypoints: [alpha] });
        expect(stateManager.getState().customWaypoints).toEqual([alpha]);

        mockSocket.fire('defwpt', { waypoints: [] });
        expect(stateManager.getState().customWaypoints).toEqual([]);
        expect(listener).toHaveBeenCalledTimes(2);
    });

    it('ignores a payload without a waypoint list', () => {
        mockSocket.fire('defwpt', { waypoints: [{ name: 'ALPHA', lat: 52, lon: 4 }] });
        mockSocket.fire('defwpt', {});
        expect(stateManager.getState().customWaypoints).toHaveLength(1);
    });
});

describe('SocketManager node_info', () => {
    let stateManager: StateManager;

    const nodeInfo = (nodeIds: string[], activeNode: string | null): NodeInfo => ({
        total_nodes: nodeIds.length,
        active_node: activeNode,
        nodes: Object.fromEntries(
            nodeIds.map((id, i) => [id, { node_num: i + 1, status: 'init', time: '00:00:00' }])
        ),
        servers: {},
    });

    beforeEach(() => {
        mockSocket.listeners.clear();
        mockSocket.io.listeners.clear();
        connectionStatus.reset();
        stateManager = new StateManager();
        new SocketManager(stateManager);
    });

    it('marks BlueSky connected when node_info lists nodes', () => {
        mockSocket.fire('node_info', nodeInfo(['aa01'], 'aa01'));

        expect(connectionStatus.isBlueSkyConnected()).toBe(true);
        expect(stateManager.getState().activeNode).toBe('aa01');
    });

    // What a disconnected proxy answers to get_nodes (the Refresh button).
    it('does not mark BlueSky connected on an empty node_info', () => {
        mockSocket.fire('node_info', nodeInfo([], null));

        expect(connectionStatus.isBlueSkyConnected()).toBe(false);
    });
});

describe('SocketManager reconnect lifecycle', () => {
    let socketManager: SocketManager;

    beforeEach(() => {
        mockSocket.listeners.clear();
        mockSocket.io.listeners.clear();
        socketManager = new SocketManager(new StateManager());
    });

    // socket.io v4 emits these on the Manager; a listener on the Socket
    // itself never fires (the pre-fix bug).
    it('registers reconnect listeners on the manager, not the socket', () => {
        expect(mockSocket.io.listeners.has('reconnect')).toBe(true);
        expect(mockSocket.io.listeners.has('reconnect_error')).toBe(true);
        expect(mockSocket.listeners.has('reconnect')).toBe(false);
        expect(mockSocket.listeners.has('reconnect_error')).toBe(false);
    });

    it('invokes onReconnect when the manager reconnects', () => {
        const onReconnect = vi.fn();
        socketManager.setEventHandlers({ onReconnect });

        mockSocket.io.fire('reconnect', 3);
        expect(onReconnect).toHaveBeenCalledWith(3);
    });

    it('invokes onReconnectError on a failed reconnection attempt', () => {
        const onReconnectError = vi.fn();
        socketManager.setEventHandlers({ onReconnectError });

        const error = new Error('server unreachable');
        mockSocket.io.fire('reconnect_error', error);
        expect(onReconnectError).toHaveBeenCalledWith(error);
    });
});

describe('SocketManager sendCommand', () => {
    let socketManager: SocketManager;

    beforeEach(() => {
        mockSocket.listeners.clear();
        mockSocket.io.listeners.clear();
        mockSocket.emit.mockClear();
        socketManager = new SocketManager(new StateManager());
    });

    it('emits the command and resolves true when connected', async () => {
        mockSocket.fire('connect');

        await expect(socketManager.sendCommand('MCRE 5')).resolves.toBe(true);
        expect(mockSocket.emit).toHaveBeenCalledWith('command', { command: 'MCRE 5' });
    });

    it('resolves false without emitting when not connected', async () => {
        mockSocket.fire('disconnect', 'transport close');

        await expect(socketManager.sendCommand('MCRE 5')).resolves.toBe(false);
        expect(mockSocket.emit).not.toHaveBeenCalledWith('command', expect.anything());
    });
});
