import { useQuery } from '@tanstack/react-query';
import { ChevronRight } from 'lucide-react';

import { authApi } from '@/api/authService';
import { debtCounted } from '@/api/payments.schema';
import { authKeys } from '@/api/queryKeys';
import { monthLabel } from '@/features/control-panel/sections/payments/payments.utils';
import { money } from '@/lib/money';

import { shiftsWord } from './cabinetWords';

interface PayCardProps {
    /** The month «Оплата» opens on, as a first-of-month ISO date. */
    month: string;
    onOpen: () => void;
}

/**
 * «Оплата» on the phone's first screen («Р-27» pass 2, S3b): the month in one
 * figure and one line, every number from `GET /auth/profile/pay` — the same
 * read, under the same key, as the full page it opens. Nothing is computed
 * here but the count of worked days; the rate is the newest day's own.
 */
export function PayCard({ month, onOpen }: PayCardProps) {
    const pay = useQuery({
        queryKey: authKeys.myPay(month),
        queryFn: () => authApi.getMyPay(month),
    });

    let body;
    if (pay.isPending) {
        body = <span className="text-[15px] text-ink-muted">Рахуємо дні…</span>;
    } else if (pay.isError) {
        body = (
            <span role="alert" className="text-[15px] font-semibold text-danger">
                {pay.error.message}
            </span>
        );
    } else {
        const data = pay.data;
        const rated = [...data.days].reverse().find((day) => day.rate);
        const line = [
            shiftsWord(data.days.length),
            rated?.rate && `${money(rated.rate.amount)}/год`,
            // «БХ-5»: no «Виплати ведуться з» — no line about a debt at all.
            debtCounted(data.payouts_from) &&
                (data.debt.days === 0
                    ? 'боргу перед вами немає'
                    : `борг перед вами ${money(data.debt.amount)}`),
        ]
            .filter(Boolean)
            .join(' · ');
        body = (
            <>
                <span
                    data-hero
                    className="text-[28px] leading-tight font-extrabold tracking-[-0.01em] text-ink tabular-nums"
                >
                    {money(data.totals.month)}
                </span>
                <span className="text-[15px] leading-snug text-ink-muted tabular-nums">{line}</span>
            </>
        );
    }

    return (
        <section
            aria-label="Оплата"
            data-card="pay"
            className="flex min-w-0 flex-col gap-2.5 rounded-lg border border-line bg-surface px-4 py-3.5"
        >
            <h2 className="m-0 flex items-baseline justify-between text-[11px] leading-tight font-semibold tracking-[0.08em] text-ink-subtle uppercase">
                Оплата
                <span className="font-medium tracking-normal normal-case">{monthLabel(month)}</span>
            </h2>
            <button
                type="button"
                onClick={onOpen}
                className="-mx-1 flex min-w-0 items-center gap-2 rounded-md px-1 py-1 text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
            >
                <span className="flex min-w-0 flex-1 flex-col gap-1">{body}</span>
                <ChevronRight size={20} aria-hidden="true" className="shrink-0 text-ink-subtle" />
            </button>
        </section>
    );
}
