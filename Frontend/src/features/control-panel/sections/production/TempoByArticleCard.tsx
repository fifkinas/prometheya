import { Timer } from 'lucide-react';

import type { ProductionDashboard } from '@/api/production.api';
import { Card, CardHeader } from '@/components/ui';
import { perPack, TEMPO_FAMILY_LABELS } from '@/features/production/tempo';
import { plural } from '@/lib/plural';

type TempoRow = NonNullable<ProductionDashboard['tempo_by_article']>[number];

interface TempoByArticleCardProps {
    rows: TempoRow[];
}

/**
 * How long a pack of each article took at each stage on the chosen day («П-6»).
 *
 * The median of everybody's intervals between consecutive scans at one table,
 * each person's own breaks cut out first — so a slow article reads slow and a
 * lunch reads as nothing. A row needs two intervals, as a person's figure
 * does; an article scanned once or twice that day is simply not here yet.
 * No names: this card answers «how long does this article take», and
 * «who is slow» is the board's «Темп» column, one row per person.
 */
export default function TempoByArticleCard({ rows }: TempoByArticleCardProps) {
    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Timer size={16} aria-hidden="true" />
                        Темп за виробами
                    </span>
                }
                subtitle="Медіана часу між сканами за одним столом, без перерв."
            />

            {rows.length === 0 ? (
                <p className="text-sm text-ink-muted">
                    За цей день темп ще не порахувати: потрібно щонайменше три скани поспіль за
                    одним столом.
                </p>
            ) : (
                <ul className="max-h-[360px] overflow-y-auto">
                    {rows.map((row) => (
                        <li
                            key={`${row.battery_id}:${row.stage}`}
                            className="flex items-baseline justify-between gap-4 border-t border-line py-2 first:border-t-0"
                        >
                            <span className="flex min-w-0 flex-col">
                                <span className="truncate text-sm text-ink">
                                    {row.battery_name}
                                </span>
                                <span className="text-xs text-ink-muted">
                                    {`${TEMPO_FAMILY_LABELS[row.stage]} · ${row.n} ${plural(
                                        row.n,
                                        'проміжок',
                                        'проміжки',
                                        'проміжків',
                                    )}, ${row.people} ${plural(row.people, 'людина', 'людини', 'людей')}`}
                                </span>
                            </span>
                            <span className="tnum shrink-0 text-sm font-semibold text-ink">
                                {perPack(row.median_seconds)}
                            </span>
                        </li>
                    ))}
                </ul>
            )}
        </Card>
    );
}
