/**
 * The pilot's touch count («Т-6a»): `pointerdown` on the document and nothing
 * else — never a hand resting on the glass, never a key, so never the wedge.
 */

import { fireEvent } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { startTouchCounter, takeTouches } from './touchCounter';

let stops: (() => void)[] = [];

function start(): () => void {
    const stop = startTouchCounter();
    stops.push(stop);
    return stop;
}

afterEach(() => {
    for (const stop of stops) stop();
    stops = [];
    takeTouches();
});

describe('touchCounter', () => {
    it('counts a touch or a click anywhere on the page, even one whose propagation is stopped', () => {
        start();
        const button = document.createElement('button');
        button.addEventListener('pointerdown', (event) => event.stopPropagation());
        document.body.appendChild(button);

        fireEvent.pointerDown(document.body);
        fireEvent.pointerDown(button);
        expect(takeTouches()).toBe(2);
        button.remove();
    });

    it('ignores pointermove and the keyboard, which is how the scanner types', () => {
        start();
        fireEvent.pointerMove(document.body);
        fireEvent.keyDown(document.body, { key: '0' });
        fireEvent.keyDown(document.body, { key: 'Enter' });
        expect(takeTouches()).toBe(0);
    });

    it('starts from zero after every take', () => {
        start();
        fireEvent.pointerDown(document.body);
        fireEvent.pointerDown(document.body);
        expect(takeTouches()).toBe(2);
        fireEvent.pointerDown(document.body);
        expect(takeTouches()).toBe(1);
        expect(takeTouches()).toBe(0);
    });

    it('stops listening and drops the count when the last beat stops', () => {
        const stop = start();
        fireEvent.pointerDown(document.body);
        stop();
        fireEvent.pointerDown(document.body);
        expect(takeTouches()).toBe(0);
    });

    it('keeps counting while another beat still runs', () => {
        const first = start();
        start();
        first();
        fireEvent.pointerDown(document.body);
        expect(takeTouches()).toBe(1);
    });
});
