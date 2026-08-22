import { useMemo, useState } from 'react';

import type { StaffMember } from '@/api/admin.api';
import { Input } from '@/components/ui';
import { compareWorkers, getRoleLabel } from '@/lib/roles';

interface PeopleListProps {
    workers: StaffMember[];
    selectedId: number | null;
    onSelect: (id: number) => void;
    className?: string;
}

/**
 * Everybody on the plant, findable.
 *
 * There was no search anywhere: the staff no longer fits on a screen, and the
 * only way to a person was to scroll a roster until their name went past. Both
 * fields people actually know are searched — the surname and the payroll number
 * — because «хто такий 014» is asked as often as «де Петренко».
 *
 * The order is `compareWorkers` and nothing else: post, then surname, then id.
 * No count of marks, no output, nothing that changes during a shift — this list
 * must look the same at 08:00 and at 16:00 (invariant 28).
 */
export default function PeopleList({
    workers,
    selectedId,
    onSelect,
    className = '',
}: PeopleListProps) {
    const [query, setQuery] = useState('');

    const found = useMemo(() => {
        const needle = query.trim().toLowerCase();
        const matched = needle
            ? workers.filter(
                  (w) =>
                      w.full_name.toLowerCase().includes(needle) ||
                      w.unique_code.toLowerCase().includes(needle),
              )
            : workers;
        // A copy: `workers` is the query's cached array, and sorting in place
        // would reorder it for every other panel reading the same object.
        return [...matched].sort(compareWorkers);
    }, [workers, query]);

    return (
        <div className={`flex flex-col gap-3 ${className}`}>
            <Input
                inputSize="sm"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Прізвище або табельний номер"
                aria-label="Пошук працівника"
            />
            <p className="text-xs font-semibold text-ink-muted">
                {query.trim() ? `Знайдено: ${found.length}` : `Усього: ${found.length}`}
            </p>
            {/* Its own scroll box, not the page's: the card on the right is
                taller than this list on a wide screen and shorter on a narrow
                one, and neither should drag the other. */}
            <div className="flex max-h-[70vh] flex-col gap-1 overflow-y-auto pr-1">
                {found.map((w) => {
                    const isSelected = w.id === selectedId;
                    return (
                        <button
                            key={w.id}
                            type="button"
                            aria-current={isSelected}
                            onClick={() => onSelect(w.id)}
                            className={`flex w-full items-baseline justify-between gap-3 rounded-md border px-3 py-2 text-left transition-colors ${
                                isSelected
                                    ? 'border-accent bg-accent/10'
                                    : 'border-transparent hover:border-line-strong hover:bg-surface-raised'
                            }`}
                        >
                            <span className="min-w-0">
                                <span className="block truncate text-sm font-semibold text-ink">
                                    {w.full_name}
                                </span>
                                <span className="block truncate text-xs text-ink-muted">
                                    {getRoleLabel(w.specialization) || 'Без посади'}
                                </span>
                            </span>
                            <span className="shrink-0 font-mono text-xs text-ink-muted">
                                {w.unique_code}
                            </span>
                        </button>
                    );
                })}
                {found.length === 0 && (
                    <p className="px-3 py-6 text-center text-sm text-ink-muted">
                        Нікого не знайдено. Спробуйте частину прізвища або табельний номер.
                    </p>
                )}
            </div>
        </div>
    );
}
