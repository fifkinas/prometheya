import { useState } from 'react';

import type { WorkerRequestFile } from '@/api/payments.schema';
import { Button, Modal } from '@/components/ui';

import { fileTitle, megabytes } from './requestWords';

interface RequestFileStripProps {
    files: readonly WorkerRequestFile[];
    /** The route that serves a file to this reader — the author's or the office's (D7). */
    urlOf: (fileId: number) => string;
    /**
     * `modal` in the office panel (P-180 D7: the photo in the `Modal`, the video
     * in the native player); `inline` inside «Мій профіль», which is itself a
     * modal and gets no second one over it (amendment 1, D2b).
     */
    viewer: 'modal' | 'inline';
}

/** «Відео · 0:14 · 21 МБ» — what a video is before anybody spends the bytes on it. */
const caption = (file: WorkerRequestFile, all: readonly WorkerRequestFile[]) =>
    `${fileTitle(file, all)} · ${megabytes(file.byte_count)}`;

function Viewing({
    file,
    all,
    url,
}: {
    file: WorkerRequestFile;
    all: readonly WorkerRequestFile[];
    url: string;
}) {
    return file.kind === 'video' ? (
        <figure className="m-0 flex flex-col gap-2">
            {/* A worker films the screen at the bench: there is no caption
                track, and the request's own words above are the words. */}
            {/* eslint-disable-next-line jsx-a11y/media-has-caption */}
            <video
                controls
                preload="metadata"
                playsInline
                src={url}
                className="aspect-video w-full max-w-full rounded-lg border border-line bg-surface"
            />
            <figcaption className="text-xs text-ink-muted tnum">{caption(file, all)}</figcaption>
        </figure>
    ) : (
        <figure className="m-0 flex flex-col gap-2">
            <img
                src={url}
                alt={`${fileTitle(file, all)} до звернення`}
                className="mx-auto max-h-[75vh] w-auto max-w-full rounded-md object-contain"
            />
            <figcaption className="text-xs text-ink-muted tnum">{caption(file, all)}</figcaption>
        </figure>
    );
}

/**
 * The files under a request's words (D7): a tile each — its name on one line,
 * its size on the next — and a press opens it. Nothing loads until it is
 * pressed: `preload="metadata"` at most, so a list of five videos does not
 * start five downloads over the factory Wi-Fi.
 */
export function RequestFileStrip({ files, urlOf, viewer }: RequestFileStripProps) {
    const [openId, setOpenId] = useState<number | null>(null);
    const opened = files.find((file) => file.id === openId) ?? null;

    if (files.length === 0) return null;

    return (
        <div className="flex flex-col gap-3">
            <ul className="m-0 flex list-none flex-wrap gap-2 p-0">
                {files.map((file) => (
                    <li key={file.id}>
                        <button
                            type="button"
                            onClick={() => setOpenId(openId === file.id ? null : file.id)}
                            aria-pressed={viewer === 'inline' ? openId === file.id : undefined}
                            aria-label={`Відкрити: ${caption(file, files)}`}
                            className="flex min-h-[44px] w-full max-w-[112px] flex-col items-start gap-0.5 rounded-md border border-line bg-surface-raised px-3 py-2 text-left hover:border-accent focus-visible:border-accent"
                        >
                            <span className="w-full truncate text-sm font-semibold text-ink">
                                {fileTitle(file, files)}
                            </span>
                            <span className="text-xs text-ink-muted tnum">
                                {megabytes(file.byte_count)}
                            </span>
                        </button>
                    </li>
                ))}
            </ul>

            {viewer === 'inline' && opened && (
                <Viewing file={opened} all={files} url={urlOf(opened.id)} />
            )}

            {viewer === 'modal' && (
                <Modal
                    isOpen={opened !== null}
                    onClose={() => setOpenId(null)}
                    title={
                        opened?.kind === 'video' ? 'Відео' : opened ? fileTitle(opened, files) : ''
                    }
                    size="xl"
                    footer={
                        <Button variant="secondary" onClick={() => setOpenId(null)}>
                            Закрити
                        </Button>
                    }
                >
                    {opened && <Viewing file={opened} all={files} url={urlOf(opened.id)} />}
                </Modal>
            )}
        </div>
    );
}
