import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { History } from 'lucide-react';

import { directorApi } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Badge, Button, Card, CardHeader, EmptyState } from '@/components/ui';
import { usePersistentState } from '@/hooks/usePersistentState';

/** How many lines the card shows. «Журнал» is where the rest lives. */
const SHOWN = 8;

/**
 * «Що змінилося» — the panel says what it looks like now, this says what moved.
 *
 * Everything on «Огляд» is the present tense: who is on shift, how many were
 * built, who is on the floor. Nothing on it answered the question a director
 * actually opens the panel with after a few hours away — what happened while I
 * was not looking. Who pulled a shift back, whose attendance somebody
 * overwrote, which battery was retired: all of it was recorded, and all of it
 * could be found only by opening «Журнал» and reading (C-14).
 *
 * No new table and no new route. The rows are the `AdminActionLog` the journal
 * already draws, under the same query key, so opening one warms the other.
 *
 * What makes it a feed rather than a short journal is the watermark: the id of
 * the last entry the viewer said they had seen, kept per browser. Everything
 * above it is marked, counted, and stays marked until «Переглянуто» is pressed
 * — a glance at the screen is not an acknowledgement, and clearing the mark on
 * render would make the card useless to somebody who walked past it.
 */
export default function ChangeFeed() {
    // Per browser, not per account: it records that THIS screen has been read,
    // which is exactly the question a director asks of the machine in front of
    // them. A second machine keeps its own answer, and that is correct.
    const [seenId, setSeenId] = usePersistentState<number>('director_seen_log_id', 0);

    const { data: logs = [] } = useQuery({
        queryKey: directorKeys.actionLogs(),
        queryFn: () => directorApi.getActionLogs(),
    });

    // Highest id, not the first row's: the journal is ordered by timestamp, and
    // the watermark has to cover everything on the page whatever order it is in.
    const newestId = useMemo(() => logs.reduce((top, log) => Math.max(top, log.id), 0), [logs]);
    const newCount = useMemo(() => logs.filter((log) => log.id > seenId).length, [logs, seenId]);

    return (
        <Card padding="md">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <History size={16} aria-hidden="true" />
                        Що змінилося
                        {newCount > 0 && (
                            <Badge tone="accent" size="sm">
                                {newCount} нових
                            </Badge>
                        )}
                    </span>
                }
                subtitle="Дії в панелі — відкликані зміни, перезаписана явка, зміни у довідниках"
                action={
                    newCount > 0 && (
                        <Button variant="secondary" size="sm" onClick={() => setSeenId(newestId)}>
                            Переглянуто
                        </Button>
                    )
                }
            />

            {logs.length === 0 ? (
                <EmptyState
                    title="Поки без змін"
                    description="Тут з’являтиметься все, що роблять у панелі: хто відкликав зміну, кому перезаписали явку, яку батарею вивели з ужитку."
                />
            ) : (
                <ul className="flex flex-col gap-2">
                    {logs.slice(0, SHOWN).map((log) => {
                        const isNew = log.id > seenId;
                        return (
                            <li
                                key={log.id}
                                className={`flex items-start gap-3 rounded-lg border px-3 py-2 ${
                                    isNew
                                        ? 'border-accent/40 bg-accent/10'
                                        : 'border-line bg-canvas'
                                }`}
                            >
                                {/* The dot is decoration; «Нове» below is what
                                    carries the same thing in words, because a
                                    state told only in colour is a state some
                                    people on this floor cannot read. */}
                                <span
                                    aria-hidden="true"
                                    className={`mt-2 h-2 w-2 shrink-0 rounded-full ${
                                        isNew ? 'bg-accent' : 'bg-line-strong'
                                    }`}
                                />
                                <span className="flex min-w-0 flex-1 flex-col">
                                    <span className="text-sm leading-snug text-ink">
                                        {log.desc}
                                    </span>
                                    <span className="text-xs text-ink-muted">
                                        {log.admin} · {log.time}
                                        {isNew && (
                                            <span className="ml-1.5 font-semibold text-accent-text">
                                                Нове
                                            </span>
                                        )}
                                    </span>
                                </span>
                            </li>
                        );
                    })}
                </ul>
            )}
        </Card>
    );
}
