import {
    lazy,
    Suspense,
    useCallback,
    useLayoutEffect,
    useRef,
    useState,
    type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import { Maximize2 } from 'lucide-react';

import { catalogMediaUrl } from '@/api/catalog.api';
import type { BatteryCard, StationKind } from '@/api/production.api';
import { Modal } from '@/components/ui';
import type { ModelTurn } from '@/features/catalog-media/ModelViewer';
import { CardBoundary } from '@/TabletApp/components/CardBoundary';

import { StationButton } from './StationButton';
import { useDragToTurn, useOneLiveModel } from './turnInPlace';

// The panel's own viewer and the same lazy chunk: three.js reaches a station
// only when an article with a model is on screen.
const ModelViewer = lazy(() => import('@/features/catalog-media/ModelViewer'));

interface BatteryPreviewProps {
    batteryId: number;
    name: string;
    media: BatteryCard['media'] | null;
    /**
     * Say so when there is neither a model nor a photo. The confirmation card
     * does — its look row is missing for that reason; the scan card does not,
     * because a sentence under every scan of such an article is noise.
     */
    sayWhenNone?: boolean;
    /**
     * The scan card's size («У-4c»): the full width of the card and a height
     * that follows the screen — 45vh, never under the old 224 px, never over
     * 420 px, so the serial and the phrase under it stay on screen.
     */
    wide?: boolean;
    /**
     * The scan view's size since «СК-17»: the height of the column it sits in
     * and nothing of its own, the picture contained in it — on one screen the
     * tile beside it decides the height, never the model. A press opens the
     * picture on the whole screen («Р-27x»).
     */
    fill?: boolean;
    /**
     * The table's stage («Р-25g-c»): the model opens in that stage's view.
     * Every station caller passes it; the panel, which has no stage, does not.
     */
    stage?: StationKind | null;
    /**
     * What the picture stands beside: a new value closes the whole-screen
     * picture, so the next scan's answer is never read behind it.
     */
    closeOn?: unknown;
}

const WIDE_HEIGHT = 'h-[clamp(224px,45vh,420px)]';

/**
 * The article as the bench sees it («У-4»): the model turning, else the
 * photograph, else a sentence.
 *
 * The model turns for its first seconds and then holds still (`autoRotate`,
 * `useModelScene`): a tablet that spun a model all shift would warm its GPU
 * for a picture nobody is looking at after the first glance.
 *
 * «Р-27x» (14.12.2026): beside a card the model is a picture and nothing else.
 * On the small tablet its legend and its button wrapped to five lines and left
 * the model a strip 20 px high; both are on the whole-screen picture now, one
 * press away.
 *
 * «Р-27z-3» (the owner, 19.12.2026: «пальцем покрутить нельзя»): beside the
 * card the model turns under a sideways drag too. The canvas still never gets
 * the finger; `turnInPlace.ts` decides what the press was.
 */
export default function BatteryPreview({
    batteryId,
    name,
    media,
    sayWhenNone = false,
    wide = false,
    fill = false,
    stage = null,
    closeOn,
}: BatteryPreviewProps) {
    const height = fill ? 'h-full' : wide ? WIDE_HEIGHT : 'h-56';
    const model = catalogMediaUrl('battery', batteryId, 'model3d', media?.model3d);
    const photo = catalogMediaUrl('battery', batteryId, 'photo', media?.photo);

    const picture = model ?? photo;
    // What stands in the model's box while there is no model in it.
    const still =
        catalogMediaUrl('battery', batteryId, 'model3d', media?.model3d_thumb, 'thumb') ?? photo;
    // A tablet that refuses one more WebGL context, or a chunk that did not
    // arrive, throws inside the viewer. The person at the table loses the
    // turning model and keeps the scan: never the whole screen for a picture.
    const instead = still ? <StillPicture src={still} /> : <NoModel />;
    if (fill && picture) {
        return (
            <PressToEnlarge
                key={picture}
                name={name}
                closeOn={closeOn}
                turnable={model !== undefined}
                still={still}
            >
                {(whole, takeTurn) =>
                    model ? (
                        <CardBoundary name="Модель виробу" fallback={instead}>
                            <Suspense
                                fallback={
                                    still ? (
                                        <StillPicture src={still} />
                                    ) : (
                                        <div className="flex h-full w-full items-center justify-center rounded-lg border border-line bg-surface p-2 text-center text-base text-ink-muted">
                                            Модель відкривається
                                        </div>
                                    )
                                }
                            >
                                <ModelViewer
                                    ref={takeTurn}
                                    url={model}
                                    still={still}
                                    autoRotate
                                    compact
                                    fill
                                    bare={!whole}
                                    stage={stage}
                                />
                            </Suspense>
                        </CardBoundary>
                    ) : (
                        <img
                            src={picture}
                            alt={`Фото: ${name}`}
                            className="h-full w-full rounded-lg border border-line bg-surface object-contain"
                        />
                    )
                }
            </PressToEnlarge>
        );
    }
    if (model) {
        return (
            <CardBoundary
                key={model}
                name="Модель виробу"
                fallback={<div className={`${height} w-full`}>{instead}</div>}
            >
                <Suspense
                    fallback={
                        <div
                            className={`flex ${wide ? `${height} w-full` : 'h-56'} items-center justify-center rounded-lg border border-line bg-surface text-base text-ink-muted`}
                        >
                            Модель відкривається
                        </div>
                    }
                >
                    <ModelViewer
                        url={model}
                        autoRotate
                        compact
                        heightClass={wide ? WIDE_HEIGHT : undefined}
                        stage={stage}
                    />
                </Suspense>
            </CardBoundary>
        );
    }
    if (photo) {
        return (
            <img
                src={photo}
                alt={`Фото: ${name}`}
                className={`${height} w-full rounded-lg border border-line bg-surface object-contain`}
            />
        );
    }
    return sayWhenNone ? (
        <p className="text-lg text-ink-muted">Моделі й фото цього виробу ще немає.</p>
    ) : null;
}

/** The model's own picture, in the model's box. */
function StillPicture({ src }: { src: string }) {
    return (
        <img
            src={src}
            alt=""
            className="h-full w-full rounded-lg border border-line bg-surface object-contain"
        />
    );
}

/** The box of a model that did not open and has no picture of its own. */
function NoModel() {
    return (
        <div className="flex h-full w-full items-center justify-center rounded-lg border border-line bg-surface p-2 text-center text-base text-ink-muted">
            Модель не відкрилася
        </div>
    );
}

interface PressToEnlargeProps {
    name: string;
    closeOn: unknown;
    /** The picture is a model: a sideways drag turns it where it stands. */
    turnable: boolean;
    /** The still picture that takes a model's place while another one is turned. */
    still: string | undefined;
    /**
     * The picture; `whole` is true while it has the whole screen, and a model
     * hands its turn to `takeTurn`.
     */
    children: (whole: boolean, takeTurn: (turn: ModelTurn | null) => void) => ReactNode;
}

/**
 * One picture in two places: its box beside the card, and the whole screen
 * after a press.
 *
 * The picture is drawn into an element of its own, and that element is moved
 * between the two. Drawn twice, the model would hold two WebGL contexts on a
 * tablet that has memory for one, and drawn afresh it would read and unpack
 * the file again on every press.
 */
function PressToEnlarge({ name, closeOn, turnable, still, children }: PressToEnlargeProps) {
    const [whole, setWhole] = useState(false);
    const [turn, setTurn] = useState<ModelTurn | null>(null);
    const { parked, claim } = useOneLiveModel(closeOn);
    const drag = useDragToTurn(turnable, turn, claim);
    const [picture] = useState(() => {
        const element = document.createElement('div');
        element.className = 'h-full w-full';
        return element;
    });
    const box = useRef<HTMLDivElement>(null);
    const wholeBox = useCallback(
        (element: HTMLDivElement | null) => {
            element?.appendChild(picture);
        },
        [picture],
    );
    useLayoutEffect(() => {
        if (!whole) box.current?.appendChild(picture);
    }, [whole, picture]);

    const [seen, setSeen] = useState(closeOn);
    if (seen !== closeOn) {
        setSeen(closeOn);
        setWhole(false);
    }

    const close = () => setWhole(false);
    return (
        <div className="relative h-full w-full">
            <div ref={box} className="h-full w-full" />
            <button
                type="button"
                aria-label={`Відкрити на весь екран: ${name}`}
                className="absolute inset-0 touch-pan-y rounded-lg select-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                {...drag.handlers}
                onClick={(event) => {
                    if (drag.endsDrag(event.detail)) return;
                    if (parked) claim();
                    setWhole(true);
                }}
            >
                <Maximize2
                    aria-hidden="true"
                    className="absolute right-1.5 bottom-1.5 size-8 rounded-md border border-line bg-surface p-1.5 text-ink"
                />
            </button>
            {createPortal(
                turnable && parked && still !== undefined ? (
                    <StillPicture src={still} />
                ) : (
                    children(whole, setTurn)
                ),
                picture,
            )}
            <Modal
                isOpen={whole}
                onClose={close}
                placement="fullscreen"
                chrome={false}
                ariaLabel={name}
            >
                <div className="flex h-dvh flex-col gap-[1.5vmin] bg-surface p-[2vmin]">
                    <div className="flex shrink-0 items-center justify-between gap-[2vmin]">
                        <h2 className="min-w-0 break-words text-st-title font-bold text-ink">
                            {name}
                        </h2>
                        <StationButton onClick={close}>Закрити</StationButton>
                    </div>
                    <div ref={wholeBox} className="min-h-0 flex-1" />
                </div>
            </Modal>
        </div>
    );
}
