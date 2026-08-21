import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ChevronDown, ChevronRight, Package } from 'lucide-react';

import { Badge, Button, Card, CardHeader, EmptyState, Input } from '@/components/ui';
import { directorApi } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';

/** Above this share of scrap the figure is shouted at, not just shown. */
const HIGH_DEFECT_RATE = 10;

/** From this share it is worth a look, but it is not an alarm yet. */
const NOTABLE_DEFECT_RATE = 5;

/** From this many people the list gets its own search field. */
const SEARCH_FROM_ROWS = 8;

interface OutputPanelProps {
    /** The day the whole screen is showing — the panel follows it. */
    attDate: string;
}

/**
 * «Хто скільки зробив» for one day.
 *
 * The control panel had the phase chart and nothing else: three bars totalling
 * the shop, in which one person building ninety pieces and another none look
 * exactly the same. The rows come from core/output.py — the very merge the
 * evening export runs — so a figure read here is the figure that will be in the
 * file, and «придатних» is already net of scrap (owner decision, 18.08.2026).
 */
export default function OutputPanel({ attDate }: OutputPanelProps) {
    const [open, setOpen] = useState(true);
    const [query, setQuery] = useState('');

    const { data: rows = [], isLoading } = useQuery({
        queryKey: directorKeys.workerOutput(attDate),
        queryFn: () => directorApi.getWorkerOutput(attDate),
        // The same 120 s safety net the dashboard runs on: output arrives all
        // day long, and a panel that only refreshed on a click would quietly
        // show the morning while the director watched the evening.
        refetchInterval: 120_000,
        staleTime: 30_000,
    });

    // Summing rows the server has already merged, not the raw logs: each person
    // appears exactly once here, so this cannot double-count the way every
    // screen that did its own arithmetic over work_logs did.
    const totals = useMemo(() => {
        const good = rows.reduce((sum, row) => sum + row.good, 0);
        const defect = rows.reduce((sum, row) => sum + row.defect, 0);
        const built = good + defect;
        return { good, defect, rate: built > 0 ? Math.round((defect * 1000) / built) / 10 : 0 };
    }, [rows]);

    const visibleRows = useMemo(() => {
        const needle = query.trim().toLowerCase();
        if (!needle) return rows;
        return rows.filter(
            (row) =>
                row.full_name.toLowerCase().includes(needle) ||
                row.specialization.toLowerCase().includes(needle),
        );
    }, [rows, query]);

    const rateTone = (rate: number) => {
        if (rate >= HIGH_DEFECT_RATE) return 'text-danger';
        if (rate >= NOTABLE_DEFECT_RATE) return 'text-warning';
        return 'text-ink-muted';
    };

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Package size={16} aria-hidden="true" />
                        Хто скільки зробив
                    </span>
                }
                subtitle="Ті самі цифри, що підуть у денний звіт: придатних — уже за вирахуванням браку."
                action={
                    <div className="flex shrink-0 items-center gap-3">
                        {rows.length > 0 && (
                            <span className="tnum hidden text-sm text-ink-muted sm:inline">
                                Разом: <span className="font-semibold text-ink">{totals.good}</span>{' '}
                                шт.
                                {totals.defect > 0 && (
                                    <span className="text-danger"> · брак {totals.defect}</span>
                                )}
                            </span>
                        )}
                        <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            aria-expanded={open}
                            onClick={() => setOpen((shown) => !shown)}
                        >
                            {open ? (
                                <ChevronDown size={16} aria-hidden="true" />
                            ) : (
                                <ChevronRight size={16} aria-hidden="true" />
                            )}
                            {open ? 'Згорнути' : 'Розгорнути'}
                        </Button>
                    </div>
                }
            />

            {open && (
                <>
                    {/* The same problem the foreman has: a hundred people is not
                        a list you read, and the person you are checking is never
                        the one at the top. */}
                    {rows.length >= SEARCH_FROM_ROWS && (
                        <div className="mb-4">
                            <Input
                                type="search"
                                inputMode="search"
                                aria-label="Пошук працівника у виробітку"
                                placeholder="Пошук: прізвище або посада…"
                                value={query}
                                onChange={(e) => setQuery(e.target.value)}
                            />
                        </div>
                    )}

                    {isLoading ? (
                        <div className="py-4 text-center text-sm font-semibold text-ink-subtle">
                            Завантаження…
                        </div>
                    ) : rows.length === 0 ? (
                        <EmptyState
                            title="Виробітку за цей день ще немає"
                            description="Щойно бригадир запише перші штуки, вони з’являться тут."
                        />
                    ) : visibleRows.length === 0 ? (
                        <div className="flex flex-col items-center gap-3 rounded-lg border border-dashed border-line bg-canvas p-6">
                            <span className="text-sm font-semibold text-ink-muted">
                                Нікого не знайдено
                            </span>
                            <Button size="sm" variant="secondary" onClick={() => setQuery('')}>
                                Скинути пошук
                            </Button>
                        </div>
                    ) : (
                        // Bounded height with its own scroll: a hundred rows
                        // inline would push everything below this card off the
                        // screen on the one day the plant is busiest.
                        <div className="max-h-[420px] overflow-x-auto overflow-y-auto rounded-md border border-line">
                            <table className="w-full min-w-0 border-collapse text-sm">
                                <thead className="sticky top-0 z-10 bg-surface-raised">
                                    <tr className="text-left text-xs uppercase tracking-wide text-ink-muted">
                                        <th className="px-3 py-2 font-semibold">Працівник</th>
                                        <th className="px-3 py-2 text-right font-semibold">
                                            Придатних
                                        </th>
                                        <th className="px-3 py-2 text-right font-semibold">Брак</th>
                                        <th className="px-3 py-2 text-right font-semibold">
                                            % браку
                                        </th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {visibleRows.map((row) => (
                                        <tr
                                            // A deleted worker's output survives
                                            // (invariant 3) with worker_id null,
                                            // and there is only ever one such row.
                                            key={row.worker_id ?? 'deleted'}
                                            className="border-t border-line align-middle"
                                        >
                                            <td className="min-w-0 px-3 py-2">
                                                <span className="flex min-w-0 flex-col">
                                                    <span className="truncate font-semibold text-ink">
                                                        {row.full_name}
                                                    </span>
                                                    <span className="truncate text-xs text-ink-muted">
                                                        {row.specialization}
                                                    </span>
                                                </span>
                                            </td>
                                            <td className="tnum px-3 py-2 text-right font-semibold text-ink">
                                                {row.good}
                                            </td>
                                            <td className="tnum px-3 py-2 text-right">
                                                {row.defect > 0 ? (
                                                    <Badge tone="danger" size="sm">
                                                        {row.defect}
                                                    </Badge>
                                                ) : (
                                                    <span className="text-ink-subtle">—</span>
                                                )}
                                            </td>
                                            <td
                                                className={`tnum px-3 py-2 text-right font-semibold ${rateTone(row.defect_rate)}`}
                                            >
                                                {row.defect_rate}%
                                            </td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>
                    )}

                    {rows.length > 0 && (
                        <p className="tnum mt-3 text-xs text-ink-muted">
                            Людей з виробітком: {rows.length} · разом {totals.good} шт., брак{' '}
                            {totals.defect} шт. ({totals.rate}%)
                        </p>
                    )}
                </>
            )}
        </Card>
    );
}
