import { useMemo, useState } from 'react';
import { FileSpreadsheet, ShieldCheck, User } from 'lucide-react';
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { directorApi, type ActionLog, type ActionLogPeriod } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { actionLogsQuery } from '@/features/panel/queries/director';
import { Button, Card, EmptyState, Input, Pagination } from '@/components/ui';
import { todayKyivISO } from '@/lib/date';
import { serialNeedle } from '@/lib/serial';

/**
 * «Журнал дій» — who did what, and when.
 *
 * It showed the last fifty entries and nothing else: no way to look past one
 * busy morning, and no way to find a single action inside it. The owner,
 * 21.08.2026: «нужно хранить 500 и сделать типо вкладки внутри журнала».
 *
 * The server now sends five hundred rows and an ISO timestamp beside the short
 * «21.08 14:31». Everything below — the chips and the search — is client-side
 * on purpose: five hundred rows filter faster in a browser than a round trip
 * takes, and a query per keystroke would hit a table that only ever grows.
 *
 * Paging is client-side for the same reason, and it is paging rather than a
 * longer scroll because a hundred and thirty-nine cards in one column is a
 * column nobody reaches the bottom of. The owner, 21.08.2026:
 * «сделать, чтобы это всё помещалось на одну страницу, а снизу вкладки 1, 2, 3 и стрелочки».
 */

type TabId = 'all' | 'people' | 'attendance' | 'production';

/** The filter chips, in the order they are drawn. */
const CHIPS: readonly TabId[] = ['all', 'people', 'attendance', 'production'];

/**
 * Which `action_type` values belong under which chip.
 *
 * The grouping is the owner's, from the same message. Anything NOT listed here
 * stays visible under «Усі» and appears in no other tab — a new kind of action
 * must not silently vanish because nobody remembered to add it to a list.
 */
const TAB_ACTIONS: Record<Exclude<TabId, 'all'>, readonly string[]> = {
    // «Розподіл» is the personnel board («И-6»): who stands where is about people.
    people: [
        'Реєстрація',
        'Видалення',
        'Архів',
        'Ролі',
        'Доступ',
        'Паролі',
        'Стелс',
        'Профіль',
        'Розподіл',
    ],
    attendance: ['Явка', 'Табель'],
    production: [
        'Якість',
        'Батареї',
        'Посади',
        'Склад',
        'Створення',
        'Редагування',
        'Зміна',
        'Виробництво',
        'Інструкції',
    ],
};

const TAB_LABELS: Record<TabId, string> = {
    all: 'Усі',
    people: 'Люди',
    attendance: 'Явка',
    production: 'Виробництво',
};

/**
 * «И-5b»: the shared accesses and the leavers' checklists. Filed under «Люди»
 * only for `manage_accesses` — the server sends nobody else these lines
 * (`director_journal.visible_to`), and a tab must not name a kind of line its
 * reader can never have.
 */
const ACCESS_ACTION = 'Доступи';

const actionsOf = (tab: Exclude<TabId, 'all'>, canManageAccesses: boolean): readonly string[] =>
    tab === 'people' && canManageAccesses
        ? [...TAB_ACTIONS.people, ACCESS_ACTION]
        : TAB_ACTIONS[tab];

const inTab = (log: ActionLog, tab: TabId, canManageAccesses: boolean) =>
    tab === 'all' || actionsOf(tab, canManageAccesses).includes(log.action);

/**
 * Every field one line can be found by, lowercased and joined.
 *
 * The full ISO stamp is in there beside the short one, which is what makes
 * «2026-08» and «14:31» both work as searches — the owner asked to search by
 * name, by date, by time and by action, and those are four fields, not four
 * search modes.
 */
const haystack = (log: ActionLog) =>
    [log.admin, log.desc, log.action, log.time, log.at ?? ''].join(' ').toLowerCase();

/** Cards per page. Twenty fills a laptop screen without a second scroll. */
const PAGE_SIZE = 20;

/** «1 240» — the way the period's count is read aloud. */
const whole = (n: number): string => n.toLocaleString('uk-UA');

/** A period the list is showing; an empty end is left open. */
interface Period {
    from: string;
    to: string;
}

/** One shape for both answers: the no-period list has no count of its own. */
interface JournalPage {
    rows: ActionLog[];
    total: number | null;
}

const asPage = (answer: ActionLog[] | ActionLogPeriod): JournalPage =>
    Array.isArray(answer) ? { rows: answer, total: null } : answer;

/**
 * Read-only, for everybody who reaches it («Р-9», owner 20.09.2026).
 *
 * There was a bin on every row, drawn for `delete_action_logs` holders. The
 * owner's instruction is that no line leaves the journal, so the button, the
 * route behind it and the service function are gone. What still shortens the
 * journal is the monthly pass over rows the database itself marks cosmetic —
 * a replaced photograph, a corrected telephone number — and that is a window,
 * not a choice about a particular line.
 */
interface AuditTabProps {
    /** `manage_accesses`, from the viewer's permissions (view-as reads the viewed person's). */
    canManageAccesses?: boolean;
}

export default function AuditTab({ canManageAccesses = false }: AuditTabProps = {}) {
    const [tab, setTab] = useState<TabId>('all');
    const [query, setQuery] = useState('');
    const [page, setPage] = useState(1);
    // «Ж-7» (23.10.2026): the owner asked to pick the days the journal shows
    // and to take them away as Excel. The two fields are a draft until
    // «Застосувати»; null is the journal as it always opened, the newest 500,
    // which the overview's «Останні зміни» shares under the same key.
    const [dateFrom, setDateFrom] = useState('');
    const [dateTo, setDateTo] = useState('');
    const [period, setPeriod] = useState<Period | null>(null);
    const queryClient = useQueryClient();
    const today = todayKyivISO();

    // Without a period: the read the panel prefetches as the tab is
    // approached (`actionLogsQuery`), the same key and function.
    const journal = useQuery({
        ...(period
            ? {
                  queryKey: directorKeys.actionLogs(period.from, period.to),
                  queryFn: (): Promise<ActionLog[] | ActionLogPeriod> =>
                      directorApi.getActionLogsForPeriod(period.from, period.to),
              }
            : actionLogsQuery()),
        select: asPage,
        // «Р-27i»: another period keeps the lines of the last one on screen,
        // dimmed, until its own land — never «Журнал порожній» for a second.
        placeholderData: keepPreviousData,
    });
    const stale = journal.isPlaceholderData;
    const logs = useMemo(() => journal.data?.rows ?? [], [journal.data]);
    const total = journal.data?.total ?? null;

    // A read, not a write: nothing is queued for replay and nothing says
    // «готово» — the browser's own download is the result, and a refusal
    // (413 past the row cap, 403 under view-as) is said under the button.
    // The file is the APPLIED period, the one the list shows — never the two
    // fields, which are a draft until «Застосувати».
    const download = useMutation({
        mutationFn: (shown: Period) => directorApi.downloadActionLogs(shown.from, shown.to),
    });

    const badPeriod = dateFrom !== '' && dateTo !== '' && dateFrom > dateTo;
    const applied = period ?? { from: '', to: '' };
    const drafted = dateFrom !== applied.from || dateTo !== applied.to;
    // A file needs both days; then the fields must be what the list shows.
    const excelReason =
        dateFrom === '' || dateTo === ''
            ? 'Оберіть період'
            : badPeriod
              ? 'Початок періоду пізніше за кінець — виправте одну з дат.'
              : drafted
                ? 'Натисніть «Застосувати»'
                : null;

    const editFrom = (value: string) => {
        setDateFrom(value);
        download.reset();
    };
    const editTo = (value: string) => {
        setDateTo(value);
        download.reset();
    };
    const apply = () => {
        setPeriod(dateFrom === '' && dateTo === '' ? null : { from: dateFrom, to: dateTo });
        setPage(1);
    };
    // «Весь час»: to today, from the journal's first line. The first line is
    // not in a page of the newest 500, so the server says it (`first_at`);
    // once it is in, the period closes on that day, so «Excel за період»
    // takes exactly what the list shows.
    const showAllTime = async () => {
        const all = { from: '', to: today };
        editFrom('');
        editTo(today);
        setPeriod(all);
        setPage(1);
        try {
            const answer = await queryClient.fetchQuery({
                queryKey: directorKeys.actionLogs(all.from, all.to),
                queryFn: () => directorApi.getActionLogsForPeriod(all.from, all.to),
            });
            const first = answer.firstAt ? answer.firstAt.slice(0, 10) : today;
            // The same lines: nothing in the journal is older than its first.
            queryClient.setQueryData(directorKeys.actionLogs(first, today), answer);
            editFrom(first);
            setPeriod({ from: first, to: today });
        } catch {
            // The list's own query failed the same way and says why below.
        }
    };

    // Searched first, so the counts on the chips describe what the search found
    // rather than what the journal holds. A count reading 12 on a chip
    // showing nothing is worse than no badge at all.
    const found = useMemo(() => {
        // «З-12»: the journal keeps the ten digits («Скан 0000002808 …»), and a
        // person searches by the short number off the label — «№ 2808» is
        // padded to them; a bare «2808» already sits inside the ten digits.
        const needle = (serialNeedle(query) ?? query.trim()).toLowerCase();
        if (!needle) return logs;
        return logs.filter((log) => haystack(log).includes(needle));
    }, [logs, query]);

    const counts = useMemo(() => {
        const result: Record<TabId, number> = {
            all: found.length,
            people: 0,
            attendance: 0,
            production: 0,
        };
        for (const log of found) {
            for (const id of ['people', 'attendance', 'production'] as const) {
                if (actionsOf(id, canManageAccesses).includes(log.action)) result[id] += 1;
            }
        }
        return result;
    }, [found, canManageAccesses]);

    const visible = useMemo(
        () => found.filter((log) => inTab(log, tab, canManageAccesses)),
        [found, tab, canManageAccesses],
    );

    const pageCount = Math.max(1, Math.ceil(visible.length / PAGE_SIZE));
    // Clamped rather than reset: the two things that shrink the list under your
    // feet — a tab and a search — already send you back to the first page. This
    // is for the third one, a refetch that lands while you are on page seven of
    // seven, and it must not fight the state it is reading.
    const current = Math.min(page, pageCount);
    const from = (current - 1) * PAGE_SIZE;
    const rows = visible.slice(from, from + PAGE_SIZE);

    return (
        <Card padding="md" className="mx-auto max-w-[800px]">
            <h2 className="mb-4 flex flex-wrap items-center gap-2 border-b border-line pb-2.5 text-lg font-semibold text-ink">
                <ShieldCheck size={20} aria-hidden="true" className="shrink-0 text-ink-muted" />
                <span className="min-w-0">Журнал дій</span>
                <span className="rounded-full bg-surface-raised px-2 py-0.5 text-sm font-semibold text-ink-muted">
                    {/* While a search is running the bare total is a lie about
                        what is on the screen, and the total alone is the thing
                        you want back when you clear the box. */}
                    {query.trim() ? `${found.length} з ${logs.length}` : logs.length}
                </span>
            </h2>

            <fieldset className="m-0 mb-4 flex min-w-0 flex-col gap-2 border-0 p-0">
                <legend className="mb-2 overline">Період</legend>
                <div className="flex flex-wrap items-center gap-2">
                    <div className="flex items-center gap-2 whitespace-nowrap">
                        <span className="text-sm text-ink-muted">від</span>
                        <div className="w-40">
                            <Input
                                type="date"
                                inputSize="sm"
                                aria-label="Період від"
                                value={dateFrom}
                                max={dateTo || today}
                                onChange={(e) => editFrom(e.target.value)}
                            />
                        </div>
                    </div>
                    <div className="flex items-center gap-2 whitespace-nowrap">
                        <span className="text-sm text-ink-muted">до</span>
                        <div className="w-40">
                            <Input
                                type="date"
                                inputSize="sm"
                                aria-label="Період до"
                                value={dateTo}
                                min={dateFrom || undefined}
                                max={today}
                                onChange={(e) => editTo(e.target.value)}
                            />
                        </div>
                    </div>
                    <Button variant="secondary" size="sm" disabled={badPeriod} onClick={apply}>
                        Застосувати
                    </Button>
                    <Button variant="ghost" size="sm" onClick={() => void showAllTime()}>
                        Весь час
                    </Button>
                    <Button
                        variant="secondary"
                        size="sm"
                        className="sm:ml-auto"
                        isLoading={download.isPending}
                        disabled={excelReason !== null}
                        aria-describedby={excelReason ? 'audit-excel-reason' : undefined}
                        onClick={() => period && download.mutate(period)}
                    >
                        <FileSpreadsheet size={16} aria-hidden="true" />
                        Excel за період
                    </Button>
                </div>
                {excelReason && (
                    <p id="audit-excel-reason" className="m-0 text-sm text-ink-muted">
                        {excelReason}
                    </p>
                )}
                {download.isError && (
                    <p role="alert" className="m-0 text-sm text-danger">
                        {download.error.message}
                    </p>
                )}
                {journal.isError && (
                    <p role="alert" className="m-0 text-sm text-danger">
                        {journal.error.message}
                    </p>
                )}
                {total !== null && (
                    <p className="m-0 text-sm text-ink-muted">
                        Показано {whole(logs.length)} з {whole(total)} за період
                        {total > logs.length && ' — звузьте період або завантажте Excel'}
                    </p>
                )}
            </fieldset>

            {/* The field's label sits flush with «Період» above it, not indented
                to the text inside the box. */}
            <div className="mb-4 flex flex-col gap-3 [&_label]:pl-0">
                <Input
                    label="Пошук"
                    placeholder="Ім’я, дія, дата або час"
                    value={query}
                    onChange={(e) => {
                        setQuery(e.target.value);
                        setPage(1);
                    }}
                    type="search"
                    autoComplete="off"
                />
                {/* «Р-27d» 3d-4 (R1): the four groups are filters of ONE list,
                    not a third row of tabs under «Безпека › Журнал». They wrap
                    rather than scroll, as every chip row does. */}
                <div role="group" aria-label="Які дії показати" className="flex flex-wrap gap-2">
                    {CHIPS.map((id) => {
                        const on = id === tab;
                        return (
                            <button
                                key={id}
                                type="button"
                                aria-pressed={on}
                                onClick={() => {
                                    setTab(id);
                                    setPage(1);
                                }}
                                className={`inline-flex min-h-11 shrink-0 items-center gap-2 whitespace-nowrap rounded-sm px-3 text-sm font-semibold transition-colors duration-100 sm:min-h-9 ${
                                    on
                                        ? 'bg-accent/10 text-accent-text ring-1 ring-accent ring-inset'
                                        : 'text-ink-muted ring-1 ring-line ring-inset hover:bg-surface-hover hover:text-ink'
                                }`}
                            >
                                <span>{TAB_LABELS[id]}</span>
                                <span className="tnum font-normal">{counts[id]}</span>
                            </button>
                        );
                    })}
                </div>
            </div>

            <div className={stale ? 'is-stale' : undefined} aria-busy={stale || undefined}>
                {visible.length === 0 ? (
                    <EmptyState
                        icon={<ShieldCheck size={20} aria-hidden="true" />}
                        title={query.trim() ? 'Нічого не знайдено' : 'Журнал порожній'}
                        description={
                            query.trim() ? 'Спробуйте інше слово, дату або час.' : undefined
                        }
                    />
                ) : (
                    <>
                        {visible.length > PAGE_SIZE && (
                            <p className="mb-2 text-xs font-semibold text-ink-muted">
                                Показано {from + 1}–{from + rows.length} з {visible.length}
                            </p>
                        )}
                        {/* «Р-27f»: plain rows under one divider, as every other
                            list; a deletion says so in its words, in danger. */}
                        <ul className="m-0 flex list-none flex-col p-0">
                            {rows.map((log) => (
                                <li
                                    key={log.id}
                                    className="border-t border-line py-3 first:border-t-0 first:pt-0"
                                >
                                    <div className="mb-1 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                                        <span className="text-ink inline-flex min-w-0 items-center gap-1.5 font-semibold">
                                            <User
                                                size={14}
                                                aria-hidden="true"
                                                className="shrink-0"
                                            />
                                            <span className="truncate">{log.admin}</span>
                                        </span>
                                        <span className="shrink-0 text-[13px] text-ink-muted">
                                            <span
                                                className={
                                                    log.action === 'Видалення'
                                                        ? 'font-semibold text-danger'
                                                        : undefined
                                                }
                                            >
                                                {log.action}
                                            </span>{' '}
                                            · {log.time}
                                        </span>
                                    </div>
                                    <div className="text-ink-muted text-sm leading-relaxed">
                                        {log.desc}
                                    </div>
                                </li>
                            ))}
                        </ul>
                        <Pagination
                            page={current}
                            pageCount={pageCount}
                            onChange={setPage}
                            className="mt-4"
                        />
                    </>
                )}
            </div>
        </Card>
    );
}
