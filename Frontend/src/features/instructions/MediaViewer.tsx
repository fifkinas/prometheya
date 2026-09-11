import { lazy, Suspense, useState, type ComponentType } from 'react';
import { Box } from 'lucide-react';

import {
    formatMediaSize,
    instructionMediaUrl,
    instructionThumbUrl,
    type InstructionMedia,
} from '@/api/instructions.api';
import { Button, Modal } from '@/components/ui';
import { CatalogThumb } from '@/components/ui/CatalogThumb';
import type { ModelViewerProps } from '@/features/catalog-media/ModelViewer';

import { ChunkUnavailable } from './ChunkUnavailable';
import { MEDIA_KIND_LABELS } from './instructionLabels';

/**
 * The catalogue's own 3D viewer, not a second one: the switches per layer are
 * the same switches, and they work off the layer codes the server writes into
 * every model it accepts, an instruction's included.
 *
 * Its chunk (three.js) is left out of the precache, so the import can fail on a
 * station whose server has gone away; the fallback says so, with the reload
 * that is the only real retry (see `ChunkUnavailable`), instead of throwing the
 * failure up to the root and blanking the station.
 */
const ModelViewer = lazy<ComponentType<ModelViewerProps>>(() =>
    import('@/features/catalog-media/ModelViewer').catch(() => ({ default: ChunkUnavailable })),
);

function Caption({ media }: { media: InstructionMedia }) {
    return (
        <p className="text-xs text-ink-muted">
            <span className="font-semibold text-ink">{MEDIA_KIND_LABELS[media.kind]}</span>
            {' · '}
            <span className="break-all">{media.filename}</span>
            {' · '}
            <span className="tabular-nums">{formatMediaSize(media.bytes)}</span>
        </p>
    );
}

/** A photograph: its thumbnail on the page, the full picture in a modal. */
function PhotoItem({ media }: { media: InstructionMedia }) {
    const [open, setOpen] = useState(false);
    return (
        <figure className="flex flex-col gap-2">
            <button
                type="button"
                onClick={() => setOpen(true)}
                aria-label={`Відкрити фото: ${media.filename}`}
                className="w-fit cursor-zoom-in rounded-md"
            >
                <CatalogThumb src={instructionThumbUrl(media)} label={media.filename} size="lg" />
            </button>
            <figcaption>
                <Caption media={media} />
            </figcaption>
            <Modal isOpen={open} onClose={() => setOpen(false)} title={media.filename} size="xl">
                <img
                    src={instructionMediaUrl(media)}
                    alt={media.filename}
                    className="mx-auto max-h-[75vh] w-auto max-w-full rounded-md object-contain"
                />
            </Modal>
        </figure>
    );
}

/**
 * A video, played where it stands.
 *
 * `preload="metadata"`: a list of six videos must not start six downloads of
 * up to 50 MB each over factory Wi-Fi. `playsInline`: iOS would otherwise take
 * the phone fullscreen on the first tap. The route answers byte ranges of at
 * most 4 MiB and the player asks for the next one by itself. The poster is the
 * frame the server cut when the file was uploaded.
 */
function VideoItem({ media }: { media: InstructionMedia }) {
    return (
        <figure className="flex flex-col gap-2">
            {/* The plant films these on a phone at the bench and uploads
                them as they are: there is no caption track to point at, and
                the instruction's own text above is the words. An empty
                <track> to satisfy the rule would claim captions that do not
                exist. */}
            {/* eslint-disable-next-line jsx-a11y/media-has-caption */}
            <video
                controls
                preload="metadata"
                playsInline
                src={instructionMediaUrl(media)}
                poster={instructionThumbUrl(media)}
                className="aspect-video w-full max-w-full rounded-lg border border-line bg-surface"
            />
            <figcaption>
                <Caption media={media} />
            </figcaption>
        </figure>
    );
}

/** A model, opened on demand: three.js is downloaded only by somebody who asks to look. */
function ModelItem({ media }: { media: InstructionMedia }) {
    const [viewing, setViewing] = useState(false);
    return (
        <div className="flex flex-col gap-2">
            <div className="flex flex-wrap items-center gap-3">
                <CatalogThumb label={media.filename} size="md" />
                <Button variant="secondary" size="sm" onClick={() => setViewing((open) => !open)}>
                    <Box size={16} aria-hidden="true" />
                    {viewing ? 'Згорнути перегляд' : 'Переглянути в 3D'}
                </Button>
            </div>
            <Caption media={media} />
            {viewing && (
                // Fixed height, as in the catalogue's panel: the viewer lands
                // in a box that already exists.
                <Suspense
                    fallback={
                        <div className="h-72 w-full animate-pulse rounded-lg bg-surface-hover" />
                    }
                >
                    <ModelViewer url={instructionMediaUrl(media)} />
                </Suspense>
            )}
        </div>
    );
}

/**
 * One file hung on an instruction, shown the way its kind is best read.
 *
 * Every URL is relative (`instructionMediaUrl`), so the signed-in cookie — or a
 * station's kiosk cookie — goes with it and the CSP's `'self'` allows it.
 */
export function MediaViewer({ media }: { media: InstructionMedia }) {
    switch (media.kind) {
        case 'photo':
            return <PhotoItem media={media} />;
        case 'video':
            return <VideoItem media={media} />;
        case 'model3d':
            return <ModelItem media={media} />;
    }
}
