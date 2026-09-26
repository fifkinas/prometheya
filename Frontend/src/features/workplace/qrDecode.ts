/**
 * Reading a QR code from the phone's camera («П-10», 26.09.2026).
 *
 * The browser's own `BarcodeDetector` where it has one — Chrome and Samsung
 * Internet on Android, the phones on the floor — and `jsqr` everywhere else
 * (Apache-2.0, pure JavaScript). The library runs on the main thread over one
 * frame shrunk to at most 480 px on its long side: no worker and no WASM, so
 * the production CSP (`worker-src 'self'`, no `wasm-unsafe-eval`) is not
 * touched, and it is imported only when the detector is missing, so the phones
 * that have one never download it.
 */

/** The long side of the frame the library reads: a sticker fills a good part of it. */
export const MAX_FRAME_SIDE = 480;

/** One frame in, the QR's text out — or null when there is none in this frame yet. */
export type QrDecoder = (video: HTMLVideoElement) => Promise<string | null>;

interface DetectedBarcode {
    rawValue: string;
}
interface BarcodeDetectorLike {
    detect(source: HTMLVideoElement): Promise<DetectedBarcode[]>;
}
interface BarcodeDetectorClass {
    new (options: { formats: string[] }): BarcodeDetectorLike;
    getSupportedFormats?: () => Promise<string[]>;
}

type JsQr = typeof import('jsqr').default;

/** The library's read of one RGBA frame. Its own function so a test can hand it pixels. */
export function decodeRgba(
    jsQR: JsQr,
    data: Uint8ClampedArray,
    width: number,
    height: number,
): string | null {
    // `attemptBoth`: a sticker printed on the dark ribbon of a Godex reads
    // inverted in a poor light, and a miss costs one more frame at most.
    return jsQR(data, width, height, { inversionAttempts: 'attemptBoth' })?.data ?? null;
}

async function nativeDecoder(): Promise<QrDecoder | null> {
    const Native = (globalThis as { BarcodeDetector?: BarcodeDetectorClass }).BarcodeDetector;
    if (!Native) return null;
    try {
        const formats = (await Native.getSupportedFormats?.()) ?? ['qr_code'];
        if (!formats.includes('qr_code')) return null;
        const detector = new Native({ formats: ['qr_code'] });
        return async (video) => (await detector.detect(video))[0]?.rawValue ?? null;
    } catch {
        // A detector that exists and cannot be built is a detector we do not have.
        return null;
    }
}

async function libraryDecoder(): Promise<QrDecoder> {
    const { default: jsQR } = await import('jsqr');
    const canvas = document.createElement('canvas');
    const context = canvas.getContext('2d', { willReadFrequently: true });
    return (video) => {
        if (!context || video.videoWidth === 0 || video.videoHeight === 0) {
            return Promise.resolve(null);
        }
        const scale = Math.min(1, MAX_FRAME_SIDE / Math.max(video.videoWidth, video.videoHeight));
        const width = Math.round(video.videoWidth * scale);
        const height = Math.round(video.videoHeight * scale);
        canvas.width = width;
        canvas.height = height;
        context.drawImage(video, 0, 0, width, height);
        const frame = context.getImageData(0, 0, width, height);
        return Promise.resolve(decodeRgba(jsQR, frame.data, width, height));
    };
}

export async function makeDecoder(): Promise<QrDecoder> {
    return (await nativeDecoder()) ?? (await libraryDecoder());
}
