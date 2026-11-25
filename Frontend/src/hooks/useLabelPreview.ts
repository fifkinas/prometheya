import { useEffect, useRef, useState } from 'react';

import { staffApi } from '@/api/staff.api';

type PreviewRequest = Parameters<typeof staffApi.previewLabel>[0];

/**
 * A live picture of the label being edited.
 *
 * The point of drawing labels instead of spelling them in printer commands is
 * that the same function produces both, so what is on screen is what comes off
 * the roll. That only pays off if the screen keeps up with the typing, hence
 * the debounce and the generation counter: every keystroke is a different
 * label, and the answer to the one before it is worthless — worse than
 * worthless if it arrives late and overwrites the current one.
 *
 * The object URL is owned here so no caller has to remember to revoke it.
 * Without that the whole PNG stays in memory until the tab closes, and these
 * tablets are not reloaded for weeks — the exact leak `downloadFile` was
 * written to stop repeating.
 *
 * Pass `null` to ask for nothing. An incomplete form then shows no preview
 * rather than an error, because the person is still typing; the last good
 * picture is kept, so completing the form again does not flash an empty box.
 *
 * `exact` («НЛ-1a») is the server's word on the picture: true when it is the
 * sticker itself (a printer on «Малюнок»), false when it imitates the
 * printer's own font, whose letters are of different widths.
 */
export function useLabelPreview(request: PreviewRequest | null, debounceMs = 350) {
    const [url, setUrl] = useState<string | null>(null);
    const [exact, setExact] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [isLoading, setIsLoading] = useState(false);

    // Serialised so the effect re-runs when the CONTENT changes, rather than on
    // every render that rebuilds the same object literal.
    const key = request ? JSON.stringify(request) : null;

    const generation = useRef(0);
    // Only ever written from an async callback or a cleanup, never during a
    // render: this is what the unmount cleanup revokes.
    const urlRef = useRef<string | null>(null);

    useEffect(() => {
        if (!key) return;

        const mine = ++generation.current;
        const timer = setTimeout(() => {
            setIsLoading(true);
            void staffApi
                .previewLabel(JSON.parse(key) as PreviewRequest)
                .then((preview) => {
                    if (mine !== generation.current) return;
                    if (urlRef.current) URL.revokeObjectURL(urlRef.current);
                    urlRef.current = URL.createObjectURL(preview.blob);
                    setUrl(urlRef.current);
                    setExact(preview.exact);
                    setError(null);
                })
                .catch((caught: unknown) => {
                    if (mine !== generation.current) return;
                    // The server's own message. Something like
                    // «Текст не вміщається на наклейку» is advice about the
                    // values on screen, not a fault to hide behind a wording
                    // of ours.
                    setError(caught instanceof Error ? caught.message : 'Не вдалося намалювати');
                    setUrl(null);
                })
                .finally(() => {
                    if (mine === generation.current) setIsLoading(false);
                });
        }, debounceMs);

        return () => clearTimeout(timer);
    }, [key, debounceMs]);

    useEffect(
        () => () => {
            if (urlRef.current) URL.revokeObjectURL(urlRef.current);
            urlRef.current = null;
        },
        [],
    );

    return { url: key ? url : null, error: key ? error : null, exact, isLoading };
}
