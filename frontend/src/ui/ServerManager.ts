import { connectionStatus } from '../core/ConnectionStatusService';
import { ServerStatus, ServerStatusResponse } from '../data/types';
import { logger } from '../utils/Logger';
import { onDOMReady } from '../utils/dom';
import { StatusDisplayManager } from './StatusDisplayManager';

/** Probes the BlueSky server ports and renders the Settings status pill. */
export class ServerManager {
    private statusCheckInterval: number | null = null;
    private currentServerStatus: ServerStatus = 'unknown';
    private isConnectedToBlueSky = false;
    private statusDisplay: StatusDisplayManager | null = null;

    // Bumped by every probe and by resetStatus() so stale replies are dropped
    private statusRequestId = 0;

    constructor() {
        logger.debug('ServerManager', 'Constructor called');
        onDOMReady(() => this.initializeElements());
    }

    private initializeElements(): void {
        logger.debug('ServerManager', 'initializeElements called');
        this.statusDisplay = new StatusDisplayManager(
            document.getElementById('server-status-text-modal'),
            document.getElementById('server-status-indicator-modal')
        );

        // Probe periodically only while connected to BlueSky
        connectionStatus.subscribe((status) => {
            const wasConnected = this.isConnectedToBlueSky;
            this.isConnectedToBlueSky = status.blueSkyConnected;

            if (this.isConnectedToBlueSky && !wasConnected) {
                logger.info('ServerManager', 'BlueSky connected - starting periodic status checks');
                this.startStatusChecking();
            } else if (!this.isConnectedToBlueSky && wasConnected) {
                logger.info('ServerManager', 'BlueSky disconnected - stopping periodic status checks');
                this.stopStatusChecking();
            }
        });

        // Initial check regardless of connection state
        this.checkServerStatus();
    }

    /**
     * Probe the BlueSky ports and show the result, unless a newer probe or
     * resetStatus() came after.
     * @param hostname Host to probe (defaults to the backend's configured server)
     */
    public async checkServerStatus(hostname?: string): Promise<void> {
        const requestId = ++this.statusRequestId;
        const isLatest = (): boolean => requestId === this.statusRequestId;

        try {
            const response = hostname
                ? await fetch('/api/server/status', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ hostname })
                })
                : await fetch('/api/server/status');

            const data: ServerStatusResponse = await response.json();
            if (!isLatest()) return;

            if (data.status === 'success') {
                this.updateStatus(data.message, data.running ? 'running' : 'stopped');
            } else {
                this.updateStatus('Error checking status', 'unknown');
            }
        } catch (error) {
            logger.error('ServerManager', 'Error checking server status:', error);
            if (isLatest()) this.updateStatus('Connection error', 'unknown');
        }
    }

    /** Probe now, then every 10 seconds. */
    private startStatusChecking(): void {
        this.stopStatusChecking();
        this.checkServerStatus();
        this.statusCheckInterval = window.setInterval(() => {
            this.checkServerStatus();
        }, 10000);
    }

    private stopStatusChecking(): void {
        if (this.statusCheckInterval !== null) {
            logger.debug('ServerManager', 'Stopping periodic status checks');
            clearInterval(this.statusCheckInterval);
            this.statusCheckInterval = null;
        }
    }

    private updateStatus(message: string, status: ServerStatus): void {
        this.currentServerStatus = status;
        this.statusDisplay?.update(message, status);
        document.dispatchEvent(new CustomEvent('serverStatusUpdate', {
            detail: { status, message }
        }));
    }

    public getServerStatus(): ServerStatus {
        return this.currentServerStatus;
    }

    /**
     * Reset to "not checked" when the last probe no longer applies (manual
     * disconnect, host field edited); also discards any probe in flight.
     */
    public resetStatus(): void {
        this.statusRequestId++;
        this.updateStatus('Click "Check Status"', 'unknown');
        logger.debug('ServerManager', 'Server status reset to initial state');
    }

    public destroy(): void {
        this.stopStatusChecking();
    }
}

export const serverManager = new ServerManager();