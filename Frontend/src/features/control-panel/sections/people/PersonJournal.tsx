import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { adminApi, type WorkerJournalRow } from '@/api/admin.api';
import { staffKeys } from '@/api/queryKeys';
import { Badge, Button, EmptyState } from '@/components/ui';
import { shortenName } from '@/features/control-panel/sections/director.utils';
import { formatHistoryStamp } from '@/features/control-panel/sections/dossier/attendance.utils';
import { formatFullDate } from '@/lib/date';

interface PersonJournalProps {
    workerId: number;
    /**
     * «Р-27m»: the panel's chosen day, or null on today. A chosen day opens on
     * that day's lines with «Показати весь журнал»; today opens the whole
     * journal — «today's lines only» would open it almost empty every morning.
     */
    day?: string | null;
}

/**
 * What each `action_type` is called on screen.
 *
 * The codes are English because they live in a database column; the labels are
 * Ukrainian because a director reads them. Anything not listed falls back to
 * «Інше» — the vocabulary is a CHECK constraint that can gain a code before
 * this file hears about it, and an unlabelled row is better than an English
 * token on a director's screen.
 */
const OTHER = 'Інше';

const TYPE_LABELS: Record<string, string> = {
    registration: 'Реєстрація',
    post: 'Посада',
    rights: 'Права',
    archive: 'Архів',
    payout: 'Оплата',
    profile: 'Профіль',
    // «И-5b»: the registry's lines, sent only to a reader with `manage_accesses`.
    access: 'Доступи',
    other: OTHER,
};

/** Attendance rows come from the other table and have their own vocabulary. */
const ATTENDANCE_LABEL = 'Явка';

function label(row: WorkerJournalRow): string {
    if (row.kind === 'attendance') return ATTENDANCE_LABEL;
    return TYPE_LABELS[row.action_type] ?? OTHER;
}

/**
 * One person's history: what was done to them, and by whom.
 *
 * Read from `/admin/worker/:id/journal`, which merges the per-person journal
 * with that person's attendance-change history and answers newest first. It
 * replaced a client-side filter of the plant-wide log by surname — five
 * hundred rows of everything fetched to draw thirty about one person, with
 * «Іваненко» matching every line that named any «Іваненко» and nothing at all
 * for somebody whose name never appeared in a description.
 *
 * The server's order is the order drawn: two tables with two clocks cannot be
 * re-sorted here without knowing which of them the DST border fell inside.
 *
 * Both tables are purged at sixty days, which is why the empty state says so
 * rather than apologising — «нічого немає» and «уже не зберігається» are
 * different answers and the tab has to be able to give the second one.
 */
export default function PersonJournal({ workerId, day = null }: PersonJournalProps) {
    // «Показати весь журнал» on a chosen day; a new day opens on its lines again.
    const [whole, setWhole] = useState<{ day: string | null } | null>(null);
    const showWhole = whole !== null && whole.day === day;
    const cut = day !== null && !showWhole ? day : null;
    const {
        data: rows = [],
        isLoading,
        isError,
        error,
    } = useQuery({
        queryKey: staffKeys.workerJournal(workerId, cut),
        queryFn: () => adminApi.getWorkerJournal(workerId, cut),
    });

    // The chosen day's heading and the way between its lines and the whole.
    const dayBar = day !== null && (
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <span className="overline">
                {cut ? `Записи за ${formatFullDate(day)}` : 'Увесь журнал'}
            </span>
            <Button variant="ghost" size="sm" onClick={() => setWhole(cut ? { day } : null)}>
                {cut ? 'Показати весь журнал' : `Показати лише ${formatFullDate(day)}`}
            </Button>
        </div>
    );

    if (isLoading) {
        return (
            <>
                {dayBar}
                <p className="py-6 text-center text-sm text-ink-muted">Завантаження журналу…</p>
            </>
        );
    }

    if (isError) {
        // The server's own sentence, not a house phrase over it: a refusal
        // names its cause, and this tab has no retry to offer beyond reopening.
        return (
            <EmptyState
                title="Журнал не завантажився"
                description={error instanceof Error ? error.message : "Немає зв'язку із сервером."}
            />
        );
    }

    if (rows.length === 0 && cut) {
        return (
            <>
                {dayBar}
                <p className="py-6 text-center text-sm text-ink-muted">
                    За {formatFullDate(cut)} записів у журналі немає.
                </p>
            </>
        );
    }

    if (rows.length === 0) {
        // Kept for all time since «Ш-1» (owner, 16.10.2026): the nightly
        // pass that forgot this tab at sixty days is gone, and so is the
        // window a director could move. An empty tab therefore means nothing
        // has been recorded about this person yet, never that it aged out.
        return (
            <EmptyState
                title="Журнал порожній"
                description="Тут з'являється все, що робили з цією людиною: реєстрація, посада, права, оплати, зміни явки. Записи зберігаються назавжди."
            />
        );
    }

    return (
        <>
            {dayBar}
            <div className="flex flex-col gap-2">
                {rows.map((row, index) => (
                    <div
                        // No id in the payload: the two tables number their rows
                        // separately, so the position in the server's merged order
                        // is the only key that is unique across both. The list is
                        // never reordered or edited in place, so it is a stable one.
                        key={`${row.kind}-${index}`}
                        className="rounded-md border-l-4 border-accent/60 bg-canvas px-4 py-2.5"
                    >
                        <div className="flex items-center justify-between gap-2">
                            <span className="flex min-w-0 flex-wrap items-center gap-2">
                                <Badge size="sm">{label(row)}</Badge>
                                {row.kind === 'attendance' && row.work_date && (
                                    <span className="text-xs text-ink-subtle">
                                        за {formatFullDate(row.work_date)}
                                    </span>
                                )}
                            </span>
                            <span className="shrink-0 text-xs font-semibold text-ink-muted">
                                {formatHistoryStamp(row.created_at)}
                            </span>
                        </div>
                        <p className="mt-1 text-sm text-ink-muted">{row.details}</p>
                        <p className="mt-0.5 text-xs text-ink-subtle">
                            Хто: {shortenName(row.actor_name)}
                        </p>
                    </div>
                ))}
            </div>
        </>
    );
}
