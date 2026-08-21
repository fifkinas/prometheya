import { useMemo, useState } from 'react';
import { ShieldCheck, User } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';

import { directorApi, type ActionLog } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Card, EmptyState, Input, TabPanel, Tabs } from '@/components/ui';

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
    people: ['Реєстрація', 'Видалення', 'Архів', 'Ролі', 'Доступ', 'Паролі', 'Стелс', 'Профіль'],
    attendance: ['Явка', 'Табель'],
    production: ['Якість', 'Батареї', 'Посади', 'Склад', 'Створення', 'Редагування', 'Зміна'],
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

export default function AuditTab() {
    const [tab, setTab] = useState<TabId>('all');
    const [query, setQuery] = useState('');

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

    return (
        <Card padding="md" className="mx-auto max-w-[800px]">
            <h2 className="mb-4 flex flex-wrap items-center gap-2 border-b border-line pb-2.5 text-lg font-semibold text-info">
                <ShieldCheck size={20} aria-hidden="true" className="shrink-0" />
                <span className="min-w-0">Журнал дій</span>
                <span className="rounded-full bg-surface-raised px-2 py-0.5 text-sm font-semibold text-ink-muted">
                    {logs.length}
                </span>
            </h2>

            <div className="mb-4 flex flex-col gap-3">
                <Input
                    label="Пошук"
                    placeholder="Ім’я, дія, дата або час"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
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
                    onChange={(id) => setTab(id as TabId)}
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
                    <div className="flex flex-col gap-2">
                        {visible.map((log) => (
                            <div
                                key={log.id}
                                className={`bg-canvas p-3 rounded-md border-l-4 ${log.action === 'Видалення' ? 'border-danger' : 'border-info'}`}
                            >
                                <div className="mb-1 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                                    <span className="text-ink inline-flex min-w-0 items-center gap-1.5 font-semibold">
                                        <User size={14} aria-hidden="true" className="shrink-0" />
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
                )}
            </TabPanel>
        </Card>
    );
}
