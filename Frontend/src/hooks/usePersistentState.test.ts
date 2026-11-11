import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';

import { usePersistentState } from './usePersistentState';

type Step = 'QR_SCAN' | 'AMOUNT' | 'PRINTING' | 'RESULT';

/**
 * The sanitizer the wall kiosk's `useTabletCore` used, kept as the example of a
 * restore filter after that page was retired («СК-9b», 11.11.2026).
 */
const dropInFlight = (saved: Step): Step =>
    saved === 'PRINTING' || saved === 'RESULT' ? 'QR_SCAN' : saved;

beforeEach(() => {
    window.localStorage.clear();
});

describe('usePersistentState', () => {
    it('falls back to the default when nothing is stored', () => {
        const { result } = renderHook(() => usePersistentState('k', 'default'));
        expect(result.current[0]).toBe('default');
    });

    it('reads back what it stored', () => {
        window.localStorage.setItem('k', JSON.stringify({ a: 1 }));
        const { result } = renderHook(() => usePersistentState('k', { a: 0 }));
        expect(result.current[0]).toEqual({ a: 1 });
    });

    it('accepts a legacy raw string that is not valid JSON', () => {
        // Older builds wrote bare strings. Those entries are still sitting in
        // browsers on the shop floor, and throwing them away would silently log
        // people out of screens they had already reached.
        window.localStorage.setItem('k', 'plain-value');
        const { result } = renderHook(() => usePersistentState('k', 'default'));
        expect(result.current[0]).toBe('plain-value');
    });

    it('persists updates', () => {
        const { result } = renderHook(() => usePersistentState('k', 1));
        act(() => result.current[1](2));
        expect(window.localStorage.getItem('k')).toBe('2');
    });
});

describe('sanitize', () => {
    it('drops a print step that no longer has a job behind it', () => {
        // The wall tablet reloading mid-print used to come back on the PRINTING
        // screen forever: the job died with the page, nothing would ever advance
        // it, and the only fix on the floor was rebooting the tablet.
        window.localStorage.setItem('tablet_currentStep', JSON.stringify('PRINTING'));

        const { result } = renderHook(() =>
            usePersistentState<Step>('tablet_currentStep', 'QR_SCAN', dropInFlight),
        );

        expect(result.current[0]).toBe('QR_SCAN');
    });

    it('leaves a step that is safe to resume', () => {
        window.localStorage.setItem('tablet_currentStep', JSON.stringify('AMOUNT'));

        const { result } = renderHook(() =>
            usePersistentState<Step>('tablet_currentStep', 'QR_SCAN', dropInFlight),
        );

        expect(result.current[0]).toBe('AMOUNT');
    });

    it('applies before the first render, not after it', () => {
        // This is why it lives in the initializer rather than a mount effect:
        // an effect renders the bad value once first. On the kiosk that was a
        // visible flash of a dead progress screen.
        window.localStorage.setItem('tablet_currentStep', JSON.stringify('RESULT'));

        const seen: Step[] = [];
        renderHook(() => {
            const [step] = usePersistentState<Step>('tablet_currentStep', 'QR_SCAN', dropInFlight);
            seen.push(step);
            return step;
        });

        expect(seen).not.toContain('RESULT');
    });

    it('replaces the empty string an older build wrote', () => {
        // The battery month/year fields shipped as '' and were filled in by a
        // mount effect. Anyone who used the tablet before that effect existed
        // still has '' in localStorage.
        window.localStorage.setItem('tablet_selectedMonth', JSON.stringify(''));

        const { result } = renderHook(() =>
            usePersistentState('tablet_selectedMonth', '08', (saved) => saved || '08'),
        );

        expect(result.current[0]).toBe('08');
    });
});
