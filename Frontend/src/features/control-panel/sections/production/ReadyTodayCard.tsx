import { PackageCheck } from 'lucide-react';

import type { ProductionDashboard } from '@/api/production.api';
import { Card, CardHeader } from '@/components/ui';

type ReadyRow = ProductionDashboard['ready_today'][number];

interface ReadyTodayCardProps {
    rows: ReadyRow[];
}

/**
 * What the testing table passed on the chosen day, per article («З-8»).
 *
 * `tested_ok` events on the day — so, unlike the card beside it, this one IS
 * the day on screen. A pack checked twice (a `ready` pack brought back to the
 * testing table) is two events, and the server decides how that counts; this
 * card only draws what it is sent.
 */
export default function ReadyTodayCard({ rows }: ReadyTodayCardProps) {
    const total = rows.reduce((sum, row) => sum + row.count, 0);

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <PackageCheck size={16} aria-hidden="true" />
                        Готово за день
                    </span>
                }
                action={
                    rows.length > 0 ? (
                        <span className="tnum text-sm text-ink-muted">
                            Разом: <span className="font-semibold text-ink">{total}</span> шт.
                        </span>
                    ) : undefined
                }
            />

            {rows.length === 0 ? (
                <p className="text-sm text-ink-muted">
                    За цей день ВТК ще не підтвердив жодного виробу.
                </p>
            ) : (
                <ul className="max-h-[360px] overflow-y-auto">
                    {rows.map((row) => (
                        <li
                            key={`${row.battery_id}:${row.battery_name}`}
                            className="flex items-baseline justify-between gap-4 border-t border-line py-2 first:border-t-0"
                        >
                            <span className="min-w-0 truncate text-sm text-ink">
                                {row.battery_name}
                            </span>
                            <span className="tnum shrink-0 text-sm font-semibold text-ink">
                                {row.count} шт.
                            </span>
                        </li>
                    ))}
                </ul>
            )}
        </Card>
    );
}
