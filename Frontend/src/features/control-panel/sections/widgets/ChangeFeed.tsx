import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { History } from 'lucide-react';

import { directorApi, type ActionLog } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Badge, Button, Card, CardHeader, Modal, Pagination } from '@/components/ui';
import { usePersistentState } from '@/hooks/usePersistentState';

/** How many lines the card shows. The modal below shows the rest. */
const SHOWN = 3;

/** Rows per page inside «Показати всі». */
const PAGE_SIZE = 5;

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
 *
 * **It draws nothing when there is nothing new** (the owner, 27.08.2026). It
 * was eight rows, always on screen, directly under the live shifts — so on the
 * ordinary morning when nothing had happened since yesterday it was a hundred
 * pixels of yesterday's news between the director and the roster. A card whose
 * whole subject is «what changed» has no content when nothing did, and an
 * empty state saying so is the same hundred pixels with fewer words in them.
 */
export default function ChangeFeed({ goToJournal }: { goToJournal?: (() => void) | undefined }) {
    // Per browser, not per account: it records that THIS screen has been read,
    // which is exactly the question a director asks of the machine in front of
    // them. A second machine keeps its own answer, and that is correct.
    const [seenId, setSeenId] = usePersistentState<number>('director_seen_log_id', 0);
    const [showAll, setShowAll] = useState(false);
    const [page, setPage] = useState(1);

    const { data: logs = [] } = useQuery({
        queryKey: directorKeys.actionLogs(),
        queryFn: () => directorApi.getActionLogs(),
    });

    // Highest id, not the first row's: the journal is ordered by timestamp, and
    // the watermark has to cover everything on the page whatever order it is in.
    const newestId = useMemo(() => logs.reduce((top, log) => Math.max(top, log.id), 0), [logs]);
    const fresh = useMemo(() => logs.filter((log) => log.id > seenId), [logs, seenId]);

    if (fresh.length === 0) return null;

    const pageCount = Math.max(1, Math.ceil(fresh.length / PAGE_SIZE));
    // Clamped rather than reset: «Переглянуто» closes the card outright, but a
    // refetch landing while page four is open must not leave the modal empty.
    const current = Math.min(page, pageCount);
    const from = (current - 1) * PAGE_SIZE;

    const markSeen = () => {
        setSeenId(newestId);
        setShowAll(false);
    };

    return (
        <Card padding="md">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <History size={16} aria-hidden="true" />
                        Що змінилося
                        <Badge tone="accent" size="sm">
                            {fresh.length} нових
                        </Badge>
                    </span>
                }
                subtitle="Дії в панелі — відкликані зміни, перезаписана явка, зміни у довідниках"
                action={
                    <Button variant="secondary" size="sm" onClick={markSeen}>
                        Переглянуто
                    </Button>
                }
            />

            <ul className="flex flex-col gap-2">
                {fresh.slice(0, SHOWN).map((log) => (
                    <FeedRow key={log.id} log={log} />
                ))}
            </ul>

            {/* Only when there is something the three lines above do not show.
                A button that opens a window listing the same three rows is a
                button that teaches people not to press it. */}
            {fresh.length > SHOWN && (
                <Button
                    variant="ghost"
                    size="sm"
                    className="mt-2 self-start"
                    onClick={() => {
                        setPage(1);
                        setShowAll(true);
                    }}
                >
                    Показати всі ({fresh.length})
                </Button>
            )}

            {showAll && (
                <Modal
                    isOpen
                    onClose={() => setShowAll(false)}
                    title="Що змінилося"
                    description={`${fresh.length} нових записів. Старіше — у журналі`}
                    size="md"
                    footer={
                        <>
                            {goToJournal && (
                                <Button
                                    variant="secondary"
                                    size="lg"
                                    className="flex-1"
                                    onClick={() => {
                                        setShowAll(false);
                                        goToJournal();
                                    }}
                                >
                                    Перейти в журнал
                                </Button>
                            )}
                            <Button
                                variant="primary"
                                size="lg"
                                className="flex-1"
                                onClick={markSeen}
                            >
                                Переглянуто
                            </Button>
                        </>
                    }
                >
                    {/* Only the new ones, which is what the card counts and
                        what «всі» means on it. Everything older is a different
                        question and has a screen of its own — the button in the
                        footer goes there rather than this window quietly
                        becoming a second, worse journal. */}
                    <ul className="flex flex-col gap-2">
                        {fresh.slice(from, from + PAGE_SIZE).map((log) => (
                            <FeedRow key={log.id} log={log} />
                        ))}
                    </ul>
                    <Pagination
                        page={current}
                        pageCount={pageCount}
                        onChange={setPage}
                        className="mt-4"
                    />
                </Modal>
            )}
        </Card>
    );
}

/** One line, in the card and in the modal — the same row, so they cannot drift. */
function FeedRow({ log }: { log: ActionLog }) {
    return (
        <li className="flex items-start gap-3 rounded-lg border border-accent/40 bg-accent/10 px-3 py-2">
            {/* The dot is decoration; «Нове» below is what carries the same
                thing in words, because a state told only in colour is a state
                some people on this floor cannot read. */}
            <span aria-hidden="true" className="mt-2 h-2 w-2 shrink-0 rounded-full bg-accent" />
            <span className="flex min-w-0 flex-1 flex-col">
                <span className="text-sm leading-snug text-ink">{log.desc}</span>
                <span className="text-xs text-ink-muted">
                    {log.admin} · {log.time}
                    <span className="ml-1.5 font-semibold text-accent-text">Нове</span>
                </span>
            </span>
        </li>
    );
}
