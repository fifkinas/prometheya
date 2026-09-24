import { useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Banknote, ChevronLeft, ChevronRight, Loader2 } from 'lucide-react';

import { directorApi } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import {
    Badge,
    Button,
    Card,
    CardHeader,
    EmptyState,
    Input,
    Modal,
    StatCard,
} from '@/components/ui';
import { shortenName } from '@/features/control-panel/sections/director.utils';
import WorkerPaymentsPanel from '@/features/control-panel/sections/payments/WorkerPaymentsPanel';
import SalaryRatesPanel from '@/features/control-panel/sections/widgets/SalaryRatesPanel';
import SalaryRunsList from '@/features/control-panel/sections/widgets/SalaryRunsList';
import WorkerRequestsPanel from '@/features/control-panel/sections/widgets/WorkerRequestsPanel';
import {
    markedByLine,
    money,
    monthLabel,
    monthStart,
    shiftMonth,
} from '@/features/control-panel/sections/payments/payments.utils';
import { todayLocalISO } from '@/lib/date';
import { WORKER_STATUS_LABELS, WORKER_STATUS_TONE } from '@/lib/workerStatus';

interface PaymentsTabProps {
    /** export_salary: the same right that opens the payroll workbook. */
    canPay: boolean;
    /** override_attendance: whether a day opens for correction from the calendar. */
    canOverride: boolean;
}

/**
 * The whole plant's month: people down the side, days across, money owed.
 *
 * The grid answers «what did August cost and what of it is still owed». The
 * debt column at the right does NOT belong to the month — it is everything the
 * person is owed, whenever it was worked — and that is the point of it: money
 * that was forgotten is by definition not in the month somebody is looking at.
 *
 * Archived people are in the list, flagged. Every other screen in the product
 * hides them; this one must not, because settling somebody who has left is the
 * case that gets forgotten.
 */
export default function PaymentsTab({ canPay, canOverride }: PaymentsTabProps) {
    const [month, setMonth] = useState<string>(monthStart(todayLocalISO()));
    const [openWorker, setOpenWorker] = useState<{ id: number; name: string } | null>(null);

    // «Розрахунок ЗП» lived in the panel's header until batch «Д6», where it
    // was shown on «Огляд» and here and nowhere else — a button whose presence
    // depended on which tab was open. It belongs to this screen: the rates it
    // prices with are edited two cards down.
    const [showSalaryModal, setShowSalaryModal] = useState(false);
    const [salaryStart, setSalaryStart] = useState<string>('');
    const [salaryEnd, setSalaryEnd] = useState<string>('');
    const [salaryError, setSalaryError] = useState<string | null>(null);

    const query = useQuery({
        queryKey: directorKeys.payments(month),
        queryFn: () => directorApi.getPaymentsMonth(month),
    });

    const salaryExport = useMutation({
        mutationFn: () => directorApi.exportSalary(salaryStart, salaryEnd),
        onSuccess: () => setShowSalaryModal(false),
        onError: (error: Error) => setSalaryError(error.message || 'Немає закритих змін.'),
    });

    const downloadSalaryReport = () => {
        setSalaryError(null);
        if (!salaryStart || !salaryEnd) {
            setSalaryError('Оберіть дати!');
            return;
        }
        salaryExport.mutate();
    };

    const data = query.data;
    const dayNumbers = Array.from({ length: data?.days_in_month ?? 0 }, (_, i) => i + 1);

    return (
        <div className="flex flex-col gap-5">
            {canPay && (
                <div className="flex justify-end">
                    <Button variant="secondary" size="sm" onClick={() => setShowSalaryModal(true)}>
                        <Banknote size={16} aria-hidden="true" />
                        Розрахунок ЗП
                    </Button>
                </div>
            )}

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                <StatCard
                    label="Борг заводу"
                    value={data ? money(data.totals.debt_amount) : '—'}
                    hint={data ? `${data.totals.debt_days} неоплачених днів` : undefined}
                    tone={data && data.totals.debt_amount > 0 ? 'danger' : 'success'}
                />
                <StatCard
                    label="Нараховано за місяць"
                    value={data ? money(data.totals.month_amount) : '—'}
                    hint={data ? monthLabel(data.month) : undefined}
                />
                {/* Named for the run it came from, because the editor below
                    now carries the word «Ставки» too. */}
                <StatCard
                    label="Ставки останнього розрахунку"
                    value={data ? `${data.rates.rate_high} / ${data.rates.rate_low} ₴` : '—'}
                    hint={data?.rates.source ?? 'Ще не рахували ЗП'}
                />
            </div>

            {/* «Ставки» moved off «Огляд» on the owner's instruction,
                28.08.2026, and this is the screen it belongs on: it decides
                the money in the grid below. Both cards say which rates they
                mean — the one above is what the last run used, this one is
                what the next run will. */}
            <SalaryRatesPanel />

            {/* Directly under the rates, because the two are read together:
                somebody asking for a raise is asking about the numbers in the
                card above, and somebody asking for a payout is asking about
                the grid below. Answering one moves no money by itself — the
                payment is still made in that grid. */}
            <WorkerRequestsPanel />

            <Card padding="none">
                <div className="flex items-center justify-between gap-2 border-b border-line px-4 py-3">
                    <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => setMonth(shiftMonth(month, -1))}
                        aria-label="Попередній місяць"
                    >
                        <ChevronLeft size={16} aria-hidden="true" />
                    </Button>
                    <CardHeader
                        title={monthLabel(data?.month ?? month)}
                        subtitle={
                            <>
                                {/* Below `sm` there is no grid to be green or
                                    yellow, so the sentence about its colours
                                    would be about nothing («Л-3»). */}
                                <span className="hidden sm:inline">
                                    Зелений — оплачено, жовтий — відпрацьовано й не оплачено
                                </span>
                                <span className="sm:hidden">
                                    Торкніться прізвища — відкриється календар людини
                                </span>
                            </>
                        }
                    />
                    <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => setMonth(shiftMonth(month, 1))}
                        aria-label="Наступний місяць"
                    >
                        <ChevronRight size={16} aria-hidden="true" />
                    </Button>
                </div>

                {query.isLoading && (
                    <div className="flex items-center justify-center gap-2 py-10 text-ink-muted">
                        <Loader2 size={16} aria-hidden="true" className="animate-spin" />
                        Рахуємо місяць…
                    </div>
                )}

                {query.isError && (
                    <div className="p-6">
                        <EmptyState
                            title="Не вдалося завантажити оплати"
                            description="Немає зв'язку із сервером. Спробуйте ще раз."
                            action={
                                <Button variant="secondary" onClick={() => void query.refetch()}>
                                    Спробувати ще раз
                                </Button>
                            }
                        />
                    </div>
                )}

                {data && data.people.length === 0 && (
                    <div className="p-6">
                        <EmptyState
                            title="За цей місяць ніхто не працював"
                            description="Дні зʼявляються тут після того, як бригадир здав зміну."
                        />
                    </div>
                )}

                {/* One row per person, below `sm` only. Thirty-one day
                    columns cannot be made to fit a phone, and the honest
                    answer is not a narrower table but a different shape: the
                    two figures that are actually read — the month and the
                    debt — with the calendar itself one tap away in the modal
                    this table already opens («Л-3»). */}
                {data && data.people.length > 0 && (
                    <ul className="divide-y divide-line sm:hidden">
                        {data.people.map((row) => (
                            <li key={row.worker_id}>
                                <button
                                    type="button"
                                    onClick={() =>
                                        setOpenWorker({ id: row.worker_id, name: row.full_name })
                                    }
                                    // The whole row, not only the name: what
                                    // the figures say is the reason to open it.
                                    aria-label={`Відкрити календар оплат: ${shortenName(
                                        row.full_name,
                                    )}, за місяць ${money(row.month_amount)}${
                                        row.debt_days > 0
                                            ? `, борг ${money(row.debt_amount)} за ${
                                                  row.debt_days
                                              } дн.`
                                            : ''
                                    }`}
                                    className="flex min-h-11 w-full items-center justify-between gap-3 px-4 py-2.5 text-left hover:bg-surface-hover"
                                >
                                    <span className="flex min-w-0 flex-wrap items-center gap-2">
                                        <span className="font-semibold">
                                            {shortenName(row.full_name)}
                                        </span>
                                        {row.is_archived && (
                                            <Badge
                                                tone={
                                                    row.archive_reason === 'internship_failed'
                                                        ? WORKER_STATUS_TONE.internship_failed
                                                        : 'neutral'
                                                }
                                                size="sm"
                                            >
                                                {row.archive_reason === 'internship_failed'
                                                    ? WORKER_STATUS_LABELS.internship_failed
                                                    : 'Архів'}
                                            </Badge>
                                        )}
                                    </span>
                                    {/* Both figures captioned: «12 400 ₴» over
                                        «3 200 ₴» with nothing said is one
                                        number read twice (docs/frontend.md). */}
                                    <span className="tnum flex shrink-0 flex-col items-end text-xs">
                                        <span className="text-ink-muted">
                                            За місяць {money(row.month_amount)}
                                        </span>
                                        {row.debt_days > 0 && (
                                            <span className="font-semibold text-warning">
                                                Борг {money(row.debt_amount)} за {row.debt_days} дн.
                                            </span>
                                        )}
                                    </span>
                                </button>
                            </li>
                        ))}
                    </ul>
                )}

                {data && data.people.length > 0 && (
                    // The month is thirty-one columns wide and the plant is
                    // read on a laptop: the table scrolls inside its own box
                    // rather than pushing the page sideways.
                    <div className="hidden overflow-x-auto sm:block">
                        <table className="w-full border-collapse text-sm">
                            <thead>
                                <tr className="border-b border-line">
                                    <th className="sticky left-0 z-10 bg-surface px-3 py-2 text-left font-semibold">
                                        Працівник
                                    </th>
                                    {dayNumbers.map((day) => (
                                        <th
                                            key={day}
                                            className="w-7 px-0 py-2 text-center text-xs font-semibold text-ink-muted"
                                        >
                                            {day}
                                        </th>
                                    ))}
                                    <th className="px-3 py-2 text-right font-semibold whitespace-nowrap">
                                        За місяць
                                    </th>
                                    <th className="px-3 py-2 text-right font-semibold whitespace-nowrap">
                                        Борг
                                    </th>
                                </tr>
                            </thead>
                            <tbody>
                                {data.people.map((row) => (
                                    <tr
                                        key={row.worker_id}
                                        className="border-b border-line last:border-0 hover:bg-surface-hover"
                                    >
                                        <td className="sticky left-0 z-10 bg-surface px-3 py-1.5 whitespace-nowrap">
                                            <button
                                                type="button"
                                                className="text-left font-semibold hover:text-accent-text"
                                                onClick={() =>
                                                    setOpenWorker({
                                                        id: row.worker_id,
                                                        name: row.full_name,
                                                    })
                                                }
                                            >
                                                {shortenName(row.full_name)}
                                            </button>
                                            {/* Still a row here, because the
                                                grid goes on paying for days
                                                already worked — so the mark has
                                                to say WHICH ending this was
                                                («К-N16b»). The owner asked that
                                                «Архів» never stand beside
                                                somebody who did not pass a
                                                trial. A leaver with no stored
                                                reason — everybody archived
                                                before the column existed —
                                                reads «Архів» as before. */}
                                            {row.is_archived && (
                                                <Badge
                                                    tone={
                                                        row.archive_reason === 'internship_failed'
                                                            ? WORKER_STATUS_TONE.internship_failed
                                                            : 'neutral'
                                                    }
                                                    size="sm"
                                                    className="ml-2"
                                                >
                                                    {row.archive_reason === 'internship_failed'
                                                        ? WORKER_STATUS_LABELS.internship_failed
                                                        : 'Архів'}
                                                </Badge>
                                            )}
                                        </td>
                                        {dayNumbers.map((day) => {
                                            const cell = row.cells[String(day)];
                                            let look = '';
                                            if (cell?.paid) look = 'bg-success/25';
                                            else if (cell) look = 'bg-warning/30';
                                            // «Р-12»: who marked the day, on a
                                            // second line of the same tooltip.
                                            // A mark with no author is left
                                            // out — the day modal is where an
                                            // absence is explained, and a
                                            // tooltip is not the place to say
                                            // that a record was not kept.
                                            const marked = cell
                                                ? markedByLine(cell.marked_by, cell.marked_at)
                                                : null;
                                            return (
                                                <td key={day} className="px-0 py-1.5">
                                                    <div
                                                        className={`mx-auto h-5 w-5 rounded-sm ${look}`}
                                                        title={
                                                            cell
                                                                ? `${day}: ${cell.hours} год, ${money(cell.amount)}${
                                                                      cell.paid
                                                                          ? ' — оплачено'
                                                                          : ' — не оплачено'
                                                                  }${
                                                                      marked
                                                                          ? `
${marked}`
                                                                          : ''
                                                                  }`
                                                                : undefined
                                                        }
                                                    />
                                                </td>
                                            );
                                        })}
                                        <td className="px-3 py-1.5 text-right whitespace-nowrap">
                                            {money(row.month_amount)}
                                        </td>
                                        <td className="px-3 py-1.5 text-right whitespace-nowrap">
                                            {row.debt_days === 0 ? (
                                                <span className="text-ink-muted">—</span>
                                            ) : (
                                                <span className="font-semibold text-warning">
                                                    {money(row.debt_amount)}
                                                </span>
                                            )}
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                )}
            </Card>

            {openWorker && (
                <Modal
                    isOpen
                    onClose={() => setOpenWorker(null)}
                    size="md"
                    title={`Оплати: ${shortenName(openWorker.name)}`}
                >
                    <WorkerPaymentsPanel
                        workerId={openWorker.id}
                        canPay={canPay}
                        canOverride={canOverride}
                    />
                </Modal>
            )}

            <Modal
                isOpen={showSalaryModal}
                onClose={() => setShowSalaryModal(false)}
                title={
                    <span className="inline-flex items-center gap-2">
                        <Banknote size={16} aria-hidden="true" />
                        Розрахунок ЗП
                    </span>
                }
                description="За ставками, які збережені вище"
                size="sm"
                footer={
                    <Button
                        variant="success"
                        size="lg"
                        className="w-full"
                        onClick={downloadSalaryReport}
                        isLoading={salaryExport.isPending}
                    >
                        Завантажити Excel
                    </Button>
                }
            >
                {salaryError && (
                    <div
                        role="alert"
                        className="mb-5 rounded-lg border border-danger/30 bg-danger/15 p-3 text-danger"
                    >
                        {salaryError}
                    </div>
                )}

                <div className="flex flex-col gap-4">
                    <Input
                        label="Від:"
                        type="date"
                        value={salaryStart}
                        onChange={(e) => {
                            setSalaryStart(e.target.value);
                            setSalaryError(null);
                        }}
                    />
                    <Input
                        label="До:"
                        type="date"
                        value={salaryEnd}
                        onChange={(e) => {
                            setSalaryEnd(e.target.value);
                            setSalaryError(null);
                        }}
                    />
                </div>

                {/* Mounted with the modal, so the list is fetched when it is
                    opened and not on every panel load (audit H-2). */}
                <SalaryRunsList />
            </Modal>
        </div>
    );
}
