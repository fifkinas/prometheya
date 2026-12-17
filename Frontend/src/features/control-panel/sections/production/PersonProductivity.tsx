import { useMutation, useQuery } from '@tanstack/react-query';
import { Download } from 'lucide-react';

import { productivityApi } from '@/api/productivity.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Modal, Skeleton, useToast } from '@/components/ui';
import { refusalBreakdown } from '@/features/production/refusals';
import { stationErrorText } from '@/features/stations/stationErrors';
import { formatFullDate } from '@/lib/date';

import PersonNormBalance from './PersonNormBalance';
import ProductivityTable from './ProductivityTable';
import { STAGE_TITLES, plainNumber } from './productivityWords';

const DAY_STAGES = ['assembled', 'welded', 'soldered', 'testing'] as const;

/** A day's count in the table's own number words; a stage not worked that day is empty. */
const dayPacks = (packs: number | undefined): string =>
    packs === undefined ? '-' : plainNumber(packs);

interface PersonProductivityProps {
    workerId: number;
    name: string;
    start: string;
    end: string;
    /** correct_production: «Скинути баланс з дати…» on the balance («КЯ-12»). */
    canCorrect?: boolean;
    /** manage_pay_rates: the reset moves the premium, so it asks for this too («БХ-2a»). */
    canManageRates?: boolean;
    onClose: () => void;
}

/**
 * One person over a range («У-3b», 02.10.2026): every trade they worked, then
 * the days — a row a day with a scan, never a row of zeros — then the defects
 * the testers traced back to them. Opened from «Люди → За період»; the read
 * is a named person's days and needs the logs right, which the panel's
 * «Огляд» already requires.
 */
export default function PersonProductivity({
    workerId,
    name,
    start,
    end,
    canCorrect = false,
    canManageRates = false,
    onClose,
}: PersonProductivityProps) {
    const toast = useToast();
    const card = useQuery({
        queryKey: productionKeys.personProductivity(workerId, start, end),
        queryFn: () => productivityApi.person(workerId, start, end),
    });
    const download = useMutation({
        mutationFn: () => productivityApi.downloadPerson(workerId, name, start, end),
        onError: (error: Error) =>
            toast.error(error.message || 'Таблицю людини не вивантажено - спробуйте ще раз', 6000),
    });

    const data = card.data;
    return (
        <Modal
            isOpen
            onClose={onClose}
            size="lg"
            title={name}
            description={`${data?.post_label ? `${data.post_label} · ` : ''}${formatFullDate(start)} - ${formatFullDate(end)}`}
            footer={
                <Button
                    variant="outline"
                    size="sm"
                    isLoading={download.isPending}
                    disabled={!data}
                    onClick={() => download.mutate()}
                >
                    <Download size={16} aria-hidden="true" />
                    Завантажити xlsx
                </Button>
            }
        >
            {card.isError ? (
                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                    {stationErrorText(card.error)}
                </p>
            ) : !data ? (
                <Skeleton lines={5} />
            ) : data.stages.length === 0 ? (
                <div className="flex flex-col gap-5">
                    <p className="m-0 text-sm text-ink-muted">
                        За ці дні ця людина нічого не сканувала.
                    </p>
                    {/* A day from the foreman's book still has a norm. */}
                    <PersonNormBalance
                        workerId={workerId}
                        start={start}
                        end={end}
                        canReset={canCorrect}
                        canChangePay={canManageRates}
                    />
                </div>
            ) : (
                <div className="flex flex-col gap-5">
                    <ProductivityTable rows={[data]} withNorm />
                    <div className="overflow-x-auto">
                        <table className="w-full border-collapse text-sm tabular-nums">
                            <caption className="pb-1 text-left text-sm font-semibold text-ink">
                                По днях - дні без сканувань не показано
                            </caption>
                            <thead>
                                <tr className="border-b border-line text-left text-ink-muted">
                                    <th scope="col" className="py-2 pr-4 font-semibold">
                                        Дата
                                    </th>
                                    {DAY_STAGES.map((stage) => (
                                        <th
                                            key={stage}
                                            scope="col"
                                            className="px-2 py-2 text-right font-semibold"
                                        >
                                            {STAGE_TITLES[stage]}
                                        </th>
                                    ))}
                                </tr>
                            </thead>
                            <tbody>
                                {data.days.map((day) => (
                                    <tr key={day.date} className="border-b border-line">
                                        <th scope="row" className="py-2 pr-4 text-left font-normal">
                                            {formatFullDate(day.date)}
                                        </th>
                                        {DAY_STAGES.map((stage) => (
                                            <td
                                                key={stage}
                                                className="px-2 py-2 text-right text-ink"
                                            >
                                                {dayPacks(day.packs[stage])}
                                            </td>
                                        ))}
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                    <p className="m-0 text-sm text-ink">
                        Брак, який ВТК повернуло на роботу цієї людини: {data.defects_made}
                    </p>
                    {data.refusals && (
                        <p className="m-0 text-sm text-ink">
                            Відмов за період: {data.refusals.total}
                            {data.refusals.total > 0
                                ? ` (${refusalBreakdown(data.refusals.by_reason)})`
                                : ''}
                        </p>
                    )}
                    <PersonNormBalance
                        workerId={workerId}
                        start={start}
                        end={end}
                        canReset={canCorrect}
                        canChangePay={canManageRates}
                    />
                </div>
            )}
        </Modal>
    );
}
