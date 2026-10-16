import { useState, type ReactNode } from 'react';

import { Badge, Input, Switch } from '@/components/ui';
import { hintsFor, type PermissionMatrixGroup, type PermissionMatrixRow } from './permissionHints';

export type { PermissionMatrixGroup, PermissionMatrixRow } from './permissionHints';

interface PermissionMatrixProps {
    rows: PermissionMatrixRow[];
    onToggle: (code: string, next: boolean) => void;
    /** Draw the rows under these headings, in this order; absent — one flat list. */
    groups?: readonly PermissionMatrixGroup[] | undefined;
    /** The level of the group headings, under whatever heading the screen has. */
    headingLevel?: 4 | 5;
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

function MatrixRow({
    row,
    hint,
    outlined,
    onToggle,
}: {
    row: PermissionMatrixRow;
    hint: string | undefined;
    outlined: boolean;
    onToggle: (code: string, next: boolean) => void;
}) {
    const description =
        row.description || row.condition ? (
            <>
                {row.description}
                {row.description && row.condition ? <br /> : null}
                {row.condition}
            </>
        ) : undefined;
    return (
        <div
            data-testid={`permission-row-${row.code}`}
            data-outlined={outlined ? 'true' : undefined}
            className={`rounded-md bg-surface-raised ${outlined ? 'ring-2 ring-warning' : ''}`}
        >
            <Switch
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
                description={description}
                className="px-3 py-2"
            />
            {hint && (
                // Ink on the warning rule rather than warning-coloured text:
                // the amber on a light surface reads below 4.5:1.
                <p
                    role="status"
                    className="mx-3 mb-2 border-l-2 border-warning pl-2 text-xs text-ink"
                >
                    {hint}
                </p>
            )}
        </div>
    );
}

/**
 * The rights list, under its headings, with a search box over it once long.
 *
 * «в досье огромнейший список прав, поиск, галочки» — the owner, 29.08.2026.
 * Filtering matches the Ukrainian label and the code, case-insensitively —
 * the label is what the person reads, the code is what a developer greps.
 *
 * «Ч-2» (15.10.2026, «сейчас всё вразброс»): with `groups` the rows are drawn
 * under the heading that says what they open; the search filters inside the
 * groups and keeps the heading of every group that still has a match, so a
 * found right is still read with what it belongs to. «Ч-3»: each row says
 * what it lacks to act, and the row it is waiting for is outlined.
 */
export default function PermissionMatrix({
    rows,
    onToggle,
    groups,
    headingLevel = 4,
}: PermissionMatrixProps) {
    const [query, setQuery] = useState('');
    const searchable = rows.length > SEARCH_ABOVE;
    // A query typed while the box was there must not keep filtering once the
    // list shrinks and the box is gone — nothing on screen would say why.
    const needle = searchable ? query.trim().toLowerCase() : '';
    const matches = (text: string) => text.toLowerCase().includes(needle);
    const visible = needle ? rows.filter((row) => matches(row.label) || matches(row.code)) : rows;
    // From every row, not the visible ones: a filtered-out prerequisite is
    // still off, and the hint over the row that needs it must not vanish
    // because somebody typed a word.
    const hints = hintsFor(rows);
    const Heading = headingLevel === 5 ? 'h5' : 'h4';

    const drawRow = (row: PermissionMatrixRow) => (
        <MatrixRow
            key={row.code}
            row={row}
            hint={hints.byCode.get(row.code)}
            outlined={hints.outlined.has(row.code)}
            onToggle={onToggle}
        />
    );

    let body: ReactNode;
    if (groups && groups.length > 0) {
        const known = new Set(groups.map((g) => g.code));
        const loose = visible.filter((row) => !row.group || !known.has(row.group));
        body = (
            <>
                {groups.map((group) => {
                    const members = visible.filter((row) => row.group === group.code);
                    const notes = (group.notes ?? []).filter(
                        (note) => !needle || matches(note.label) || matches(note.description),
                    );
                    if (members.length === 0 && notes.length === 0) return null;
                    return (
                        <section
                            key={group.code}
                            aria-labelledby={`permission-group-${group.code}`}
                            className="flex flex-col gap-2"
                        >
                            <div>
                                <Heading
                                    id={`permission-group-${group.code}`}
                                    className="text-sm font-semibold text-ink"
                                >
                                    {group.label}
                                </Heading>
                                <p className="text-xs text-ink-muted">{group.description}</p>
                            </div>
                            {members.map(drawRow)}
                            {notes.map((note) => (
                                <div
                                    key={note.label}
                                    className="rounded-md border border-dashed border-line px-3 py-2"
                                >
                                    <p className="text-sm text-ink">{note.label}</p>
                                    <p className="text-xs text-ink-muted">{note.description}</p>
                                </div>
                            ))}
                        </section>
                    );
                })}
                {loose.map(drawRow)}
            </>
        );
    } else {
        body = visible.map(drawRow);
    }

    return (
        <div className={`flex flex-col ${groups && groups.length > 0 ? 'gap-4' : 'gap-2'}`}>
            {searchable && (
                <Input
                    aria-label="Пошук права"
                    placeholder="Пошук права…"
                    inputSize="sm"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                />
            )}
            {body}
            {visible.length === 0 && needle && (
                <p className="py-2 text-center text-sm text-ink-muted">
                    Жодне право не містить «{query.trim()}»
                </p>
            )}
        </div>
    );
}
