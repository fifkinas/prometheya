import { useState } from 'react';

export type CatalogThumbSize = 'sm' | 'md' | 'lg';

export interface CatalogThumbProps {
    /**
     * The picture, or undefined when the card has none — the ordinary state
     * for most of the catalogue and not a failure to report. Build it with
     * `catalogThumbUrl`, never by hand: the `?v=` in it is what lets the file
     * be cached for a month and still change the moment somebody replaces it.
     */
    src?: string | undefined;
    /**
     * What the picture is of, for the empty state and for screen readers: the
     * article, the cell's code, the material's name. Not decorative — a
     * catalogue of eighteen grey rectangles is not navigable by anyone who
     * cannot see them.
     */
    label: string;
    size?: CatalogThumbSize;
    className?: string;
}

// Rectangular rather than the avatar's circle, and 4:3 rather than square: a
// battery pack is wider than it is tall and a roll of nickel strip is wider
// still, so a square crop of either is mostly background. Tailwind's scale,
// never a hard `w-[Npx]` — that is what pushed controls off a 360px phone once.
const sizes: Record<CatalogThumbSize, string> = {
    sm: 'h-10 w-14 text-[0.625rem]',
    md: 'h-16 w-24 text-xs',
    lg: 'h-28 w-40 text-sm',
};

/**
 * The picture on a catalogue card: a battery article, a cell, a material.
 *
 * Two states and no third. There is a picture, or there is the empty tile
 * reading «Без фото» — no spinner, because the browser draws a partial image
 * on its own and a spinner over it would be a state nobody is in; and no
 * error tile, because
 * a card whose file 404s and a card that never had one look identical to the
 * person and are fixed the same way.
 *
 * `brokenSrc` is the `Avatar` pattern, and it earns its place for the same
 * reason: `onError` fires once per URL, so remembering WHICH url failed lets a
 * replaced file (new `?v=`) be tried again, while a bare boolean would leave
 * the card empty until the page reloaded.
 */
export function CatalogThumb({ src, label, size = 'md', className = '' }: CatalogThumbProps) {
    const [brokenSrc, setBrokenSrc] = useState<string | null>(null);
    const shape = `shrink-0 overflow-hidden rounded-md ${sizes[size]}`;

    if (src && brokenSrc !== src) {
        return (
            <img
                src={src}
                alt={label}
                loading="lazy"
                decoding="async"
                onError={() => setBrokenSrc(src)}
                className={`${shape} bg-surface-raised object-cover ${className}`}
            />
        );
    }

    return (
        <div
            // `aria-hidden`, unlike the `<img>` above, because the card next
            // to this already names the article: a reader announcing the
            // «Без фото» tile on every row would read the catalogue twice over.
            aria-hidden="true"
            className={`${shape} flex items-center justify-center border border-dashed border-border bg-surface-raised text-ink-muted ${className}`}
        >
            Без фото
        </div>
    );
}
