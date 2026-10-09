import { useMemo, useState } from 'react';
import { ShieldCheck, User } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';

import { directorApi, type ActionLog } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Card, EmptyState, Input, Pagination, TabPanel, Tabs } from '@/components/ui';

/**
 * «Журнал дій» — who did what, and when.
 *
 * It showed the last fifty entries and nothing else: no way to look past one
 * busy morning, and no way to find a single action inside it. The owner,
 * 21.08.2026: «нужно хранить 500 и сделать типо вкладки внутри журнала».
 *
 * The server now sends five hundred rows and an ISO timestamp beside the short
 * «21.08 14:31». Everything below — the tabs and the search — is client-side
 * on purpose: five hundred rows filter faster in a browser than a round trip
 * takes, and a query per keystroke would hit a table that only ever grows.
 *
 * Paging is client-side for the same reason, and it is paging rather than a
 * longer scroll because a hundred and thirty-nine cards in one column is a
 * column nobody reaches the bottom of. The owner, 21.08.2026:
 * «сделать, чтобы это всё помещалось на одну страницу, а снизу вкладки 1, 2, 3 и стрелочки».
 */

type TabId = 'all' | 'people' | 'attendance' | 'production';

/**
 * Which `action_type` values belong under which tab.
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

const inTab = (log: ActionLog, tab: TabId) =>
    tab === 'all' || TAB_ACTIONS[tab].includes(log.action);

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
export default function AuditTab() {
    const [tab, setTab] = useState<TabId>('all');
    const [query, setQuery] = useState('');
    const [page, setPage] = useState(1);

    const { data: logs = [] } = useQuery({
        queryKey: directorKeys.actionLogs(),
        queryFn: () => directorApi.getActionLogs(),
    });

    // Searched first, so the counts on the tabs describe what the search found
    // rather than what the journal holds. A badge reading 12 beside a tab
    // showing nothing is worse than no badge at all.
    const found = useMemo(() => {
        const needle = query.trim().toLowerCase();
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
                if (TAB_ACTIONS[id].includes(log.action)) result[id] += 1;
            }
        }
        return result;
    }, [found]);

    const visible = useMemo(() => found.filter((log) => inTab(log, tab)), [found, tab]);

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
            <h2 className="mb-4 flex flex-wrap items-center gap-2 border-b border-line pb-2.5 text-lg font-semibold text-info">
                <ShieldCheck size={20} aria-hidden="true" className="shrink-0" />
                <span className="min-w-0">Журнал дій</span>
                <span className="rounded-full bg-surface-raised px-2 py-0.5 text-sm font-semibold text-ink-muted">
                    {/* While a search is running the bare total is a lie about
                        what is on the screen, and the total alone is the thing
                        you want back when you clear the box. */}
                    {query.trim() ? `${found.length} з ${logs.length}` : logs.length}
                </span>
            </h2>

            <div className="mb-4 flex flex-col gap-3">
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
                <Tabs
                    tabs={(['all', 'people', 'attendance', 'production'] as const).map((id) => ({
                        id,
                        label: TAB_LABELS[id],
                        badge: counts[id],
                    }))}
                    active={tab}
                    onChange={(id) => {
                        setTab(id as TabId);
                        setPage(1);
                    }}
                />
            </div>

            <TabPanel id={tab} active={tab}>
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
                        <div className="flex flex-col gap-2">
                            {rows.map((log) => (
                                <div
                                    key={log.id}
                                    className={`bg-canvas p-3 rounded-md border-l-4 ${log.action === 'Видалення' ? 'border-danger' : 'border-info'}`}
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
                                        <span className="shrink-0 text-ink-muted text-xs">
                                            {log.action} · {log.time}
                                        </span>
                                    </div>
                                    <div className="text-ink-muted text-sm leading-relaxed">
                                        {log.desc}
                                    </div>
                                </div>
                            ))}
                        </div>
                        <Pagination
                            page={current}
                            pageCount={pageCount}
                            onChange={setPage}
                            className="mt-4"
                        />
                    </>
                )}
            </TabPanel>
        </Card>
    );
}
