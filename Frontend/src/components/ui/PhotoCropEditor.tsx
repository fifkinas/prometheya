import React, { useCallback, useEffect, useRef, useState } from 'react';

import { Button } from './Button';
import { Modal } from './Modal';

/**
 * A square window into a picture, in that picture's own pixel coordinates.
 *
 * The server's coordinates, not the screen's. The editor draws the frame at
 * whatever width fits — 320px on a phone, 480 on a desktop — and sending
 * screen pixels would cut a different square on each.
 */
export interface Crop {
    x: number;
    y: number;
    size: number;
}

/**
 * How small the window may get, as a fraction of the picture's shorter side.
 * Below this the crop is a few dozen source pixels blown up to a 480px
 * portrait, which is a photograph of grain.
 */
const MIN_CROP_FRACTION = 0.15;

/** The slider's own units. Nothing else reads them. */
const ZOOM_STEPS = 100;

const clamp = (value: number, low: number, high: number) => Math.max(low, Math.min(value, high));

/** The nearest window of that size lying wholly inside the picture. */
function fit(crop: Crop, width: number, height: number): Crop {
    const size = clamp(Math.round(crop.size), 1, Math.min(width, height));
    return {
        size,
        x: clamp(Math.round(crop.x), 0, width - size),
        y: clamp(Math.round(crop.y), 0, height - size),
    };
}

export interface PhotoCropEditorProps {
    isOpen: boolean;
    onClose: () => void;
    /** The uncropped frame. `workerPhotoSourceUrl` builds it. */
    sourceUrl: string;
    /** Where to open. Undefined starts from the middle of the picture. */
    initialCrop?: Crop | undefined;
    /** Whose face — shown in the title so a bulk session cannot lose track. */
    name: string;
    /**
     * Resolves once the server took the crop, and the editor closes; rejects
     * with the refusal, which the editor prints and stays open (invariant 29).
     */
    onSave: (crop: Crop) => Promise<unknown>;
}

/**
 * Drag a square around a face, then save it.
 *
 * The viewport is the crop: the picture moves behind a fixed square hole
 * rather than a resizable rectangle moving over a fixed picture. It is the
 * same gesture as every phone's own avatar cropper, and it makes the result
 * impossible to misread — what is inside the square is what will be stored.
 *
 * Pointer events rather than mouse and touch handlers, and
 * `setPointerCapture`, so a finger that leaves the square mid-drag keeps
 * dragging instead of stopping dead. `touch-none` is what stops the tablet
 * from scrolling the page underneath the same gesture.
 *
 * No cropping library. The arithmetic is one scale factor and two offsets, and
 * every one of the ready-made ones brings its own drag handling, its own
 * styling to override, and a second opinion about how a square is expressed.
 */
export const PhotoCropEditor: React.FC<PhotoCropEditorProps> = ({
    isOpen,
    onClose,
    sourceUrl,
    initialCrop,
    name,
    onSave,
}) => {
    // The picture's true dimensions, learned from the image once it loads.
    // Null until then — every calculation here divides by them, so the
    // viewport stays empty rather than dividing by a guess.
    const [natural, setNatural] = useState<{ w: number; h: number } | null>(null);
    const [crop, setCrop] = useState<Crop | null>(null);
    const [failed, setFailed] = useState(false);
    const [isSaving, setIsSaving] = useState(false);
    const [refusal, setRefusal] = useState<string | null>(null);

    const viewportRef = useRef<HTMLDivElement>(null);
    // The square's side on screen. Measured rather than assumed, and kept in
    // state rather than read off the ref during render: the modal is `w-full`
    // down to a phone, so this number is different on every device and changes
    // when one is turned sideways — read from a ref it would stay at whatever
    // it was when the crop last moved.
    const [viewportPx, setViewportPx] = useState(0);
    // The last pointer position, in screen pixels. A ref and not state: it
    // changes on every pointermove and nothing renders from it.
    const dragFrom = useRef<{ x: number; y: number } | null>(null);

    useEffect(() => {
        const element = viewportRef.current;
        if (!element) return;
        setViewportPx(element.clientWidth);
        // Guarded: jsdom has no ResizeObserver, and neither does a browser old
        // enough that the editor should still open — at a fixed size — rather
        // than throw on the way up.
        if (typeof ResizeObserver === 'undefined') return;
        const observer = new ResizeObserver(([entry]) => {
            if (entry) setViewportPx(entry.contentRect.width);
        });
        observer.observe(element);
        return () => observer.disconnect();
    }, [isOpen, failed]);

    // A fresh picture means the old window's coordinates belong to a different
    // image. Forgetting them is what stops the editor opening on the previous
    // person's crop after HR replaces a photograph.
    //
    // Adjusted during the render that brings the new url in, rather than in an
    // effect afterwards: an effect would let one frame paint with the new
    // picture behind the old picture's window, and React's own guidance calls
    // that the cascading render to avoid. `lastSource` is the previous value,
    // which is the whole state this needs.
    const [lastSource, setLastSource] = useState(sourceUrl);
    if (lastSource !== sourceUrl) {
        setLastSource(sourceUrl);
        setNatural(null);
        setCrop(null);
        setFailed(false);
        setRefusal(null);
    }

    const close = () => {
        setRefusal(null);
        onClose();
    };

    const save = async (window: Crop) => {
        setRefusal(null);
        setIsSaving(true);
        try {
            await onSave(window);
            close();
        } catch (error) {
            setRefusal(
                error instanceof Error && error.message
                    ? error.message
                    : "Помилка з'єднання з сервером",
            );
        } finally {
            setIsSaving(false);
        }
    };

    const onImageLoad = useCallback(
        (event: React.SyntheticEvent<HTMLImageElement>) => {
            const { naturalWidth: w, naturalHeight: h } = event.currentTarget;
            setNatural({ w, h });
            const start = initialCrop ?? {
                size: Math.min(w, h),
                x: Math.round((w - Math.min(w, h)) / 2),
                y: Math.round((h - Math.min(w, h)) / 2),
            };
            setCrop(fit(start, w, h));
        },
        [initialCrop],
    );

    const move = (dxScreen: number, dyScreen: number) => {
        if (!natural || !crop || viewportPx <= 0) return;
        // Screen pixels to source pixels. The viewport is a square of side
        // `viewportPx` showing `crop.size` source pixels across.
        const perScreenPixel = crop.size / viewportPx;
        setCrop(
            fit(
                {
                    ...crop,
                    x: crop.x - dxScreen * perScreenPixel,
                    y: crop.y - dyScreen * perScreenPixel,
                },
                natural.w,
                natural.h,
            ),
        );
    };

    const zoomTo = (step: number) => {
        if (!natural || !crop) return;
        const shorter = Math.min(natural.w, natural.h);
        const smallest = Math.max(16, Math.round(shorter * MIN_CROP_FRACTION));
        // The slider runs the intuitive way round: right is closer in, which
        // is a SMALLER window. Inverting it here rather than in the markup
        // keeps the control reading left-to-right like every other zoom.
        const size = Math.round(shorter - ((shorter - smallest) * step) / ZOOM_STEPS);
        // Zoom about the middle of what is on screen, not about the corner:
        // anchoring at the origin would slide the face out of the square every
        // time somebody adjusted the size.
        const cx = crop.x + crop.size / 2;
        const cy = crop.y + crop.size / 2;
        setCrop(fit({ size, x: cx - size / 2, y: cy - size / 2 }, natural.w, natural.h));
    };

    const zoomStep = (() => {
        if (!natural || !crop) return 0;
        const shorter = Math.min(natural.w, natural.h);
        const smallest = Math.max(16, Math.round(shorter * MIN_CROP_FRACTION));
        if (shorter <= smallest) return 0;
        return Math.round(((shorter - crop.size) / (shorter - smallest)) * ZOOM_STEPS);
    })();

    // Screen pixels per source pixel, for placing the image behind the hole.
    const scale = crop && viewportPx > 0 ? viewportPx / crop.size : 1;

    return (
        <Modal
            isOpen={isOpen}
            // Not while the server decides: its refusal is printed here alone.
            onClose={isSaving ? () => undefined : close}
            title="Кадрування фото"
            description={name}
            size="md"
            footer={
                <div className="flex justify-end gap-2">
                    <Button variant="ghost" onClick={close} disabled={isSaving}>
                        Скасувати
                    </Button>
                    <Button
                        onClick={() =>
                            crop && void save(fit(crop, natural?.w ?? 1, natural?.h ?? 1))
                        }
                        isLoading={isSaving}
                        disabled={!crop || failed}
                    >
                        Зберегти кадр
                    </Button>
                </div>
            }
        >
            {failed ? (
                <p className="m-0 text-sm text-danger">
                    Не вдалося завантажити вихідне фото. Спробуйте завантажити фото ще раз.
                </p>
            ) : (
                <div className="flex flex-col gap-4">
                    <div
                        ref={viewportRef}
                        // `touch-none` and not `overscroll-none`: on the tablet
                        // the drag and the page scroll are the same gesture, and
                        // only this stops the browser claiming it first.
                        className="relative mx-auto aspect-square w-full max-w-[380px] touch-none overflow-hidden rounded-lg bg-surface-raised select-none"
                        onPointerDown={(e) => {
                            e.currentTarget.setPointerCapture(e.pointerId);
                            dragFrom.current = { x: e.clientX, y: e.clientY };
                        }}
                        onPointerMove={(e) => {
                            const from = dragFrom.current;
                            if (!from) return;
                            move(e.clientX - from.x, e.clientY - from.y);
                            dragFrom.current = { x: e.clientX, y: e.clientY };
                        }}
                        onPointerUp={() => {
                            dragFrom.current = null;
                        }}
                        onPointerCancel={() => {
                            dragFrom.current = null;
                        }}
                    >
                        <img
                            src={sourceUrl}
                            alt=""
                            aria-hidden="true"
                            draggable={false}
                            onLoad={onImageLoad}
                            onError={() => setFailed(true)}
                            className="absolute max-w-none origin-top-left"
                            style={
                                crop && natural
                                    ? {
                                          width: natural.w * scale,
                                          height: natural.h * scale,
                                          left: -crop.x * scale,
                                          top: -crop.y * scale,
                                      }
                                    : { visibility: 'hidden' }
                            }
                        />
                        {/* A circle over the square, because every place this
                            picture is drawn is a round avatar. Showing the crop
                            as a square would promise corners that no screen in
                            the plant ever displays. */}
                        <div
                            aria-hidden="true"
                            className="pointer-events-none absolute inset-0 rounded-full ring-[9999px] ring-surface/70"
                        />
                    </div>

                    <label className="flex items-center gap-3 text-sm text-ink-subtle">
                        Масштаб
                        <input
                            type="range"
                            min={0}
                            max={ZOOM_STEPS}
                            value={zoomStep}
                            aria-label="Масштаб кадру"
                            disabled={!crop}
                            className="w-full accent-accent"
                            onChange={(e) => zoomTo(Number(e.target.value))}
                        />
                    </label>

                    <p className="m-0 text-xs text-ink-subtle">
                        Перетягніть фото, щоб обличчя опинилося в колі.
                    </p>

                    {refusal && (
                        <p role="alert" className="m-0 text-sm text-danger">
                            {refusal}
                        </p>
                    )}
                </div>
            )}
        </Modal>
    );
};
