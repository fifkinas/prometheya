/**
 * The camera inside the cabinet («П-10»): the three ways it cannot open are
 * three sentences, and a code read switches it off before anything else.
 */

import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { CAMERA_DENIED, CAMERA_UNAVAILABLE, cameraFailed } from './cameraCopy';
import QrScanner from './QrScanner';

const originalMedia = Object.getOwnPropertyDescriptor(navigator, 'mediaDevices');

function setMedia(value: unknown) {
    Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value });
}

function fakeStream() {
    const track = { stop: vi.fn(), getCapabilities: () => ({}) };
    return {
        track,
        stream: { getTracks: () => [track], getVideoTracks: () => [track] },
    };
}

beforeEach(() => {
    // jsdom has no media element playback.
    vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
});

afterEach(() => {
    vi.restoreAllMocks();
    Reflect.deleteProperty(globalThis, 'BarcodeDetector');
    if (originalMedia) Object.defineProperty(navigator, 'mediaDevices', originalMedia);
    else Reflect.deleteProperty(navigator, 'mediaDevices');
});

describe('QrScanner', () => {
    it('says the camera is not available here when the page has none', async () => {
        Reflect.deleteProperty(navigator, 'mediaDevices');
        render(<QrScanner onText={vi.fn()} onClose={vi.fn()} />);

        expect(await screen.findByRole('alert')).toHaveTextContent(CAMERA_UNAVAILABLE);
    });

    it('says the camera was refused, and how to allow it', async () => {
        setMedia({
            getUserMedia: vi.fn().mockRejectedValue(new DOMException('no', 'NotAllowedError')),
        });
        render(<QrScanner onText={vi.fn()} onClose={vi.fn()} />);

        expect(await screen.findByRole('alert')).toHaveTextContent(CAMERA_DENIED);
    });

    it('names any other failure by the browser’s own error', async () => {
        setMedia({
            getUserMedia: vi.fn().mockRejectedValue(new DOMException('busy', 'NotReadableError')),
        });
        render(<QrScanner onText={vi.fn()} onClose={vi.fn()} />);

        expect(await screen.findByRole('alert')).toHaveTextContent(
            cameraFailed('NotReadableError'),
        );
    });

    it('reads a code through the browser’s detector and switches the camera off first', async () => {
        const { stream, track } = fakeStream();
        const getUserMedia = vi.fn().mockResolvedValue(stream);
        setMedia({ getUserMedia });
        const detect = vi.fn().mockResolvedValue([{ rawValue: 'https://svarog.net.ua/w/s4_8' }]);
        Object.defineProperty(globalThis, 'BarcodeDetector', {
            configurable: true,
            value: class {
                static getSupportedFormats = () => Promise.resolve(['qr_code']);
                detect = detect;
            },
        });
        const onText = vi.fn(() => {
            // Off before the caller hears the text.
            expect(track.stop).toHaveBeenCalled();
        });

        render(<QrScanner onText={onText} onClose={vi.fn()} />);

        await waitFor(() => expect(onText).toHaveBeenCalledWith('https://svarog.net.ua/w/s4_8'));
        expect(onText).toHaveBeenCalledTimes(1);
        expect(getUserMedia).toHaveBeenCalledWith({
            video: { facingMode: 'environment' },
            audio: false,
        });
    });

    it('switches the camera off when the screen goes', async () => {
        const { stream, track } = fakeStream();
        const getUserMedia = vi.fn().mockResolvedValue(stream);
        setMedia({ getUserMedia });
        Object.defineProperty(globalThis, 'BarcodeDetector', {
            configurable: true,
            value: class {
                static getSupportedFormats = () => Promise.resolve(['qr_code']);
                detect = vi.fn().mockResolvedValue([]);
            },
        });

        const { unmount } = render(<QrScanner onText={vi.fn()} onClose={vi.fn()} />);
        await screen.findByRole('button', { name: 'Закрити камеру' });
        await waitFor(() => expect(getUserMedia).toHaveBeenCalled());
        unmount();

        await waitFor(() => expect(track.stop).toHaveBeenCalled());
    });
});
