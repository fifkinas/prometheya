import { useState } from 'react';

import { Badge, Input, Switch } from '@/components/ui';

/**
 * One row of the rights matrix, already decided.
 *
 * The matrix is shared by three screens that answer the same question under
 * different rules — a bundle in «Системні ролі», a post in «Права посади»,
 * a person in the dossier — so the rules stay with each caller and the rows
 * arrive here as data. A presentational file cannot grow a second opinion
 * about who may hand out what.
 */
export interface PermissionMatrixRow {
    code: string;
    label: string;
    checked: boolean;
    disabled: boolean;
    /** Why the row is grey, said under the label instead of met as a 403. */
    description?: string;
    /** «змінено вручну» beside a personal deviation from the post's base. */
    badge?: string;
}

interface PermissionMatrixProps {
    rows: PermissionMatrixRow[];
    onToggle: (code: string, next: boolean) => void;
}

/**
 * The most rows a list may have and still be drawn without a search box.
 *
 * 11.09.2026, «вкладка права плохо работают»: a box over a list that fits on
 * one screen is one more thing to read before the first checkbox, and it
 * answers a question nobody at that list is asking. 24 rows is about what a
 * laptop screen shows at once in the dossier.
 */
const SEARCH_ABOVE = 24;

/**
 * The rights list, with a search box over it once it is long.
 *
 * «в досье огромнейший список прав, поиск, галочки» — the owner, 29.08.2026.
 * The list is every permission in the system and it only grows, so finding
 * one right by scrolling is the thing the search exists to replace.
 * Filtering matches the Ukrainian label and the code, case-insensitively —
 * the label is what the person reads, the code is what a developer greps.
 */
export default function PermissionMatrix({ rows, onToggle }: PermissionMatrixProps) {
    const [query, setQuery] = useState('');
    const searchable = rows.length > SEARCH_ABOVE;
    // A query typed while the box was there must not keep filtering once the
    // list shrinks and the box is gone — nothing on screen would say why.
    const needle = searchable ? query.trim().toLowerCase() : '';
    const visible = needle
        ? rows.filter(
              (row) =>
                  row.label.toLowerCase().includes(needle) ||
                  row.code.toLowerCase().includes(needle),
          )
        : rows;

    return (
        <div className="flex flex-col gap-2">
            {searchable && (
                <Input
                    aria-label="Пошук права"
                    placeholder="Пошук права…"
                    inputSize="sm"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                />
            )}
            {visible.map((row) => (
                <Switch
                    key={row.code}
                    checked={row.checked}
                    disabled={row.disabled}
                    onChange={(next) => onToggle(row.code, next)}
                    label={
                        row.badge ? (
                            <span className="inline-flex flex-wrap items-center gap-2">
                                {row.label}
                                <Badge tone="accent" size="sm">
                                    {row.badge}
                                </Badge>
                            </span>
                        ) : (
                            row.label
                        )
                    }
                    description={row.description}
                    className="rounded-md bg-surface-raised px-3 py-2"
                />
            ))}
            {visible.length === 0 && needle && (
                <p className="py-2 text-center text-sm text-ink-muted">
                    Жодне право не містить «{query.trim()}»
                </p>
            )}
        </div>
    );
}
