import { useState } from 'react';
import { keepPreviousData, useInfiniteQuery } from '@tanstack/react-query';

import { adminApi, type PeopleJournalRow } from '@/api/admin.api';
import { staffKeys } from '@/api/queryKeys';
import { Badge, Button, Card, DateField, EmptyState, Input, Skeleton } from '@/components/ui';
import { useIdleValue } from '@/hooks/useIdleValue';
import { daysBeforeISO, formatFullDate, todayKyivISO } from '@/lib/date';

/** The server's default period, drawn in the two fields before anybody edits them. */
const DEFAULT_DAYS = 30;
/** How long the name field waits after the last key before it asks. */
const SEARCH_DELAY_MS = 300;

const OTHER = 'Інше';

/**
 * The words of each kind, as the chips and the lines say them. A code the
 * server sends before this file hears of it reads «Інше» rather than an
 * English token on the HR officer's screen.
 */
const KIND_WORDS: Record<string, string> = {
    registration: 'Додано',
    profile: 'Дані',
    post: 'Посада',
    archive: 'Архів',
    payout: 'Виплати',
    access: 'Доступи',
    rights: 'Права',
    other: OTHER,
};

/**
 * The chips, in the order the design names them («Ж-14»): «Усі», then the
 * four every reader has, then «Виплати» and «Доступи» for their holders. A
 * chip is drawn only for a kind the server says this reader receives, so a
 * chip never opens a refusal; «Інше» and «Права» stay inside «Усі».
 */
const CHIPS = ['registration', 'profile', 'post', 'archive', 'payout', 'access'] as const;

const kindWord = (kind: string) => KIND_WORDS[kind] ?? OTHER;

/** «18.12.2026, 14:05»: the year too, since a period may span two of them. */
function stamp(iso: string): string {
    const at = new Date(iso);
    if (Number.isNaN(at.getTime())) return '';
    return at.toLocaleString('uk-UA', {
        day: '2-digit',
        month: '2-digit',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
    });
}

const periodWords = (from: string, to: string) =>
    from === to ? formatFullDate(from) : `${formatFullDate(from)} - ${formatFullDate(to)}`;

interface PeopleJournalProps {
    /** The one card (R4): the drawer, or the page for a reader the server reads no cards for. */
    onOpenPerson: (workerId: number) => void;
}

/**
 * «Люди › Журнал» («Ж-14», P-239): what was done with people across the
 * plant, newest first: who was added, whose data, post or archive changed,
 * and the payouts and accesses for whoever holds those rights.
 *
 * Read from `GET /admin/people-journal`, 200 lines a page on the server's
 * cursor. The server decides which kinds this reader receives (`kinds`), and
 * the screen draws only those chips; a refusal arrives in the server's words.
 * It opens for a reader without the panel's door: the plant's HR officer
 * holds `view_people_logs` and `view_all_logs`, nothing more.
 */
export default function PeopleJournal({ onOpenPerson }: PeopleJournalProps) {
    const today = todayKyivISO();
    const [from, setFrom] = useState(() => daysBeforeISO(today, DEFAULT_DAYS - 1));
    const [to, setTo] = useState(today);
    const [kind, setKind] = useState<string | null>(null);
    const [name, setName] = useState('');
    const actor = useIdleValue(name, SEARCH_DELAY_MS).trim();

    const badPeriod = from !== '' && to !== '' && from > to;
    const ready = from !== '' && to !== '' && !badPeriod;
    const query = { from, to, kind, actor };

    const journal = useInfiniteQuery({
        queryKey: staffKeys.peopleJournal(from, to, kind, actor),
        queryFn: ({ pageParam }) => adminApi.getPeopleJournal(query, pageParam),
        initialPageParam: null as string | null,
        getNextPageParam: (last) => last.next,
        placeholderData: keepPreviousData,
        enabled: ready,
    });

    const first = journal.data?.pages[0];
    const rows = journal.data?.pages.flatMap((page) => page.data) ?? [];
    const kinds = first?.kinds ?? [];
    const chips = CHIPS.filter((code) => kinds.includes(code));
    const filtered = kind !== null || actor !== '';
    const shownPeriod = first ? periodWords(first.from, first.to) : periodWords(from, to);

    return (
        <Card padding="md" className="mx-auto max-w-[960px]">
            <h2 className="mb-4 border-b border-line pb-2.5 text-lg font-semibold text-ink">
                Журнал дій з людьми
            </h2>

            <fieldset className="m-0 mb-4 flex min-w-0 flex-col gap-2 border-0 p-0">
                <legend className="mb-2 overline">Період</legend>
                <div className="flex flex-wrap items-center gap-2">
                    <div className="flex items-center gap-2 whitespace-nowrap">
                        <span className="text-sm text-ink-muted">від</span>
                        <div className="w-40">
                            <DateField
                                inputSize="sm"
                                aria-label="Період від"
                                value={from}
                                max={to || today}
                                onChange={(iso) => setFrom(iso ?? '')}
                            />
                        </div>
                    </div>
                    <div className="flex items-center gap-2 whitespace-nowrap">
                        <span className="text-sm text-ink-muted">до</span>
                        <div className="w-40">
                            <DateField
                                inputSize="sm"
                                aria-label="Період до"
                                value={to}
                                min={from || undefined}
                                max={today}
                                onChange={(iso) => setTo(iso ?? '')}
                            />
                        </div>
                    </div>
                </div>
                {badPeriod && (
                    <p role="alert" className="m-0 text-sm text-danger">
                        Дата «від» пізніша за дату «до» - виправте одну з них.
                    </p>
                )}
            </fieldset>

            {/* The field's label sits flush with «Період» above it. */}
            <div className="mb-4 flex flex-col gap-3 [&_label]:pl-0">
                <Input
                    label="Хто зробив"
                    placeholder="Прізвище або ім’я"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    type="search"
                    autoComplete="off"
                />
                {chips.length > 0 && (
                    <div
                        role="group"
                        aria-label="Які дії показати"
                        className="flex flex-wrap gap-2"
                    >
                        {[null, ...chips].map((code) => {
                            const on = code === kind;
                            return (
                                <button
                                    key={code ?? 'all'}
                                    type="button"
                                    aria-pressed={on}
                                    onClick={() => setKind(code)}
                                    className={`inline-flex min-h-11 shrink-0 items-center whitespace-nowrap rounded-sm px-3 text-sm font-semibold transition-colors duration-100 sm:min-h-9 ${
                                        on
                                            ? 'bg-accent/10 text-accent-text ring-1 ring-accent ring-inset'
                                            : 'text-ink-muted ring-1 ring-line ring-inset hover:bg-surface-hover hover:text-ink'
                                    }`}
                                >
                                    {code === null ? 'Усі' : kindWord(code)}
                                </button>
                            );
                        })}
                    </div>
                )}
            </div>

            {journal.isError ? (
                // The server's own sentence: a period too long, a kind this
                // reader does not hold, a refusal, each names its cause.
                <p role="alert" className="m-0 text-sm text-danger">
                    {journal.error.message}
                </p>
            ) : !ready ? null : journal.isPending ? (
                <Skeleton className="h-40 w-full" />
            ) : rows.length === 0 ? (
                <EmptyState
                    title={
                        filtered
                            ? 'За цей період таких записів немає'
                            : 'За цей період дій з людьми не було'
                    }
                    description={`Період: ${shownPeriod}.`}
                />
            ) : (
                <div
                    className={journal.isPlaceholderData ? 'is-stale' : undefined}
                    aria-busy={journal.isPlaceholderData || undefined}
                >
                    <p className="mb-2 text-xs font-semibold text-ink-muted">
                        Період: {shownPeriod}. Показано записів: {rows.length}
                        {journal.hasNextPage ? ', є ще' : ''}.
                    </p>
                    <ul className="m-0 flex list-none flex-col p-0">
                        {rows.map((row) => (
                            <JournalLine key={row.id} row={row} onOpenPerson={onOpenPerson} />
                        ))}
                    </ul>
                    {journal.hasNextPage && (
                        <div className="mt-3">
                            <Button
                                variant="secondary"
                                size="sm"
                                isLoading={journal.isFetchingNextPage}
                                onClick={() => void journal.fetchNextPage()}
                            >
                                Показати ще
                            </Button>
                        </div>
                    )}
                </div>
            )}
        </Card>
    );
}

/** One line: time, what kind, who did it, about whom (the card), and what. */
function JournalLine({
    row,
    onOpenPerson,
}: {
    row: PeopleJournalRow;
    onOpenPerson: (workerId: number) => void;
}) {
    const id = row.worker_id;
    return (
        <li className="border-t border-line py-3 first:border-t-0 first:pt-0">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span className="tnum text-xs font-semibold text-ink-muted">{stamp(row.at)}</span>
                <Badge size="sm">{kindWord(row.kind)}</Badge>
                <span className="text-sm text-ink">
                    {id !== null && row.worker_name !== null ? (
                        <button
                            type="button"
                            className="font-semibold text-accent-text underline-offset-2 hover:underline"
                            onClick={() => onOpenPerson(id)}
                        >
                            {row.worker_name}
                        </button>
                    ) : (
                        <span className="text-ink-muted">Картку видалено</span>
                    )}
                    {row.worker_archived && <span className="text-ink-muted"> (в архіві)</span>}
                </span>
            </div>
            <p className="mt-1 text-sm text-ink-muted">{row.details}</p>
            <p className="mt-0.5 text-xs text-ink-subtle">Хто: {row.actor}</p>
        </li>
    );
}
