import { ChevronLeft, ChevronRight } from 'lucide-react';

/**
 * Numbered pages with arrows, the way a book reader does it.
 *
 * The journal grew from fifty rows to five hundred and became one column you
 * scrolled through until you gave up. The owner, 21.08.2026:
 * «сделать, чтобы это всё помещалось на одну страницу, а снизу вкладки 1, 2, 3 и стрелочки».
 *
 * Everything is client-side: the rows are already in the browser, so a page is
 * a slice, not a request. Nothing here knows what it is paging.
 */

export interface PaginationProps {
    /** 1-based, because that is what the buttons say. */
    page: number;
    pageCount: number;
    onChange: (page: number) => void;
    className?: string;
}

/** How many numbers sit either side of the current one before the ellipsis. */
const NEIGHBOURS = 1;

/**
 * The numbers to draw, with `null` where a run was collapsed.
 *
 * First and last are always shown so the size of the list is readable at a
 * glance — a reader who cannot see «7» does not know whether they are near the
 * end.
 */
function pageWindow(page: number, pageCount: number): (number | null)[] {
    if (pageCount <= 7) return Array.from({ length: pageCount }, (_, i) => i + 1);

    const kept = new Set<number>([1, pageCount]);
    for (let n = page - NEIGHBOURS; n <= page + NEIGHBOURS; n += 1) {
        if (n >= 1 && n <= pageCount) kept.add(n);
    }
    // Keep the row a stable width near the ends, where the window would
    // otherwise lose the neighbours it cannot centre.
    if (page <= 3) [2, 3, 4].forEach((n) => kept.add(n));
    if (page >= pageCount - 2)
        [pageCount - 3, pageCount - 2, pageCount - 1].forEach((n) => kept.add(n));

    const sorted = [...kept].sort((a, b) => a - b);
    const out: (number | null)[] = [];
    let previous = 0;
    for (const n of sorted) {
        // A gap of exactly one page becomes that page, not an ellipsis: «1 … 3»
        // is the same width as «1 2 3» and hides a page you could have clicked.
        if (previous && n - previous === 2) out.push(previous + 1);
        else if (previous && n - previous > 2) out.push(null);
        out.push(n);
        previous = n;
    }
    return out;
}

const STEP =
    'flex h-11 min-w-11 items-center justify-center rounded-md px-3 text-sm font-semibold transition-colors duration-100';

export function Pagination({ page, pageCount, onChange, className = '' }: PaginationProps) {
    // One page is not a choice, and a row of controls that can only do nothing
    // is worse than no row.
    if (pageCount <= 1) return null;

    const go = (next: number) => {
        if (next >= 1 && next <= pageCount && next !== page) onChange(next);
    };

    return (
        <nav
            aria-label="Сторінки"
            className={`flex flex-wrap items-center justify-center gap-1 ${className}`}
        >
            <button
                type="button"
                onClick={() => go(page - 1)}
                disabled={page === 1}
                aria-label="Попередня сторінка"
                className={`${STEP} text-ink-muted hover:bg-surface-hover hover:text-ink disabled:pointer-events-none disabled:opacity-40`}
            >
                <ChevronLeft size={18} aria-hidden="true" />
            </button>

            {pageWindow(page, pageCount).map((number, index) =>
                number === null ? (
                    <span
                        // The gaps carry no identity of their own; their place
                        // in the row is what they are.
                        key={`gap-${index}`}
                        aria-hidden="true"
                        className="flex h-11 w-6 items-center justify-center text-ink-muted"
                    >
                        …
                    </span>
                ) : (
                    <button
                        key={number}
                        type="button"
                        onClick={() => go(number)}
                        aria-label={`Сторінка ${number}`}
                        aria-current={number === page ? 'page' : undefined}
                        className={`${STEP} ${
                            number === page
                                ? 'bg-accent/15 text-accent-text'
                                : 'text-ink-muted hover:bg-surface-hover hover:text-ink'
                        }`}
                    >
                        {number}
                    </button>
                ),
            )}

            <button
                type="button"
                onClick={() => go(page + 1)}
                disabled={page === pageCount}
                aria-label="Наступна сторінка"
                className={`${STEP} text-ink-muted hover:bg-surface-hover hover:text-ink disabled:pointer-events-none disabled:opacity-40`}
            >
                <ChevronRight size={18} aria-hidden="true" />
            </button>
        </nav>
    );
}
