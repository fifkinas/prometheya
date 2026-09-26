import { useEffect, useEffectEvent, useState, useRef } from 'react';

import { Button } from '@/components/ui';

import { AIM_HINT, CAMERA_DENIED, CAMERA_UNAVAILABLE, cameraFailed } from './cameraCopy';
import { makeDecoder } from './qrDecode';

/** Between two reads of the frame: fast enough to feel instant, slow enough for an old phone. */
const FRAME_MS = 120;

interface QrScannerProps {
    /** The QR's text, once. The camera is already off when this is called. */
    onText: (text: string) => void;
    onClose: () => void;
}

/** The torch is a capability of some back cameras only, and not in the DOM typings yet. */
interface TorchCapable {
    torch?: boolean;
}

function problemOf(error: unknown): string {
    // By the `name` field and not `instanceof Error`: `getUserMedia` rejects
    // with a DOMException, which not every engine builds on Error.
    const name =
        typeof error === 'object' &&
        error !== null &&
        'name' in error &&
        typeof error.name === 'string'
            ? error.name
            : String(error);
    return name === 'NotAllowedError' || name === 'SecurityError'
        ? CAMERA_DENIED
        : cameraFailed(name);
}

/**
 * The camera inside the signed-in page («П-10», 26.09.2026).
 *
 * The repair of the 19.09 failure: the phone's camera app handed a sticker's
 * link to a second browser that had no cookie, and the owner was asked to sign
 * in again. Read here, the code never leaves the page the person is already
 * signed into. Opened only by a tap — a camera that lights up when a tab opens
 * is a permission prompt nobody asked for — and switched off the moment a code
 * is read, the tab changes or the screen goes, because a live camera in a
 * pocket is a battery drained and a light nobody explains.
 *
 * Its only output is text. What the text means is `readTableCode`'s to say.
 */
export default function QrScanner({ onText, onClose }: QrScannerProps) {
    const videoRef = useRef<HTMLVideoElement>(null);
    // The latest `onText` without restarting the camera when the parent re-renders.
    const deliver = useEffectEvent((text: string) => onText(text));
    const [problem, setProblem] = useState<string | null>(null);
    const [torch, setTorch] = useState<MediaStreamTrack | null>(null);
    const [torchOn, setTorchOn] = useState(false);

    useEffect(() => {
        let stopped = false;
        let stream: MediaStream | null = null;
        let timer: ReturnType<typeof setTimeout> | undefined;
        const video = videoRef.current;

        const stop = () => {
            stopped = true;
            clearTimeout(timer);
            stream?.getTracks().forEach((track) => track.stop());
            if (video) video.srcObject = null;
        };

        const start = async () => {
            if (!navigator.mediaDevices?.getUserMedia) {
                setProblem(CAMERA_UNAVAILABLE);
                return;
            }
            try {
                stream = await navigator.mediaDevices.getUserMedia({
                    video: { facingMode: 'environment' },
                    audio: false,
                });
            } catch (error) {
                if (!stopped) setProblem(problemOf(error));
                return;
            }
            if (stopped) {
                stream.getTracks().forEach((track) => track.stop());
                return;
            }
            const track = stream.getVideoTracks()[0];
            const capabilities = track?.getCapabilities?.() as TorchCapable | undefined;
            setTorch(track && capabilities?.torch ? track : null);
            if (video) {
                video.srcObject = stream;
                // Autoplay of a muted inline video is allowed; a refusal here
                // still leaves frames to read once the person taps the page.
                await video.play().catch(() => undefined);
            }
            const decode = await makeDecoder();
            const tick = async () => {
                if (stopped || !video) return;
                const text = await decode(video).catch(() => null);
                if (stopped) return;
                if (text) {
                    stop();
                    deliver(text);
                    return;
                }
                timer = setTimeout(() => void tick(), FRAME_MS);
            };
            void tick();
        };

        void start();
        return stop;
    }, []);

    const switchTorch = async () => {
        if (!torch) return;
        const next = !torchOn;
        try {
            await torch.applyConstraints({
                advanced: [{ torch: next } as MediaTrackConstraintSet],
            });
            setTorchOn(next);
        } catch {
            // The capability said yes and the camera said no: the button goes.
            setTorch(null);
        }
    };

    if (problem) {
        return (
            <div className="flex flex-col gap-3">
                <p
                    role="alert"
                    className="rounded-lg border border-line bg-surface-raised px-4 py-3 text-base text-ink"
                >
                    {problem}
                </p>
                <Button variant="secondary" size="lg" onClick={onClose}>
                    Закрити
                </Button>
            </div>
        );
    }

    return (
        <div className="flex flex-col gap-3">
            <div className="relative aspect-square w-full overflow-hidden rounded-lg bg-surface-hover">
                <video
                    ref={videoRef}
                    playsInline
                    muted
                    aria-label="Камера"
                    className="h-full w-full object-cover"
                />
            </div>
            <p className="text-sm text-ink-muted">{AIM_HINT}</p>
            <div className="flex flex-wrap gap-3">
                {torch && (
                    <Button variant="secondary" size="lg" onClick={() => void switchTorch()}>
                        {torchOn ? 'Вимкнути ліхтарик' : 'Увімкнути ліхтарик'}
                    </Button>
                )}
                <Button variant="secondary" size="lg" onClick={onClose}>
                    Закрити камеру
                </Button>
            </div>
        </div>
    );
}
