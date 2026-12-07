import type { CSSProperties } from 'react';

import type { GuidePicture as Picture } from './guide';

/**
 * A card's picture (P-174 D8): a stand screenshot, a maker's photo, or a
 * drawn outline where no maker's photo is to be had (the table PC, the
 * scanner). The numbered marks are drawn here from the coordinates in
 * `guide.uk.json`, never painted into the file, so a mark moves with the
 * source and the photo stays the maker's own.
 *
 * Every file is imported through Vite, so it lands in `assets/` with a hash
 * and in the station's precache (`webp` is in the service worker's patterns);
 * the drawer opens its pictures with no server.
 */
const FILES = import.meta.glob<string>('./pictures/*.webp', {
    eager: true,
    query: '?url',
    import: 'default',
});

export const pictureUrl = (file: string): string | undefined => FILES[`./pictures/${file}`];

/** The outlines' own drawing box; their marks are in these units. */
const OUTLINE_W = 240;
const OUTLINE_H = 170;

const pct = (value: number, of: number) => `${((value / of) * 100).toFixed(2)}%`;

function Mark({ n, left, top, large }: { n: number; left: string; top: string; large: boolean }) {
    return (
        <span
            aria-hidden="true"
            style={{ left, top }}
            className={`absolute flex -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full border-2 border-surface bg-ink font-semibold text-surface tnum ${
                large ? 'size-9 text-lg' : 'size-7 text-sm'
            }`}
        >
            {n}
        </span>
    );
}

function Box({ style }: { style: CSSProperties }) {
    return (
        <span
            aria-hidden="true"
            style={style}
            className="absolute rounded-sm border-2 border-ink"
        />
    );
}

function PcOutline() {
    return (
        <svg viewBox={`0 0 ${OUTLINE_W} ${OUTLINE_H}`} className="size-full" aria-hidden="true">
            <rect
                x="70"
                y="14"
                width="100"
                height="140"
                rx="8"
                className="fill-surface stroke-ink"
                strokeWidth="2"
            />
            <circle cx="96" cy="36" r="8" className="fill-none stroke-ink" strokeWidth="2" />
            <line x1="96" y1="30" x2="96" y2="36" className="stroke-ink" strokeWidth="2" />
            <rect
                x="84"
                y="92"
                width="72"
                height="22"
                rx="2"
                className="fill-canvas stroke-ink"
                strokeWidth="1.5"
            />
            <line x1="120" y1="154" x2="120" y2="166" className="stroke-ink" strokeWidth="2" />
        </svg>
    );
}

function ScannerOutline() {
    return (
        <svg viewBox={`0 0 ${OUTLINE_W} ${OUTLINE_H}`} className="size-full" aria-hidden="true">
            <path
                d="M60 40 h70 l20 30 v14 h-36 l-10 50 h-26 l8-50 h-26 z"
                className="fill-surface stroke-ink"
                strokeWidth="2"
            />
            <path
                d="M82 134 C 90 160, 150 150, 190 120"
                className="fill-none stroke-ink"
                strokeWidth="2"
            />
            <rect
                x="186"
                y="104"
                width="34"
                height="24"
                rx="3"
                className="fill-canvas stroke-ink"
                strokeWidth="2"
            />
        </svg>
    );
}

interface GuidePictureProps {
    picture: Picture;
    /** Bigger marks on the paper and the phone's card. */
    large?: boolean;
    /**
     * `width` (the default) fills its column; `height` fills a box of fixed
     * height and takes its width from its own proportions -- the paper.
     */
    fill?: 'width' | 'height';
    className?: string;
}

export function GuidePicture({
    picture,
    large = false,
    fill = 'width',
    className = '',
}: GuidePictureProps) {
    const sizing = fill === 'height' ? 'h-full w-auto max-w-full' : 'w-full';
    const isOutline = picture.kind === 'outline';
    const w = isOutline ? OUTLINE_W : (picture.w ?? 0);
    const h = isOutline ? OUTLINE_H : (picture.h ?? 0);
    const url = picture.file ? pictureUrl(picture.file) : undefined;
    // A screenshot has no marks: it is shown whole, at its own proportions.
    if (picture.kind === 'screen') {
        return (
            <img
                src={url}
                alt={picture.alt}
                className={`block ${sizing} rounded-md border border-line bg-surface object-contain ${className}`}
            />
        );
    }
    const lens = picture.lens;
    return (
        <figure
            role="img"
            aria-label={picture.alt}
            style={{ aspectRatio: `${w} / ${h}` }}
            className={`relative ${sizing} overflow-hidden rounded-md border border-line bg-surface ${className}`}
        >
            {isOutline ? (
                picture.outline === 'scanner' ? (
                    <ScannerOutline />
                ) : (
                    <PcOutline />
                )
            ) : (
                <img src={url} alt="" className="absolute inset-0 size-full object-fill" />
            )}
            {(picture.boxes ?? []).map(([x, y, bw, bh], index) => (
                <Box
                    key={`box-${index}`}
                    style={{
                        left: pct(x - 4, w),
                        top: pct(y - 4, h),
                        width: pct(bw + 8, w),
                        height: pct(bh + 8, h),
                    }}
                />
            ))}
            {lens && (
                <>
                    {/* Where the enlarged corner is, framed thin on the whole photo. */}
                    <Box
                        style={{
                            left: pct(lens.region[0], w),
                            top: pct(lens.region[1], h),
                            width: pct(lens.region[2], w),
                            height: pct(lens.region[3], h),
                        }}
                    />
                    <span
                        aria-hidden="true"
                        style={{ aspectRatio: `${lens.region[2]} / ${lens.region[3]}` }}
                        className="absolute bottom-[4%] left-[4%] w-[42%] overflow-hidden rounded-md border-2 border-ink bg-surface"
                    >
                        <img
                            src={url}
                            alt=""
                            className="absolute max-w-none"
                            style={{
                                width: pct(w, lens.region[2]),
                                left: `-${pct(lens.region[0], lens.region[2])}`,
                                top: `-${pct(lens.region[1], lens.region[3])}`,
                            }}
                        />
                        <Box
                            style={{
                                left: pct(lens.box[0] - lens.region[0] - 2, lens.region[2]),
                                top: pct(lens.box[1] - lens.region[1] - 2, lens.region[3]),
                                width: pct(lens.box[2] + 4, lens.region[2]),
                                height: pct(lens.box[3] + 4, lens.region[3]),
                            }}
                        />
                        <Mark
                            n={lens.n}
                            large={large}
                            left={pct(
                                Math.min(
                                    lens.box[0] - lens.region[0] + lens.box[2] + 14,
                                    lens.region[2] - 8,
                                ),
                                lens.region[2],
                            )}
                            top={pct(
                                lens.box[1] - lens.region[1] + lens.box[3] / 2,
                                lens.region[3],
                            )}
                        />
                    </span>
                </>
            )}
            {(picture.marks ?? []).map((mark) => (
                <Mark
                    key={mark.n}
                    n={mark.n}
                    large={large}
                    left={pct(mark.x, w)}
                    top={pct(mark.y, h)}
                />
            ))}
        </figure>
    );
}
