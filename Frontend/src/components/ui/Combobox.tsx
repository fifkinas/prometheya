import { useId, useMemo, useRef, useState, type ReactNode, type Ref } from 'react';

/**
 * A text field with a list of matches under it — the WAI-ARIA combobox with a
 * listbox («У-9a», P-167 D2). The order form's article search is its first
 * caller; the table picker of plan P-161 (D6) is the second, which is why it
 * carries groups, an inactive option with its reason and a trailing action
 * row the order form does not need itself.
 *
 * The field keeps the focus the whole time: the highlighted option is named
 * by `aria-activedescendant`, ↓ ↑ move it, Enter picks it, Esc closes the list
 * and keeps the text, a click or a tap picks. No focus trap — Tab leaves.
 *
 * What matches and how an option looks are the caller's: `match` turns the
 * text into groups, `renderOption` draws one option. `inline` opens the list
 * in the page's flow instead of floating over it — the phone (D12), where a
 * floating list would cover the page the keyboard already shrank.
 */

export interface ComboboxGroup<T> {
    /** A heading over the group; null for one flat list. */
    heading: string | null;
    items: readonly T[];
}

export interface ComboboxAction {
    label: ReactNode;
    onSelect: () => void;
    /** Why the row cannot be chosen, said under it -- a right the person lacks. */
    reason?: string | null | undefined;
}

export interface ComboboxProps<T> {
    label: string;
    value: string;
    onValueChange: (text: string) => void;
    match: (text: string) => readonly ComboboxGroup<T>[];
    optionKey: (item: T) => string | number;
    renderOption: (item: T, state: { active: boolean; inactive: boolean }) => ReactNode;
    onPick: (item: T) => void;
    /** Why an option cannot be picked, said under it; null when it can. */
    inactiveReason?: ((item: T) => string | null) | undefined;
    /** One row after the options — «Створити …» and the like. */
    action?: ComboboxAction | undefined;
    /** The list in the page's flow rather than floating over it. */
    inline?: boolean | undefined;
    placeholder?: string | undefined;
    hint?: string | undefined;
    error?: string | undefined;
    /** A line under the open list: the keys, for a pointer that has a keyboard. */
    footer?: ReactNode | undefined;
    /** What the open list says when nothing matches. */
    empty?: ReactNode | undefined;
    id?: string | undefined;
    inputRef?: Ref<HTMLInputElement> | undefined;
    onBlur?: (() => void) | undefined;
}

interface Row<T> {
    kind: 'option' | 'action';
    item?: T;
    id: string;
    reason: string | null;
}

interface Section<T> {
    heading: string | null;
    headingId: string;
    rows: { row: Row<T>; at: number }[];
}

export function Combobox<T>({
    label,
    value,
    onValueChange,
    match,
    optionKey,
    renderOption,
    onPick,
    inactiveReason,
    action,
    inline = false,
    placeholder,
    hint,
    error,
    footer,
    empty,
    id,
    inputRef,
    onBlur,
}: ComboboxProps<T>) {
    const generated = useId();
    const inputId = id ?? `${generated}-input`;
    const listId = `${generated}-list`;
    const hintId = `${generated}-hint`;
    const errorId = `${generated}-error`;
    const [open, setOpen] = useState(false);
    // null: the first option that can be picked — what a new text or a fresh
    // open highlights (amendment B: the first row as soon as there are matches).
    const [active, setActive] = useState<number | null>(null);
    const listRef = useRef<HTMLDivElement>(null);

    const { rows, sections } = useMemo(() => {
        const flat: Row<T>[] = [];
        const parts: Section<T>[] = [];
        const groups = open ? match(value) : [];
        groups.forEach((group, g) => {
            const section: Section<T> = {
                heading: group.heading,
                headingId: `${generated}-g-${String(g)}`,
                rows: [],
            };
            for (const item of group.items) {
                const row: Row<T> = {
                    kind: 'option',
                    item,
                    id: `${generated}-o-${String(optionKey(item))}`,
                    reason: inactiveReason?.(item) ?? null,
                };
                section.rows.push({ row, at: flat.length });
                flat.push(row);
            }
            parts.push(section);
        });
        if (open && action) {
            flat.push({ kind: 'action', id: `${generated}-action`, reason: action.reason ?? null });
        }
        return { rows: flat, sections: parts };
    }, [open, match, value, action, generated, optionKey, inactiveReason]);

    const firstPickable = rows.findIndex((row) => row.reason === null);
    const activeIndex = active === null ? firstPickable : Math.min(active, rows.length - 1);
    const current = open && activeIndex >= 0 ? rows[activeIndex] : undefined;
    const optionCount = rows.filter((row) => row.kind === 'option').length;

    const openList = () => {
        setOpen(true);
        setActive(null);
    };

    const moveTo = (index: number) => {
        setActive(index);
        const row = rows[index];
        if (row) {
            // `scrollIntoView` is absent from jsdom; the browser has it.
            const el = listRef.current?.querySelector<HTMLElement>(`[id="${row.id}"]`);
            el?.scrollIntoView?.({ block: 'nearest' });
        }
    };

    const choose = (row: Row<T> | undefined) => {
        if (row?.reason !== null) return;
        if (!row) return;
        setOpen(false);
        if (row.kind === 'action') action?.onSelect();
        else if (row.item !== undefined) onPick(row.item);
    };

    const onKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault();
            if (!open) {
                openList();
                return;
            }
            if (rows.length === 0) return;
            const step = event.key === 'ArrowDown' ? 1 : -1;
            const from = activeIndex < 0 ? (step > 0 ? -1 : 0) : activeIndex;
            moveTo((from + step + rows.length) % rows.length);
        } else if (event.key === 'Enter') {
            if (open && current) {
                event.preventDefault();
                choose(current);
            }
        } else if (event.key === 'Escape') {
            if (open) {
                event.preventDefault();
                setOpen(false);
            }
        } else if (event.key === 'Tab') {
            setOpen(false);
        }
    };

    const optionRow = (row: Row<T>, at: number) => {
        const isActive = current?.id === row.id;
        const inactive = row.reason !== null;
        return (
            // The field keeps the focus and answers the keys for the list
            // (aria-activedescendant), so an option has no key handler and no
            // tab stop of its own: the WAI-ARIA combobox pattern.
            // eslint-disable-next-line jsx-a11y/click-events-have-key-events, jsx-a11y/interactive-supports-focus
            <div
                key={row.id}
                id={row.id}
                role="option"
                aria-selected={isActive}
                aria-disabled={inactive || undefined}
                // The field keeps the focus: a press on an option must not
                // blur it before the click lands.
                onMouseDown={(event) => event.preventDefault()}
                onMouseMove={() => {
                    if (activeIndex !== at) setActive(at);
                }}
                onClick={() => choose(row)}
                className={[
                    'relative border-b border-line px-3 py-2 last:border-b-0',
                    inactive ? 'cursor-not-allowed' : 'cursor-pointer',
                    isActive ? 'bg-surface-hover' : '',
                ].join(' ')}
            >
                {isActive && (
                    <span
                        aria-hidden="true"
                        className="absolute inset-y-0 left-0 w-0.75 bg-accent"
                    />
                )}
                {row.kind === 'action'
                    ? action?.label
                    : row.item !== undefined &&
                      renderOption(row.item, { active: isActive, inactive })}
                {row.reason && (
                    <p className="m-0 mt-1 text-[13px] text-ink-muted sm:text-xs">{row.reason}</p>
                )}
            </div>
        );
    };

    const actionRow = open && action ? rows[rows.length - 1] : undefined;

    const list = open ? (
        <div
            ref={listRef}
            id={listId}
            role="listbox"
            aria-label={label}
            className={[
                'overflow-y-auto rounded-md border border-line bg-surface',
                inline
                    ? 'mt-2 max-h-[70vh]'
                    : 'absolute inset-x-0 top-full z-30 mt-1 max-h-[420px] shadow-2',
            ].join(' ')}
        >
            {optionCount === 0 && empty ? (
                <div className="px-4 py-3 text-sm text-ink-muted">{empty}</div>
            ) : null}
            {sections.map((section) =>
                section.heading ? (
                    <div key={section.headingId} role="group" aria-labelledby={section.headingId}>
                        <div
                            id={section.headingId}
                            role="presentation"
                            className="sticky top-0 z-10 border-b border-line bg-surface-raised px-3 py-1.5 text-sm font-semibold text-ink"
                        >
                            {section.heading}
                        </div>
                        {section.rows.map(({ row, at }) => optionRow(row, at))}
                    </div>
                ) : (
                    <div key={section.headingId}>
                        {section.rows.map(({ row, at }) => optionRow(row, at))}
                    </div>
                ),
            )}
            {actionRow && (
                <div className="border-t border-line text-sm font-semibold text-accent-text">
                    {optionRow(actionRow, rows.length - 1)}
                </div>
            )}
            {footer && (
                <div
                    aria-hidden="true"
                    className="border-t border-line px-3 py-1.5 text-xs text-ink-subtle"
                >
                    {footer}
                </div>
            )}
        </div>
    ) : null;

    return (
        <div className="flex w-full min-w-0 flex-col gap-2">
            <label htmlFor={inputId} className="pl-2 overline text-[13px]! sm:text-xs!">
                {label}
            </label>
            <div className={inline ? '' : 'relative'}>
                <input
                    ref={inputRef}
                    id={inputId}
                    type="text"
                    role="combobox"
                    autoComplete="off"
                    spellCheck={false}
                    aria-autocomplete="list"
                    aria-expanded={open}
                    aria-controls={listId}
                    aria-activedescendant={current?.id}
                    aria-invalid={error ? true : undefined}
                    aria-describedby={error ? errorId : hint ? hintId : undefined}
                    value={value}
                    placeholder={placeholder}
                    onChange={(event) => {
                        onValueChange(event.target.value);
                        openList();
                    }}
                    onClick={() => {
                        if (!open) openList();
                    }}
                    onKeyDown={onKeyDown}
                    onBlur={() => {
                        setOpen(false);
                        onBlur?.();
                    }}
                    className={[
                        'w-full rounded-md border bg-surface-raised px-5 py-3.5 text-base text-ink transition-colors',
                        'placeholder:text-ink-subtle',
                        error ? 'border-danger' : 'border-line focus:border-accent',
                    ].join(' ')}
                />
                {list}
            </div>
            {error ? (
                <p
                    id={errorId}
                    role="alert"
                    className="m-0 pl-2 text-[13px] font-semibold text-danger sm:text-xs"
                >
                    {error}
                </p>
            ) : hint ? (
                <p id={hintId} className="m-0 pl-2 text-[13px] text-ink-subtle sm:text-xs">
                    {hint}
                </p>
            ) : null}
        </div>
    );
}
