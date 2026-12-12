// @vitest-environment happy-dom
/**
 * Tests for the Echo pane: multi-line BlueSky replies keep their newlines,
 * and the pane follows new messages only while the user is reading the tail
 * (including messages that arrive while another tab hides the pane).
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import type { EchoManager } from './EchoManager';

vi.mock('../utils/Logger', () => ({
    logger: { info: vi.fn(), warn: vi.fn(), error: vi.fn(), debug: vi.fn(), verbose: vi.fn() },
}));

let echo: EchoManager;
let output: HTMLElement;

/** happy-dom has no layout, so give the pane a fixed 100px viewport. */
function stubGeometry(scrollHeight: number): void {
    Object.defineProperty(output, 'scrollHeight', { configurable: true, get: () => scrollHeight });
    Object.defineProperty(output, 'clientHeight', { configurable: true, get: () => 100 });
}

/** The user scrolling the pane (happy-dom fires no scroll event on its own). */
function userScrollsTo(scrollTop: number): void {
    output.scrollTop = scrollTop;
    output.dispatchEvent(new Event('scroll'));
}

beforeEach(async () => {
    vi.resetModules(); // fresh singleton per test
    document.body.innerHTML = `
        <button id="clear-echo"></button>
        <div id="echo-output"></div>
    `;
    output = document.getElementById('echo-output') as HTMLElement;
    echo = (await import('./EchoManager')).echoManager;
});

afterEach(() => {
    document.body.innerHTML = '';
});

describe('EchoManager rendering', () => {
    it('keeps the newlines of a multi-line BlueSky reply in one text element', () => {
        const pos = 'Info on KL204 B738 index = 0\nPos: N52 E004\nHdg: 090   Trk: 090\n';
        echo.addMessage(pos, 'info', '53cf3cfe81');

        const line = output.querySelector('.echo-line.echo-info') as HTMLElement;
        expect(line.querySelector('.echo-node-id')?.textContent).toBe('53cf3cfe81');
        expect(line.textContent?.startsWith('53cf3cfe81 Info on KL204')).toBe(true);
        // The trailing newline is dropped so it cannot render as a blank row.
        expect(line.querySelector('.echo-text')?.textContent).toBe(
            'Info on KL204 B738 index = 0\nPos: N52 E004\nHdg: 090   Trk: 090'
        );
    });

    it('renders markup in a message as text', () => {
        echo.addMessage('<img src=x onerror=alert(1)>', 'info', '<b>node</b>');

        expect(output.querySelector('img, b')).toBeNull();
        expect(output.querySelector('.echo-text')?.textContent).toBe('<img src=x onerror=alert(1)>');
    });

    it.each(['success', 'warning', 'error'])('prefixes %s notices with a timestamp, not the node id', (type) => {
        echo.addMessage('notice', type, 'node1');

        const line = output.querySelector(`.echo-line.echo-${type}`) as HTMLElement;
        expect(line.querySelector('.echo-timestamp')).not.toBeNull();
        expect(line.querySelector('.echo-node-id')).toBeNull();
    });

    it('shows no prefix for an info message without a node id', () => {
        echo.addMessage('plain');

        expect((output.firstElementChild as HTMLElement).children).toHaveLength(1);
    });

    it('keeps only the newest 100 messages', () => {
        for (let i = 0; i < 105; i++) echo.addMessage(`m${i}`);

        expect(output.children).toHaveLength(100);
        expect(output.firstElementChild?.textContent).toBe('m5');
        expect(output.lastElementChild?.textContent).toBe('m104');
    });

    it('announces every message on the document', () => {
        const heard = vi.fn();
        document.addEventListener('echoMessageAdded', (e) => heard(e.detail.message, e.detail.type, e.detail.nodeId));

        echo.addMessage('ok', 'info', 'n1');

        expect(heard).toHaveBeenCalledWith('ok', 'info', 'n1');
    });

    it('clears the pane from the Clear button', () => {
        echo.addMessage('one');
        document.getElementById('clear-echo')?.click();

        expect(output.children).toHaveLength(0);
    });
});

describe('EchoManager scrolling', () => {
    it('follows new messages while the user is at the bottom', () => {
        stubGeometry(1000);
        userScrollsTo(900);

        echo.addMessage('new');

        expect(output.scrollTop).toBe(1000);
    });

    it('leaves the scroll position alone while the user reads older output', () => {
        stubGeometry(1000);
        userScrollsTo(0);

        echo.addMessage('new');
        expect(output.scrollTop).toBe(0);

        // Scrolling back down resumes following.
        userScrollsTo(880);
        echo.addMessage('newer');
        expect(output.scrollTop).toBe(1000);
    });

    it('shows the newest message when the pane is revealed after being hidden', () => {
        stubGeometry(1000);
        userScrollsTo(900);
        output.style.display = 'none';
        // A hidden element reports no scrollable height.
        stubGeometry(0);
        echo.addMessage('arrived while hidden');

        output.style.display = '';
        stubGeometry(1200);
        echo.onShown();

        expect(output.scrollTop).toBe(1200);
    });

    it('does not jump on reveal when the user had scrolled up before the pane was hidden', () => {
        stubGeometry(1000);
        userScrollsTo(0);
        // No message arrives between scrolling up and switching tabs.
        output.style.display = 'none';
        echo.addMessage('arrived while hidden');

        output.style.display = '';
        echo.onShown();

        expect(output.scrollTop).toBe(0);
    });
});
