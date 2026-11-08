import type { ReactNode } from 'react';
import { ArrowRight } from 'lucide-react';

/**
 * The frame every card of «Огляд» shares: a section with its name for a
 * screen reader, a heading row with an optional link, and the body. The
 * `data-card` attribute is what the fit spec measures the grid by.
 */
export function OverviewCard({
    id,
    title,
    aside,
    children,
    className = '',
}: {
    id: string;
    title: string;
    /** The right end of the heading row: a link, a chip, a quiet note. */
    aside?: ReactNode;
    children: ReactNode;
    className?: string;
}) {
    return (
        <section
            data-card={id}
            aria-label={title}
            className={`flex min-h-0 min-w-0 flex-col overflow-hidden rounded-lg border border-line bg-surface ${className}`}
        >
            <div className="flex min-w-0 items-center gap-3 px-4 pb-1.5 pt-3 [@media(max-height:820px)]:pb-1 [@media(max-height:820px)]:pt-2">
                <h2 className="m-0 truncate text-[15px] font-bold tracking-tight text-ink">
                    {title}
                </h2>
                {aside && <div className="ml-auto flex shrink-0 items-center gap-3">{aside}</div>}
            </div>
            {children}
        </section>
    );
}

/**
 * A heading-row link that moves the panel somewhere else. A button, because
 * the panel's sections are tab state and not addresses; the label is where
 * it goes.
 */
export function CardLink({ label, onClick }: { label: string; onClick: () => void }) {
    return (
        <button
            type="button"
            onClick={onClick}
            className="inline-flex items-center gap-1 rounded-sm text-[13px] font-semibold text-accent-text hover:underline focus-visible:outline-2 focus-visible:outline-accent"
        >
            {label}
            <ArrowRight size={14} aria-hidden="true" />
        </button>
    );
}

/** A line inside a card saying what is missing, in words. */
export function CardNote({
    children,
    tone = 'muted',
}: {
    children: ReactNode;
    tone?: 'muted' | 'danger';
}) {
    return (
        <p
            role={tone === 'danger' ? 'alert' : undefined}
            className={`m-0 px-4 pb-3 text-[13.5px] ${tone === 'danger' ? 'font-semibold text-danger' : 'text-ink-muted'}`}
        >
            {children}
        </p>
    );
}

/** A retry under a failed read, the size of a heading-row link. */
export function RetryButton({ onClick }: { onClick: () => void }) {
    return (
        <button
            type="button"
            onClick={onClick}
            className="mx-4 mb-3 self-start rounded-md border border-line-strong px-3 py-1.5 text-[13px] font-semibold text-ink hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-accent"
        >
            Завантажити ще раз
        </button>
    );
}
