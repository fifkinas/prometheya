import Markdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';

/**
 * The markdown itself, and the only module that imports `react-markdown`.
 *
 * Its own file so that it is its own chunk: `InstructionBody` imports it
 * lazily, and `vite.config.ts` leaves `MarkdownRenderer-*.js` out of the
 * service worker's precache, the way it leaves three.js out — the kiosk
 * installs the precache and never opens an instruction; a station opens one
 * from its drawer now and then and fetches this chunk at that moment.
 *
 * No `rehype-raw`, deliberately (plan «З-11»). Without it react-markdown turns
 * any raw HTML in the text into plain text: a `<script>` or an `<img
 * onerror>` typed into an instruction is shown as the characters it is made
 * of, nothing is ever set as HTML, and the CSP needs no exception. Links keep
 * react-markdown's own URL filter, which drops `javascript:` and the like.
 *
 * Headings step down two levels: the page's own title is an `<h2>`, and a
 * «# Заголовок» in the text must not outrank it.
 */

/**
 * Where the text is read, which decides the two things that differ
 * (review of 11.09.2026):
 * - `page` — the viewer and the cabinet: a link opens in a new tab.
 * - `station` — the wall PC in kiosk mode: a link is words. A new window
 *   would open full-screen over the station with no keyboard to close it.
 * - `editor` — the admin's live preview: a picture from another site says
 *   why it is missing and how to fix it, since the editor is where it can be.
 */
export type MarkdownSurface = 'page' | 'station' | 'editor';

/**
 * Whether a picture's address is this server's. The CSP's `img-src` allows
 * only `'self'` (and `data:` / `blob:`, which react-markdown's URL filter never
 * lets through), so any other address would render as a silently broken
 * picture; it is not rendered at all.
 */
function isSameOrigin(src: unknown): boolean {
    if (typeof src !== 'string' || src === '') return false;
    try {
        return new URL(src, window.location.href).origin === window.location.origin;
    } catch {
        return false;
    }
}

interface ImageProps {
    src?: unknown;
    alt?: string | undefined;
}

/** A picture this server holds, or its description in words. */
function ReaderImage({ src, alt }: ImageProps) {
    if (isSameOrigin(src)) {
        return (
            <img
                src={src as string}
                alt={alt ?? ''}
                loading="lazy"
                className="max-w-full rounded-md"
            />
        );
    }
    return alt ? <span className="italic text-ink-muted">{alt}</span> : null;
}

/** The preview's picture: a foreign one is named, with its repair. */
function EditorImage({ src, alt }: ImageProps) {
    if (isSameOrigin(src)) return <ReaderImage src={src} alt={alt} />;
    return (
        <span className="text-sm font-semibold text-warning">
            {alt
                ? `Картинка «${alt}» з іншого сайту тут не з'явиться - додайте її як фото кнопкою «Додати файл».`
                : "Картинка з іншого сайту тут не з'явиться - додайте її як фото кнопкою «Додати файл»."}
        </span>
    );
}

const BASE: Components = {
    h1: ({ children }) => (
        <h3 className="text-xl font-semibold tracking-tight text-ink">{children}</h3>
    ),
    h2: ({ children }) => (
        <h4 className="text-lg font-semibold tracking-tight text-ink">{children}</h4>
    ),
    h3: ({ children }) => <h5 className="text-base font-semibold text-ink">{children}</h5>,
    h4: ({ children }) => <h6 className="text-base font-semibold text-ink">{children}</h6>,
    h5: ({ children }) => <h6 className="text-base font-semibold text-ink">{children}</h6>,
    h6: ({ children }) => <h6 className="text-base font-semibold text-ink">{children}</h6>,
    p: ({ children }) => <p>{children}</p>,
    ul: ({ children }) => <ul className="list-disc space-y-1 pl-6">{children}</ul>,
    ol: ({ children }) => <ol className="list-decimal space-y-1 pl-6">{children}</ol>,
    blockquote: ({ children }) => (
        <blockquote className="border-l-4 border-line-strong pl-4 text-ink-muted">
            {children}
        </blockquote>
    ),
    a: ({ href, children }) => (
        <a
            href={href}
            target="_blank"
            rel="noreferrer"
            className="font-semibold text-accent-text underline underline-offset-2"
        >
            {children}
        </a>
    ),
    code: ({ children }) => (
        <code className="rounded bg-surface-hover px-1 py-0.5 font-mono text-sm">{children}</code>
    ),
    pre: ({ children }) => (
        <pre className="overflow-x-auto rounded-md bg-surface-hover p-3 text-sm [&_code]:bg-transparent [&_code]:p-0">
            {children}
        </pre>
    ),
    // A table wider than a phone scrolls inside its own box; the page never does.
    table: ({ children }) => (
        <div className="overflow-x-auto">
            <table className="w-full border-collapse text-sm">{children}</table>
        </div>
    ),
    th: ({ children }) => (
        <th className="border border-line px-3 py-2 text-left font-semibold">{children}</th>
    ),
    td: ({ children }) => <td className="border border-line px-3 py-2 align-top">{children}</td>,
    hr: () => <hr className="border-line" />,
    img: ReaderImage,
};

// Module scope, so each list is one object for the life of the page and not a
// new one on every render of a live preview.
const PLUGINS = [remarkGfm];

const COMPONENTS: Record<MarkdownSurface, Components> = {
    page: BASE,
    station: {
        ...BASE,
        a: ({ children }) => <span className="font-semibold text-ink">{children}</span>,
    },
    editor: { ...BASE, img: EditorImage },
};

interface MarkdownRendererProps {
    markdown: string;
    surface?: MarkdownSurface;
}

export default function MarkdownRenderer({ markdown, surface = 'page' }: MarkdownRendererProps) {
    return (
        <div className="flex min-w-0 flex-col gap-3 text-base leading-relaxed text-ink">
            <Markdown remarkPlugins={PLUGINS} components={COMPONENTS[surface]}>
                {markdown}
            </Markdown>
        </div>
    );
}
