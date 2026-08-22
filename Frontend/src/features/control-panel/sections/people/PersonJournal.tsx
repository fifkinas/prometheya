import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';

import { directorApi } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { EmptyState } from '@/components/ui';

interface PersonJournalProps {
    fullName: string;
}

/** As many lines as one screen holds without a second scroll of its own. */
const LIMIT = 30;

/**
 * What was done by this person, and what was done to them.
 *
 * The same five hundred rows «Журнал» already loads, filtered by name on the
 * client — a query per person would hit a table that only ever grows, and the
 * journal is cached the moment either screen has opened once.
 *
 * Matching is on the full name, not the payroll number: a number is three
 * digits and would catch every line that happened to contain them. The tab
 * therefore finds what is written about a person by name, which is what the
 * server writes; if a line names nobody, it belongs to the whole plant and
 * lives in «Журнал».
 */
export default function PersonJournal({ fullName }: PersonJournalProps) {
    const { data: logs = [], isLoading } = useQuery({
        queryKey: directorKeys.actionLogs(),
        queryFn: () => directorApi.getActionLogs(),
    });

    const mine = useMemo(() => {
        const needle = fullName.trim().toLowerCase();
        if (!needle) return [];
        return logs
            .filter(
                (log) =>
                    log.admin.toLowerCase().includes(needle) ||
                    log.desc.toLowerCase().includes(needle),
            )
            .slice(0, LIMIT);
    }, [logs, fullName]);

    if (isLoading) {
        return <p className="py-6 text-center text-sm text-ink-muted">Завантаження журналу…</p>;
    }

    if (mine.length === 0) {
        return (
            <EmptyState
                title="У журналі нічого немає"
                description="Журнал зберігає останні п'ятсот дій усього заводу. Якщо цю людину там не згадано, значить за цей час із нею нічого не робили."
            />
        );
    }

    return (
        <div className="flex flex-col gap-2">
            {mine.map((log) => (
                <div
                    key={log.id}
                    className="rounded-md border-l-4 border-accent/60 bg-canvas px-4 py-2.5"
                >
                    <div className="flex items-center justify-between gap-2">
                        <span className="min-w-0 truncate text-sm font-semibold text-ink">
                            {log.action}
                        </span>
                        <span className="shrink-0 text-xs font-semibold text-ink-muted">
                            {log.time}
                        </span>
                    </div>
                    <p className="mt-0.5 text-sm text-ink-muted">{log.desc}</p>
                    <p className="mt-0.5 text-xs text-ink-subtle">Хто: {log.admin}</p>
                </div>
            ))}
        </div>
    );
}
