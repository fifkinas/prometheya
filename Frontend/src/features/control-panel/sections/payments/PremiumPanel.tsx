import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Loader2 } from 'lucide-react';

import { premiumApi, type PremiumPersonRow } from '@/api/premium.api';
import { directorKeys } from '@/api/queryKeys';
import { Badge, Button, EmptyState, Modal } from '@/components/ui';
import { shortenName } from '@/features/control-panel/sections/director.utils';
import { dayMonth } from '@/features/control-panel/sections/payments/payments.utils';
import PremiumPerson from '@/features/control-panel/sections/payments/PremiumPerson';
import PremiumSettingsForm from '@/features/control-panel/sections/payments/PremiumSettingsForm';
import {
    dayOf,
    moneyOf,
    orderPeople,
    percentText,
    signedOf,
} from '@/features/control-panel/sections/payments/premiumWords';
import { daysBeforeISO, todayKyivISO } from '@/lib/date';

/** The «до виплати» cell: the premium, or why there is none. */
function owedCell(row: PremiumPersonRow) {
    if (row.amount !== null && row.payable) {
        return <span className="font-semibold text-success">{moneyOf(row.amount)}</span>;
    }
    if (row.amount !== null) {
        return <span className="text-ink-muted">{moneyOf(row.amount)}, чекає</span>;
    }
    return <span className="text-ink-muted">—</span>;
}

/**
 * «Оплати → Премії» («ПР-2», P-85): everybody's open premium period and the
 * settings.
 *
 * A row per person with output in their own period or a receipt in the last
 * month: «з DD.MM», the counted days, the period's percent, the base, what is
 * owed, the days held for a missing attendance mark, the last receipt. A row
 * opens the person's page, which is where a premium is paid. Archived people
 * stay in the list: a person who left is still owed what they made.
 *
 * `canEditSettings` is `manage_pay_rates` («БХ-2a»): without it the settings
 * are drawn disabled with the reason; the list and paying are unchanged.
 */
export default function PremiumPanel({ canEditSettings }: { canEditSettings: boolean }) {
    const yesterday = daysBeforeISO(todayKyivISO(), 1);
    const [open, setOpen] = useState<{ id: number; name: string } | null>(null);
    const query = useQuery({
        queryKey: directorKeys.premiumPeople(yesterday),
        queryFn: () => premiumApi.getPeople(yesterday),
    });
    const rows = useMemo(() => orderPeople(query.data?.people ?? []), [query.data]);

    if (query.isLoading) {
        return (
            <div className="flex items-center gap-2 py-6 text-ink-muted">
                <Loader2 size={16} aria-hidden="true" className="animate-spin" />
                Рахуємо премії…
            </div>
        );
    }
    if (query.isError || !query.data) {
        return (
            <EmptyState
                title="Не вдалося порахувати премії"
                description={query.error?.message || "Немає зв'язку із сервером."}
                action={
                    <Button variant="secondary" onClick={() => void query.refetch()}>
                        Спробувати ще раз
                    </Button>
                }
            />
        );
    }

    const { settings } = query.data;

    return (
        <div className="flex flex-col gap-5">
            <PremiumSettingsForm
                key={`${settings.coefficient}|${settings.threshold}|${settings.premium_from ?? ''}`}
                settings={settings}
                canEdit={canEditSettings}
            />

            {!settings.enabled ? (
                <p className="m-0 text-sm text-ink-muted" data-testid="premium-off">
                    {settings.off_text}
                </p>
            ) : rows.length === 0 ? (
                <p className="m-0 text-sm text-ink-muted">
                    {`По ${dayMonth(query.data.end)} ні в кого немає днів з виробітком у періоді премії.`}
                </p>
            ) : (
                <div className="overflow-x-auto rounded-lg border border-line">
                    <table className="tnum w-full text-sm">
                        <thead className="text-left text-xs text-ink-muted">
                            <tr className="border-b border-line">
                                <th scope="col" className="px-3 py-2 font-medium">
                                    Працівник
                                </th>
                                <th scope="col" className="px-3 py-2 font-medium">
                                    Період
                                </th>
                                <th scope="col" className="px-3 py-2 text-right font-medium">
                                    Днів
                                </th>
                                <th scope="col" className="px-3 py-2 text-right font-medium">
                                    %
                                </th>
                                <th scope="col" className="px-3 py-2 text-right font-medium">
                                    База
                                </th>
                                <th scope="col" className="px-3 py-2 text-right font-medium">
                                    До виплати
                                </th>
                                <th scope="col" className="px-3 py-2 font-medium">
                                    Остання премія
                                </th>
                            </tr>
                        </thead>
                        <tbody>
                            {rows.map((row) => (
                                <tr
                                    key={row.worker_id}
                                    className="border-b border-line last:border-0"
                                    data-testid="premium-row"
                                >
                                    <td className="px-3 py-1.5">
                                        <button
                                            type="button"
                                            className="cursor-pointer text-left font-semibold text-ink hover:underline"
                                            aria-label={`Премія: ${row.full_name}`}
                                            onClick={() =>
                                                setOpen({ id: row.worker_id, name: row.full_name })
                                            }
                                        >
                                            {shortenName(row.full_name)}
                                        </button>
                                        <div className="text-xs text-ink-muted">
                                            {row.post_label ?? 'Без посади'}
                                            {row.is_archived && (
                                                <Badge tone="neutral" className="ml-1">
                                                    в архіві
                                                </Badge>
                                            )}
                                        </div>
                                    </td>
                                    <td className="px-3 py-1.5 whitespace-nowrap">
                                        {row.start ? `з ${dayMonth(row.start)}` : '—'}
                                        {row.waiting_days > 0 && (
                                            <div className="text-xs text-warning">
                                                {`днів без явки ${row.waiting_days}`}
                                            </div>
                                        )}
                                    </td>
                                    <td className="px-3 py-1.5 text-right">{row.counted_days}</td>
                                    <td className="px-3 py-1.5 text-right whitespace-nowrap">
                                        {percentText(row.percent)}
                                    </td>
                                    <td className="px-3 py-1.5 text-right whitespace-nowrap">
                                        {row.counted_days > 0 ? signedOf(row.base) : '—'}
                                    </td>
                                    <td className="px-3 py-1.5 text-right whitespace-nowrap">
                                        {owedCell(row)}
                                    </td>
                                    <td className="px-3 py-1.5 text-xs whitespace-nowrap text-ink-muted">
                                        {row.last_receipt
                                            ? `${moneyOf(row.last_receipt.amount)} за ${row.last_receipt.span}, ${dayOf(row.last_receipt.paid_at)}`
                                            : '—'}
                                    </td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            )}

            {open && (
                <Modal
                    isOpen
                    onClose={() => setOpen(null)}
                    size="lg"
                    title={`Премія: ${shortenName(open.name)}`}
                >
                    <PremiumPerson workerId={open.id} />
                </Modal>
            )}
        </div>
    );
}
