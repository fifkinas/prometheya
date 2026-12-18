import React, { useState } from 'react';

import { Modal } from './Modal';

export type AvatarSize = 'sm' | 'md' | 'lg' | 'xl' | '2xl';

export interface AvatarProps {
    /** The person's full name. The initials come from it, and so does the tint. */
    name: string;
    /**
     * The photograph, or undefined when there is none — which is the normal
     * state for most of the plant and not a failure to report. Build it with
     * `workerPhotoUrl`, never by hand: the `?v=` it appends is what lets the
     * image be cached for a month and still change the moment HR replaces it.
     */
    src?: string | undefined;
    size?: AvatarSize;
    /**
     * Lands on the outermost element this draws — the button when the face
     * opens full screen, the picture or the initials circle otherwise. It used
     * to go on the `<img>` in every case, so `mx-auto` from a card centred an
     * image inside a button that stayed where it was.
     */
    className?: string;
    /**
     * The same face at `size='full'`, which turns the avatar into a button
     * that opens it over the whole screen.
     *
     * A separate URL rather than a boolean, because the avatar in a roster row
     * is the 96px thumbnail and blowing that up to fill a monitor is a picture
     * of four pixels. Build it with `workerPhotoUrl(id, 'full', version)`.
     *
     * Ignored when there is no photograph: an initials circle has nothing to
     * enlarge, and making it clickable would promise one.
     */
    fullSrc?: string | undefined;
}

// Tailwind's scale, not `w-[Npx]` — a hard pixel width is what pushed the «+»
// off the kiosk on a 360px phone (see test/responsive.test.ts).
// A photograph's circle is drawn by a hairline, not by the picture: a cut-out
// on white with dark clothes at the bottom melts into a dark card and reads as
// a white arch rather than a face in a circle. Outside the clipped element, so
// `overflow-hidden` never cuts it. Initials circles have their own tint.
const RING = 'ring-1 ring-line-strong';

const sizes: Record<AvatarSize, string> = {
    sm: 'h-8 w-8 text-xs',
    md: 'h-12 w-12 text-sm',
    lg: 'h-16 w-16 text-lg',
    // For the one place the face is the subject rather than a marker beside a
    // name: the card a foreman opens off a roster row, on a tablet held at
    // arm's length. 64px there is still a thumbnail of somebody.
    xl: 'h-24 w-24 text-2xl',
    // The phone's badge («Т-7»): whoever is beside the scanner matches this
    // face to the person holding it, at arm's length.
    '2xl': 'h-28 w-28 text-3xl',
};

/**
 * The tints an initials circle may take.
 *
 * The accent at two strengths and palette A's warm neutral at two. Success and
 * danger are deliberately absent: the busiest place these are drawn is the
 * foreman's attendance list, where green and red already mean «відмічений»
 * and «не відмічений», and a circle that borrows one of them would be a
 * status nobody set. Info blue left with «Р-27f»: a cold circle on the
 * graphite read as a notice, and blue is kept for genuine info. Semantic
 * tokens throughout (invariant 17) — no hex outside index.css.
 */
const tints: readonly [string, string, string, string] = [
    'bg-accent/15 text-accent-text',
    'bg-accent/25 text-accent-text',
    'bg-line-strong/60 text-ink',
    'bg-ink/10 text-ink',
];

/**
 * The same name always gets the same circle.
 *
 * A worker's tint must not move when a roster is re-sorted or refetched, so it
 * is computed from the name rather than from the index in a list. Not a
 * security hash and not trying to be one — the only property that matters is
 * that it is stable.
 */
function tintOf(name: string): string {
    let sum = 0;
    for (let i = 0; i < name.length; i += 1) sum = (sum + name.charCodeAt(i)) % 9973;
    // `?? tints[0]` only to satisfy noUncheckedIndexedAccess — a modulo of
    // the length cannot fall outside the tuple.
    return tints[sum % tints.length] ?? tints[0];
}

/**
 * The circle for «nobody yet».
 *
 * An empty name is not a person, so it must not be handed a person's colour.
 * The registration form draws this before anything is typed, and a tinted «?»
 * there reads as somebody whose photo failed to load rather than as a blank
 * form. Neutral surface, and no tint to change when a name does arrive.
 */
const EMPTY_TINT = 'bg-surface-raised text-ink-subtle';

/** «Бражник Станіслав» → «БС». One letter for a single-word name. */
function initialsOf(name: string): string {
    const words = name.trim().split(/\s+/).filter(Boolean);
    if (words.length === 0) return '?';
    return words
        .slice(0, 2)
        .map((word) => word.charAt(0).toUpperCase())
        .join('');
}

/**
 * A worker's face, or their initials when there is no photograph.
 *
 * `aria-hidden` throughout, and the `alt` is empty on purpose: this is only
 * ever drawn beside the person's name in text, so a screen reader announcing
 * «Бражник Станіслав» twice would be noise rather than help.
 *
 * A broken image falls back to the initials instead of the browser's own
 * torn-page glyph. That path is not hypothetical: the photo route answers 404
 * for a person whose picture was deleted from another screen, and a roster
 * that is a couple of minutes stale still carries the old `photo_version`.
 */
export const Avatar: React.FC<AvatarProps> = ({
    name,
    src,
    size = 'sm',
    className = '',
    fullSrc,
}) => {
    // The src that failed, rather than a plain boolean: HR replacing a photo
    // hands us a new URL, and a boolean would keep showing initials for the
    // new picture because nothing ever reset it.
    const [brokenSrc, setBrokenSrc] = useState<string | null>(null);
    const [expanded, setExpanded] = useState(false);
    const shape = `shrink-0 overflow-hidden rounded-full ${sizes[size]}`;

    if (src && brokenSrc !== src) {
        const picture = (
            <img
                src={src}
                alt=""
                aria-hidden="true"
                loading="lazy"
                decoding="async"
                onError={() => setBrokenSrc(src)}
                // With `fullSrc` the button below is the outer element and owns
                // the shape, size and caller's classes; the picture only fills
                // it. It used to keep its own `h-8 w-8` inside a button the
                // caller had shrunk to `h-6 w-6`: `max-width: 100%` cut the
                // width to 24px, the height stayed 32px, and the circle became
                // an upright oval («Зміни бригадирів» in tight mode, owner,
                // 18.12.2026).
                className={
                    fullSrc
                        ? 'block h-full w-full bg-surface-raised object-cover'
                        : `${shape} ${RING} bg-surface-raised object-cover ${className}`
                }
            />
        );

        if (!fullSrc) return picture;

        return (
            <>
                {/* A real button, not a div with onClick: this is the only way
                    to see a worker's face at a size you can recognise them by,
                    and it must answer the keyboard like everything else. The
                    accessible name is the person, because here — unlike the
                    bare avatar beside their name — the control IS about them. */}
                <button
                    type="button"
                    title={name}
                    aria-label={`Фото: ${name}`}
                    onClick={() => setExpanded(true)}
                    className={`${shape} ${RING} focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ${className}`}
                >
                    {picture}
                </button>
                <Modal isOpen={expanded} onClose={() => setExpanded(false)} title={name} size="md">
                    <img
                        src={fullSrc}
                        alt={`Фото: ${name}`}
                        className="mx-auto block w-full max-w-[420px] rounded-lg bg-surface-raised object-contain"
                    />
                </Modal>
            </>
        );
    }

    return (
        <span
            aria-hidden="true"
            className={`${shape} ${className} inline-flex items-center justify-center font-semibold ${
                name.trim() ? tintOf(name) : EMPTY_TINT
            }`}
        >
            {initialsOf(name)}
        </span>
    );
};

/**
 * The same initials in the same tint, in a box the caller shapes and sizes
 * («Р-27n»: the free table's planned person, as tall as the table's code,
 * when no photo was uploaded). The letters scale with the box through the
 * caller's text class; nothing here assumes a circle.
 */
export const AvatarInitials: React.FC<{ name: string; className?: string }> = ({
    name,
    className = '',
}) => (
    <span
        aria-hidden="true"
        className={`${className} inline-flex items-center justify-center font-semibold ${
            name.trim() ? tintOf(name) : EMPTY_TINT
        }`}
    >
        {initialsOf(name)}
    </span>
);
