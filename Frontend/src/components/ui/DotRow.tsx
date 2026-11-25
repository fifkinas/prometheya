import type { ReactNode } from 'react';

export interface DotItem {
    key: string;
    node: ReactNode;
}

/**
 * Groups joined by «·» that wrap between groups, never inside one, with the
 * separator drawn only between two groups that share a line («У-9a» wave 2).
 *
 * Every group carries its separator in front of it, inside the same unbroken
 * box, so a line never ends on one. The row starts 1em to the left of its box
 * and clips that strip (`.dot-row` in index.css), so the separator of a group
 * that opens a line falls into the clipped strip — no measuring in script.
 * The separators are `aria-hidden`: a screen reader reads the groups alone.
 */
export function DotRow({
    items,
    className = '',
}: {
    items: readonly DotItem[];
    className?: string;
}) {
    return (
        <span className={`dot-row ${className}`}>
            <span className="dot-row-line">
                {items.map((item) => (
                    <span key={item.key} className="dot-row-group">
                        <span aria-hidden="true" className="dot-row-sep">
                            ·
                        </span>
                        {item.node}
                    </span>
                ))}
            </span>
        </span>
    );
}
