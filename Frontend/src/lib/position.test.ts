import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
    POSITION_WAIT_MS,
    forgetPositions,
    positionBody,
    positionFor,
    positionHeader,
    readPosition,
} from './position';

type Success = (p: { coords: { latitude: number; longitude: number; accuracy: number } }) => void;
type Failure = (e: { code: number }) => void;

function stubGeolocation(impl: (ok: Success, fail: Failure) => void) {
    const getCurrentPosition = vi.fn(impl);
    vi.stubGlobal('navigator', { geolocation: { getCurrentPosition } });
    return getCurrentPosition;
}

beforeEach(() => {
    forgetPositions();
});

afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
});

describe('readPosition («СК-25»)', () => {
    it('reads the coordinates with a rounded accuracy', async () => {
        stubGeolocation((ok) =>
            ok({ coords: { latitude: 48.4647, longitude: 35.0462, accuracy: 23.6 } }),
        );
        await expect(readPosition()).resolves.toEqual({
            lat: 48.4647,
            lon: 35.0462,
            accuracy_m: 24,
        });
    });

    it('turns a refused permission into a state, never a throw', async () => {
        stubGeolocation((_ok, fail) => fail({ code: 1 }));
        await expect(readPosition()).resolves.toEqual({ state: 'denied' });
    });

    it('says unavailable for a browser with no geolocation at all', async () => {
        vi.stubGlobal('navigator', {});
        await expect(readPosition()).resolves.toEqual({ state: 'unavailable' });
    });

    it('stops waiting after five seconds when the prompt is left unanswered', async () => {
        vi.useFakeTimers();
        stubGeolocation(() => undefined);
        const reading = readPosition();
        await vi.advanceTimersByTimeAsync(POSITION_WAIT_MS);
        await expect(reading).resolves.toEqual({ state: 'timeout' });
    });

    it('asks the browser once per scanned code', async () => {
        const ask = stubGeolocation((_ok, fail) => fail({ code: 2 }));
        await positionFor('code-1');
        await positionFor('code-1');
        expect(ask).toHaveBeenCalledTimes(1);
        await positionFor('code-2');
        expect(ask).toHaveBeenCalledTimes(2);
    });
});

describe('where the position rides', () => {
    it('writes the check header with six decimals and the accuracy', () => {
        expect(positionHeader({ lat: 48.46471234, lon: 35.0462, accuracy_m: 24 })).toEqual({
            'X-Geo': '48.464712,35.046200,24,ok',
        });
    });

    it('leaves an unknown accuracy and a missing point empty in the header', () => {
        expect(positionHeader({ lat: 48.5, lon: 35, accuracy_m: null })).toEqual({
            'X-Geo': '48.500000,35.000000,,ok',
        });
        expect(positionHeader({ state: 'denied' })).toEqual({ 'X-Geo': ',,,denied' });
    });

    it('writes the body field, leaving out an unknown accuracy', () => {
        expect(positionBody({ lat: 48.5, lon: 35, accuracy_m: null })).toEqual({
            geo: { lat: 48.5, lon: 35 },
        });
        expect(positionBody({ state: 'timeout' })).toEqual({ geo: { state: 'timeout' } });
    });
});
