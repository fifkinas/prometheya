import { useQuery } from '@tanstack/react-query';

import { authApi } from '@/api/authService';
import type { StationKind } from '@/api/production.api';
import { authKeys } from '@/api/queryKeys';
import { Card } from '@/components/ui';
import { eventStageLabel } from '@/features/production/stageLabels';
import BatteryPreview from '@/features/stations/BatteryPreview';
import { formatKyivMoment } from '@/features/workplace/kyivTime';
import { todayKyivISO } from '@/lib/date';
import { serialForPeople } from '@/lib/serial';

/**
 * The person's newest scan, the way the station draws it («У-4», 02.10.2026).
 *
 * The owner: after every scan, the model and «проверьте, ту ли батарею» — on
 * the tablet, and on the phone if the site is open. The cabinet opens no
 * socket (its rule since «М-5»), so the phone asks every ten seconds while it
 * is on screen; React Query stops the interval while the page is hidden, so a
 * phone in a pocket asks nothing. The tablet is the screen that shows the card
 * the same second.
 *
 * The band under it is the station's: a pack of another article than the one
 * scanned before it is named, never refused.
 */
interface LatestScanCardProps {
    /**
     * The stage of the table the person is bound to: the model opens in its
     * view, as on the station («Р-25g-c»). Null away from a table.
     */
    stage?: StationKind | null | undefined;
}

export default function LatestScanCard({ stage = null }: LatestScanCardProps) {
    const day = todayKyivISO();
    const production = useQuery({
        queryKey: authKeys.myProduction(day),
        queryFn: () => authApi.getMyProduction(day),
        refetchInterval: 10_000,
    });

    const latest = production.data?.latest;
    if (!latest) return null;

    // `events` is newest first; the scan before this one, reprints skipped.
    const previous = (production.data?.events ?? []).filter(
        (event) => event.stage !== 'reprint',
    )[1];
    const changedFrom =
        previous && previous.battery_name !== latest.battery.name ? previous.battery_name : null;

    return (
        <Card padding="md" className="flex flex-col gap-3">
            <div className="flex flex-col gap-1">
                <span className="overline">Останнє сканування</span>
                <p className="text-2xl font-semibold tnum text-ink">
                    {serialForPeople(latest.serial)}
                </p>
                <p className="text-base text-ink">
                    {latest.stage === 'assembled'
                        ? `Присвоєно ${serialForPeople(latest.serial)}`
                        : `${serialForPeople(latest.serial)} - ${eventStageLabel(latest.stage)}`}
                    <span className="text-ink-muted">{` · ${formatKyivMoment(latest.scanned_at)}`}</span>
                </p>
                <p className="text-base font-semibold text-ink">{latest.battery.name}</p>
            </div>
            <BatteryPreview
                batteryId={latest.battery.id}
                name={latest.battery.name}
                media={latest.battery.media}
                stage={stage}
            />
            <p className="text-base font-semibold text-ink">Перевірте: той самий виріб?</p>
            {changedFrom && (
                <p className="rounded-xl bg-warning/10 px-3 py-2 text-base font-semibold text-warning">
                    {`Інший виріб, ніж попередній: було ${changedFrom}, зараз ${latest.battery.name}`}
                </p>
            )}
        </Card>
    );
}
