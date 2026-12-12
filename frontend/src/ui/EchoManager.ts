import { logger } from '../utils/Logger';
import { onDOMReady, isNearBottom, scrollToBottom } from '../utils/dom';

// WebATM's own notices carry a timestamp; BlueSky replies carry their node id.
const TIMESTAMPED_TYPES = new Set(['success', 'warning', 'error']);

function span(className: string, text: string): HTMLSpanElement {
    const el = document.createElement('span');
    el.className = className;
    el.textContent = text;
    return el;
}

/**
 * Renders the Echo pane: BlueSky command replies and WebATM status notices.
 */
export class EchoManager {
    private static readonly MAX_MESSAGES = 100;

    private echoOutput: HTMLElement | null = null;
    // False while the user is scrolled up reading older output.
    private followTail = true;

    constructor() {
        onDOMReady(() => this.initializeElements());
    }

    private initializeElements(): void {
        const output = document.getElementById('echo-output');
        this.echoOutput = output;
        if (!output) {
            logger.warn('EchoManager', 'Echo output element not found - echo messages will only appear in browser console');
        }
        // Tracked on scroll (not per message) so scrolling up and then
        // switching tabs is remembered; a hidden pane fires no scroll events.
        output?.addEventListener('scroll', () => {
            this.followTail = isNearBottom(output);
        });
        document.getElementById('clear-echo')?.addEventListener('click', () => this.clear());
    }

    /**
     * Add a message to the echo output.
     * @param message The message text; newlines are kept (BlueSky replies such as POS are multi-line)
     * @param type The message type (info, error, warning, success)
     * @param nodeId Node shown in front of BlueSky replies (info messages)
     */
    public addMessage(message: string, type: string = 'info', nodeId?: string): void {
        switch (type) {
            case 'error':
                logger.error('EchoManager', message);
                break;
            case 'warning':
                logger.warn('EchoManager', message);
                break;
            default:
                logger.info('EchoManager', message);
                break;
        }

        const output = this.echoOutput;
        if (output) {
            const line = document.createElement('div');
            line.className = `echo-line echo-${type}`;
            // The space keeps prefix and text apart when the pane is copied.
            if (TIMESTAMPED_TYPES.has(type)) {
                line.append(span('echo-timestamp', new Date().toLocaleTimeString()), ' ');
            } else if (nodeId) {
                line.append(span('echo-node-id', nodeId), ' ');
            }
            line.appendChild(span('echo-text', message.trimEnd()));
            output.appendChild(line);

            while (output.children.length > EchoManager.MAX_MESSAGES) {
                output.firstElementChild?.remove();
            }
            if (this.followTail) scrollToBottom(output);
        }

        document.dispatchEvent(new CustomEvent('echoMessageAdded', {
            detail: { message, type, nodeId, timestamp: new Date() }
        }));
    }

    public warning(message: string): void {
        this.addMessage(message, 'warning');
    }

    public error(message: string): void {
        this.addMessage(message, 'error');
    }

    public success(message: string): void {
        this.addMessage(message, 'success');
    }

    public clear(): void {
        this.echoOutput?.replaceChildren();
        this.followTail = true;
    }

    /** Call after the pane is revealed: messages added while hidden could not be scrolled to. */
    public onShown(): void {
        if (this.echoOutput && this.followTail) scrollToBottom(this.echoOutput);
    }
}

export const echoManager = new EchoManager();
