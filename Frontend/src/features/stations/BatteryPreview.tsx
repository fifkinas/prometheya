import { lazy, Suspense } from 'react';

import { catalogMediaUrl } from '@/api/catalog.api';
import type { BatteryCard, StationKind } from '@/api/production.api';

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
     * tile beside it decides the height, never the model.
     */
    fill?: boolean;
    /**
     * The table's stage («Р-25g-c»): the model opens in that stage's view.
     * Every station caller passes it; the panel, which has no stage, does not.
     */
    stage?: StationKind | null;
}

const WIDE_HEIGHT = 'h-[clamp(224px,45vh,420px)]';

/**
 * The article as the bench sees it («У-4»): the model turning, else the
 * photograph, else a sentence.
 *
 * The model turns for its first seconds and then holds still (`autoRotate`,
 * `useModelScene`): a tablet that spun a model all shift would warm its GPU
 * for a picture nobody is looking at after the first glance.
 */
export default function BatteryPreview({
    batteryId,
    name,
    media,
    sayWhenNone = false,
    wide = false,
    fill = false,
    stage = null,
}: BatteryPreviewProps) {
    const height = fill ? 'h-full' : wide ? WIDE_HEIGHT : 'h-56';
    const model = catalogMediaUrl('battery', batteryId, 'model3d', media?.model3d);
    if (model) {
        return (
            <Suspense
                fallback={
                    <div
                        className={`flex ${fill || wide ? `${height} w-full` : 'h-56'} items-center justify-center rounded-lg border border-line bg-surface text-base text-ink-muted`}
                    >
                        Модель відкривається
                    </div>
                }
            >
                <ModelViewer
                    key={model}
                    url={model}
                    autoRotate
                    compact
                    heightClass={wide ? WIDE_HEIGHT : undefined}
                    fill={fill}
                    stage={stage}
                />
            </Suspense>
        );
    }
    const photo = catalogMediaUrl('battery', batteryId, 'photo', media?.photo);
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
