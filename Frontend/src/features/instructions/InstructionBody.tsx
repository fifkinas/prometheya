import { lazy, Suspense, type ComponentType } from 'react';

import { Skeleton } from '@/components/ui';

import { ChunkUnavailable } from './ChunkUnavailable';
// Type only, erased from the build: this module must not import the
// renderer's chunk statically.
import type { MarkdownSurface } from './MarkdownRenderer';

interface BodyProps {
    markdown: string;
    /** Where it is read — see `MarkdownSurface`. The viewer's page by default. */
    surface?: MarkdownSurface;
}

/**
 * The text as it was typed, when the renderer cannot be had.
 *
 * The renderer's chunk is not in the precache (see `MarkdownRenderer`), so a
 * station whose server went away between listing the instructions and opening
 * one would otherwise throw the failed import up to the root and blank the
 * whole station. Unformatted words are worth more at a bench than no words.
 *
 * React.lazy keeps this fallback for the life of the page, so the reader is
 * told, and offered the reload that fetches the renderer afresh
 * (`ChunkUnavailable`). Not in the admin's preview: a reload there would throw
 * away the text being typed, and the saved instruction is unaffected.
 */
function PlainText({ markdown, surface }: BodyProps) {
    return (
        <div className="flex flex-col gap-4">
            <p className="whitespace-pre-wrap text-base leading-relaxed text-ink">{markdown}</p>
            {surface !== 'editor' && <ChunkUnavailable />}
        </div>
    );
}

const MarkdownRenderer = lazy<ComponentType<BodyProps>>(() =>
    import('./MarkdownRenderer').catch(() => ({ default: PlainText })),
);

/**
 * An instruction's markdown, rendered.
 *
 * `react-markdown` and `remark-gfm` arrive lazily, the first time any body is
 * shown, and never for a screen that only lists titles. Raw HTML in the text
 * renders as text — the reasons are in `MarkdownRenderer`.
 */
export function InstructionBody({ markdown, surface = 'page' }: BodyProps) {
    if (markdown.trim() === '') return null;
    return (
        <Suspense fallback={<Skeleton lines={3} />}>
            <MarkdownRenderer markdown={markdown} surface={surface} />
        </Suspense>
    );
}
