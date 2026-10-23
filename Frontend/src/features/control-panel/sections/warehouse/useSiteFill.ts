import { useMutation } from '@tanstack/react-query';
import { useState } from 'react';

import { directorApi, type MaterialPageInfo } from '@/api/director.api';

/** «Заповнити з сайту» on the create form, as one piece of state («Ж-4d»). */
export interface SiteFillState {
    url: string;
    setUrl: (url: string) => void;
    /** What the last successful read found, or null before one. */
    info: MaterialPageInfo | null;
    keepPhoto: boolean;
    setKeepPhoto: (keep: boolean) => void;
    isReading: boolean;
    /** The server's sentence for a read it refused, or null. */
    error: string | null;
    read: () => void;
    /** Back to an empty field: the form was opened again for another material. */
    reset: () => void;
    /**
     * The photo to store once the material exists, or null: there is a
     * preview AND the box is still ticked. Nothing else asks for the photo.
     */
    photoToKeep: string | null;
}

/**
 * Reads a product page through `POST /director/materials/fetch-info` and hands
 * what it found to `onRead`, which fills the form's own fields — so the name
 * stays the form's, editable like any typed value.
 *
 * A new read clears the previous answer first: a description and a photo from
 * the last link, shown under a link that has since failed, would be read as
 * this one's.
 */
export function useSiteFill(onRead: (info: MaterialPageInfo) => void): SiteFillState {
    const [url, setUrl] = useState('');
    const [info, setInfo] = useState<MaterialPageInfo | null>(null);
    const [keepPhoto, setKeepPhoto] = useState(true);

    const reading = useMutation({
        mutationFn: (link: string) => directorApi.fetchMaterialInfo(link),
        onMutate: () => setInfo(null),
        onSuccess: (found) => {
            setInfo(found);
            setKeepPhoto(true);
            onRead(found);
        },
    });

    return {
        url,
        setUrl,
        info,
        keepPhoto,
        setKeepPhoto,
        isReading: reading.isPending,
        error: reading.error?.message ?? null,
        read: () => {
            const link = url.trim();
            if (link && !reading.isPending) reading.mutate(link);
        },
        reset: () => {
            reading.reset();
            setUrl('');
            setInfo(null);
            setKeepPhoto(true);
        },
        photoToKeep: info?.image_url && keepPhoto ? info.image_url : null,
    };
}
