/**
 * DOM update for a status-indicator + status-text element pair (a "status
 * pill" styled by the status-{running,stopped,…} CSS classes). Used by
 * ServerManager; owners keep their own state and event dispatch.
 */

const DEFAULT_STATUS_CLASSES = [
    'status-running',
    'status-stopped',
    'status-unknown',
    'status-starting',
    'status-stopping',
    'status-restarting'
];

export class StatusDisplayManager {
    constructor(
        private readonly textElement: HTMLElement | null,
        private readonly indicatorElement: HTMLElement | null,
        private readonly knownStatusClasses: string[] = DEFAULT_STATUS_CLASSES
    ) {}

    update(message: string, status: string): void {
        if (this.textElement) {
            this.textElement.textContent = message;
        }
        if (this.indicatorElement) {
            for (const cls of this.knownStatusClasses) {
                this.indicatorElement.classList.remove(cls);
            }
            this.indicatorElement.classList.add(`status-${status}`);
        }
    }
}
