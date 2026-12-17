import { useMemo, useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Banknote, ChevronLeft, ChevronRight, FileDown, Loader2 } from 'lucide-react';

import { directorApi } from '@/api/director.api';
import { debtCounted, payStateOf, type PayState } from '@/api/payments.schema';
import { directorKeys } from '@/api/queryKeys';
import {
    Badge,
    Button,
    Card,
    CardHeader,
    Collapsible,
    DateField,
    EmptyState,
    Input,
    Modal,
    Select,
    type SelectOption,
    StatCard,
} from '@/components/ui';
import { shortenName } from '@/features/control-panel/sections/director.utils';
import PayoutsFromForm from '@/features/control-panel/sections/payments/PayoutsFromForm';
import PremiumPanel from '@/features/control-panel/sections/payments/PremiumPanel';
import WorkerPaymentsPanel from '@/features/control-panel/sections/payments/WorkerPaymentsPanel';
import SalaryRatesPanel from '@/features/control-panel/sections/widgets/SalaryRatesPanel';
import SalaryRunsList from '@/features/control-panel/sections/widgets/SalaryRunsList';
import WorkerRequestsPanel from '@/features/control-panel/sections/widgets/WorkerRequestsPanel';
import {
    NO_EMPLOYMENT,
    NO_FILTERS,
    NO_GROUP,
    dayHeading,
    dayMonth,
    filtersActive,
    markedByLine,
    monthLabel,
    monthStart,
    periodLabel,
    periodProblem,
    postsInGrid,
    rowMatches,
    shiftMonth,
    visibleTotals,
    type PaymentsFilters,
    type PostFilter,
} from '@/features/control-panel/sections/payments/payments.utils';
import { money } from '@/lib/money';
import { formatFullDate, todayLocalISO } from '@/lib/date';
import { EMPLOYMENT_OPTIONS } from '@/lib/employment';
import { WORKER_STATUS_LABELS, WORKER_STATUS_TONE } from '@/lib/workerStatus';

interface PaymentsTabProps {
    /** export_salary: the same right that opens the payroll workbook. */
    canPay: boolean;
    /** override_attendance: whether a day opens for correction from the calendar. */
    canOverride: boolean;
    /**
     * manage_pay_rates («БХ-2a»): the rates list, a person's own rate, the
     * premium settings and «Виплати ведуться з». Without it they are drawn
     * disabled with the reason beside them; paying stays on `canPay`.
     */
    canManageRates: boolean;
}

type Mode = 'month' | 'period';

// «БХ-5»: a cell's fill and the words its title and aria-label end with. The
// state is in the words; the colour only repeats it.
const CELL_LOOK: Record<PayState, string> = {
    paid: 'bg-success/25',
    owed: 'bg-warning/30',
    untracked: 'bg-line',
};
const CELL_WORDS: Record<PayState, string> = {
    paid: ' - оплачено',
    owed: ' - не оплачено',
    untracked: ' - до обліку виплат',
};

/**
 * The whole plant's payments: people down the side, days across, money owed.
 *
 * The grid answers «what did August cost and what of it is still owed». The
 * debt column at the right does NOT belong to the period — it is everything
 * the person is owed, whenever it was worked — and that is the point of it:
 * money that was forgotten is by definition not in the days somebody is
 * looking at.
 *
 * A month is the ordinary view and the only one the arrows step through;
 * since «Р-21» (owner 20.09.2026, item #31) any stretch up to 92 days is drawn
 * the same way, and the rows can be narrowed by surname, post or group, and
 * «Оформлення», with what the visible rows are owed summed at the foot.
 *
 * Archived people are in the list, flagged. Every other screen in the product
 * hides them; this one must not, because settling somebody who has left is the
 * case that gets forgotten.
 */
export default function PaymentsTab({ canPay, canOverride, canManageRates }: PaymentsTabProps) {
    const today = todayLocalISO();
    const [mode, setMode] = useState<Mode>('month');
    const [month, setMonth] = useState<string>(monthStart(today));
    // A period opens on «this month so far»: the question it is usually asked
    // is «what do we owe for the days since the 1st», and a range that starts
    // there answers it before anybody touches a date.
    const [periodStart, setPeriodStart] = useState<string>(monthStart(today));
    const [periodEnd, setPeriodEnd] = useState<string>(today);
    const [filters, setFilters] = useState<PaymentsFilters>(NO_FILTERS);
    const [openWorker, setOpenWorker] = useState<{ id: number; name: string } | null>(null);

    // «Розрахунок ЗП» lived in the panel's header until batch «Д6», where it
    // was shown on «Огляд» and here and nowhere else — a button whose presence
    // depended on which tab was open. It belongs to this screen: the rates it
    // prices with are edited two cards down.
    const [showSalaryModal, setShowSalaryModal] = useState(false);
    const [salaryStart, setSalaryStart] = useState<string>('');
    const [salaryEnd, setSalaryEnd] = useState<string>('');
    const [salaryError, setSalaryError] = useState<string | null>(null);

    const problem = mode === 'period' ? periodProblem(periodStart, periodEnd) : null;
    const query = useQuery({
        queryKey:
            mode === 'month'
                ? directorKeys.payments(month)
                : directorKeys.paymentsPeriod(periodStart, periodEnd),
        queryFn: () =>
            mode === 'month'
                ? directorApi.getPaymentsMonth(month)
                : directorApi.getPaymentsPeriod(periodStart, periodEnd),
        // The server refuses the same periods with the same sentences; the
        // screen says them first and asks for nothing it knows will be refused.
        enabled: problem === null,
    });

    const salaryExport = useMutation({
        mutationFn: () => directorApi.exportSalary(salaryStart, salaryEnd),
        onSuccess: () => setShowSalaryModal(false),
        onError: (error: Error) => setSalaryError(error.message || 'Немає закритих змін.'),
    });

    // «Ж-6»: one person's days over the span the grid shows — the month, or
    // the two dates of the period. A read, so nothing to undo; a refusal is
    // said under that person's name, where the button was pressed.
    const [sheetError, setSheetError] = useState<{ workerId: number; message: string } | null>(
        null,
    );
    const sheetExport = useMutation({
        mutationFn: (row: { workerId: number; fullName: string; start: string; end: string }) =>
            directorApi.exportWorkerSalary(row.workerId, row.fullName, row.start, row.end),
        onMutate: () => setSheetError(null),
        onError: (error: Error, row) =>
            setSheetError({
                workerId: row.workerId,
                message: error.message || 'Не вдалося завантажити відомість.',
            }),
    });

    const downloadSalaryReport = () => {
        setSalaryError(null);
        if (!salaryStart || !salaryEnd) {
            setSalaryError('Оберіть дати!');
            return;
        }
        salaryExport.mutate();
    };

    const data = problem === null ? query.data : undefined;
    const people = useMemo(() => data?.people ?? [], [data]);

    const postOptions = useMemo<SelectOption[]>(() => {
        // Only the groups somebody in the grid belongs to: a group offered
        // with nobody in it is a choice that can only answer «нікого».
        const present = new Set(people.map((row) => row.group_code ?? NO_GROUP));
        const groups: SelectOption[] = (data?.groups ?? [])
            .filter((group) => present.has(group.code))
            .map((group) => ({ value: `group:${group.code}`, label: group.label, group: 'Групи' }));
        if (present.has(NO_GROUP)) {
            groups.push({ value: `group:${NO_GROUP}`, label: 'Без групи', group: 'Групи' });
        }
        const posts: SelectOption[] = postsInGrid(people).map((post) => ({
            value: `post:${post.code}`,
            label: post.label,
            group: 'Посади',
        }));
        return [{ value: 'all', label: 'Усі посади' }, ...groups, ...posts];
    }, [data, people]);

    // A post picked in one month may hold nobody in the next. The filter then
    // stands aside rather than answer «нікого» under a dropdown that no longer
    // offers the choice, and comes back when a month that has the post does.
    const effective: PaymentsFilters = postOptions.some((o) => o.value === filters.post)
        ? filters
        : { ...filters, post: 'all' };
    const visible = people.filter((row) => rowMatches(row, effective));
    const sums = visibleTotals(visible);
    const narrowed = filtersActive(effective);

    const employmentOptions: SelectOption[] = [
        { value: 'all', label: 'Будь-яке оформлення' },
        ...EMPLOYMENT_OPTIONS,
        { value: NO_EMPLOYMENT, label: 'Не вказано' },
    ];

    const days = data?.days ?? [];
    // «БХ-5»: null — «Виплати ведуться з» is empty, and no figure, column or
    // total that means «owed» is drawn; undefined — an older server, drawn as
    // before; a date — the debt counts from it.
    const payoutsFrom = data?.payouts_from;
    const counted = debtCounted(payoutsFrom);
    // The tile waits for the answer: drawn while loading it would flash a
    // «Борг заводу» that a plant with no date then takes away.
    const debtTile = data !== undefined && counted;
    let legend = 'Зелений - оплачено, жовтий - відпрацьовано й не оплачено';
    if (payoutsFrom === null) legend = 'Зелений - оплачено. Решта днів - до обліку виплат.';
    else if (payoutsFrom)
        legend = `Зелений - оплачено, жовтий - відпрацьовано й не оплачено, сірий - до обліку виплат (до ${formatFullDate(payoutsFrom)}).`;

    /**
     * The per-person sheet's button: only for `export_salary`, over the grid's
     * own span. It says what it does in words; the accessible name adds whose
     * sheet it is, since every row carries the same words.
     */
    const sheetButton = (workerId: number, fullName: string, className: string) => {
        if (!canPay || !data) return null;
        const busy = sheetExport.isPending && sheetExport.variables?.workerId === workerId;
        return (
            <button
                type="button"
                aria-label={`Відомість за період: ${shortenName(fullName)}`}
                aria-busy={busy || undefined}
                disabled={busy}
                onClick={() =>
                    sheetExport.mutate({ workerId, fullName, start: data.start, end: data.end })
                }
                className={`inline-flex items-center gap-1.5 rounded-md whitespace-nowrap text-ink-muted hover:bg-surface-hover hover:text-ink disabled:opacity-60 ${className}`}
            >
                {busy ? (
                    <Loader2 size={14} aria-hidden="true" className="animate-spin" />
                ) : (
                    <FileDown size={14} aria-hidden="true" />
                )}
                Відомість за період
            </button>
        );
    };
    const sheetRefusal = (workerId: number, className: string) =>
        sheetError?.workerId === workerId ? (
            <p role="alert" className={`text-xs text-danger ${className}`}>
                {sheetError.message}
            </p>
        ) : null;

    const spanWord = mode === 'month' ? 'місяць' : 'період';
    const spanTitle =
        mode === 'month' ? monthLabel(data?.month ?? month) : periodLabel(periodStart, periodEnd);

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

            {/* «БХ-5»: the date the debt counts from. With none it stands
                in place of the tile with its sentence; with one it stays
                above the tile. An older server knows no such setting. */}
            {data && payoutsFrom !== undefined && (
                <PayoutsFromForm
                    key={payoutsFrom ?? 'none'}
                    payoutsFrom={payoutsFrom}
                    canSave={canManageRates}
                />
            )}

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                {debtTile && (
                    <StatCard
                        label="Борг заводу"
                        value={money(data.totals.debt_amount)}
                        hint={`${data.totals.debt_days} неоплачених днів`}
                        tone={data.totals.debt_amount > 0 ? 'danger' : 'success'}
                    />
                )}
                <StatCard
                    label={`Нараховано за ${spanWord}`}
                    value={data ? money(data.totals.period_amount) : '-'}
                    hint={data ? spanTitle : undefined}
                />
            </div>

            {/* «Ставки» moved off «Огляд» on the owner's instruction,
                28.08.2026, and this is the screen it belongs on: it decides
                the money in the grid below. Since «Щ» it is the list itself,
                and the card «Ставки останнього розрахунку» is gone — a pair
                no longer describes the plant. */}
            <SalaryRatesPanel onOpenPerson={setOpenWorker} canEdit={canManageRates} />

            {/* Directly under the rates, because the two are read together:
                somebody asking for a raise is asking about the numbers in the
                card above, and somebody asking for a payout is asking about
                the grid below. Answering one moves no money by itself — the
                payment is still made in that grid. */}
            <WorkerRequestsPanel />

            {/* «ПР-2»: the second pay line, behind the same right as the
                workbook. Folded until opened, so its periods are computed
                only for somebody who asks. */}
            {canPay && (
                <Collapsible title="Премії" storageKey="payments_premiums">
                    <PremiumPanel canEditSettings={canManageRates} />
                </Collapsible>
            )}

            <Card padding="none">
                <div className="flex flex-col gap-3 border-b border-line px-4 py-3">
                    <div className="flex items-center justify-between gap-2">
                        {mode === 'month' ? (
                            <Button
                                variant="ghost"
                                size="sm"
                                onClick={() => setMonth(shiftMonth(month, -1))}
                                aria-label="Попередній місяць"
                            >
                                <ChevronLeft size={16} aria-hidden="true" />
                            </Button>
                        ) : null}
                        <CardHeader
                            title={spanTitle}
                            subtitle={
                                <>
                                    {/* Below `sm` there is no grid to be green or
                                        yellow, so the sentence about its colours
                                        would be about nothing («Л-3»). */}
                                    <span className="hidden sm:inline">{legend}</span>
                                    <span className="sm:hidden">
                                        Торкніться прізвища - відкриється календар людини
                                    </span>
                                </>
                            }
                        />
                        {mode === 'month' ? (
                            <Button
                                variant="ghost"
                                size="sm"
                                onClick={() => setMonth(shiftMonth(month, 1))}
                                aria-label="Наступний місяць"
                            >
                                <ChevronRight size={16} aria-hidden="true" />
                            </Button>
                        ) : null}
                    </div>

                    {/* Two buttons, not a tablist: the grid below is the same
                        grid either way, only the days it covers change. */}
                    <div className="flex flex-wrap items-end gap-2">
                        <div className="flex gap-1" role="group" aria-label="Що показати">
                            <Button
                                variant={mode === 'month' ? 'secondary' : 'ghost'}
                                size="sm"
                                aria-pressed={mode === 'month'}
                                onClick={() => setMode('month')}
                            >
                                Місяць
                            </Button>
                            <Button
                                variant={mode === 'period' ? 'secondary' : 'ghost'}
                                size="sm"
                                aria-pressed={mode === 'period'}
                                onClick={() => setMode('period')}
                            >
                                Період
                            </Button>
                        </div>
                        {mode === 'period' && (
                            <>
                                <div className="w-40">
                                    <DateField
                                        label="Від"
                                        inputSize="sm"
                                        value={periodStart}
                                        onChange={(iso) => setPeriodStart(iso ?? '')}
                                    />
                                </div>
                                <div className="w-40">
                                    <DateField
                                        label="До"
                                        inputSize="sm"
                                        value={periodEnd}
                                        onChange={(iso) => setPeriodEnd(iso ?? '')}
                                    />
                                </div>
                            </>
                        )}
                    </div>
                    {problem && (
                        <p role="alert" className="text-sm text-danger">
                            {problem}
                        </p>
                    )}

                    {data && people.length > 0 && (
                        <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                            <Input
                                type="search"
                                inputSize="sm"
                                aria-label="Пошук за прізвищем"
                                placeholder="Прізвище"
                                value={filters.query}
                                onChange={(e) => setFilters({ ...filters, query: e.target.value })}
                            />
                            <Select
                                aria-label="Посада або група"
                                selectSize="sm"
                                options={postOptions}
                                value={effective.post}
                                onChange={(e) =>
                                    setFilters({ ...filters, post: e.target.value as PostFilter })
                                }
                            />
                            <Select
                                aria-label="Оформлення"
                                selectSize="sm"
                                options={employmentOptions}
                                value={filters.employment}
                                onChange={(e) =>
                                    setFilters({ ...filters, employment: e.target.value })
                                }
                            />
                        </div>
                    )}
                    {data && narrowed && visible.length > 0 && (
                        <div className="flex items-center justify-between gap-2 text-sm text-ink-muted">
                            <span className="tnum">
                                Показано {visible.length} з {people.length}
                            </span>
                            <Button
                                variant="ghost"
                                size="sm"
                                onClick={() => setFilters(NO_FILTERS)}
                            >
                                Скинути фільтри
                            </Button>
                        </div>
                    )}
                </div>

                {query.isLoading && problem === null && (
                    <div className="flex items-center justify-center gap-2 py-10 text-ink-muted">
                        <Loader2 size={16} aria-hidden="true" className="animate-spin" />
                        Рахуємо {spanWord}…
                    </div>
                )}

                {query.isError && problem === null && (
                    <div className="p-6">
                        <EmptyState
                            title="Не вдалося завантажити оплати"
                            description={
                                query.error.message ||
                                "Немає зв'язку із сервером. Спробуйте ще раз."
                            }
                            action={
                                <Button variant="secondary" onClick={() => void query.refetch()}>
                                    Спробувати ще раз
                                </Button>
                            }
                        />
                    </div>
                )}

                {data && people.length === 0 && (
                    <div className="p-6">
                        <EmptyState
                            title={`За цей ${spanWord} ніхто не працював`}
                            description="Дні зʼявляються тут після того, як бригадир здав зміну."
                        />
                    </div>
                )}

                {data && people.length > 0 && visible.length === 0 && (
                    <div className="p-6">
                        <EmptyState
                            title="Нікого не знайдено"
                            description={`Жоден із ${people.length} рядків не підходить під фільтри.`}
                            action={
                                <Button variant="secondary" onClick={() => setFilters(NO_FILTERS)}>
                                    Скинути фільтри
                                </Button>
                            }
                        />
                    </div>
                )}

                {/* One row per person, below `sm` only. Thirty-one day
                    columns cannot be made to fit a phone, and the honest
                    answer is not a narrower table but a different shape: the
                    two figures that are actually read — the period and the
                    debt — with the calendar itself one tap away in the modal
                    this table already opens («Л-3»). */}
                {visible.length > 0 && (
                    <div className="sm:hidden">
                        <ul className="divide-y divide-line">
                            {visible.map((row) => (
                                <li key={row.worker_id}>
                                    <button
                                        type="button"
                                        onClick={() =>
                                            setOpenWorker({
                                                id: row.worker_id,
                                                name: row.full_name,
                                            })
                                        }
                                        // The whole row, not only the name: what
                                        // the figures say is the reason to open it.
                                        aria-label={`Відкрити календар оплат: ${shortenName(
                                            row.full_name,
                                        )}, за ${spanWord} ${money(row.period_amount)}${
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
                                                За {spanWord} {money(row.period_amount)}
                                            </span>
                                            {row.debt_days > 0 && (
                                                <span className="font-semibold text-warning">
                                                    Борг {money(row.debt_amount)} за {row.debt_days}{' '}
                                                    дн.
                                                </span>
                                            )}
                                        </span>
                                    </button>
                                    {sheetButton(
                                        row.worker_id,
                                        row.full_name,
                                        'mx-2 mb-1 min-h-11 px-2 text-sm',
                                    )}
                                    {sheetRefusal(row.worker_id, 'px-4 pb-2')}
                                </li>
                            ))}
                        </ul>
                        <div className="tnum flex flex-col gap-0.5 border-t border-line px-4 py-3 text-sm">
                            {counted && (
                                <span className="font-semibold">
                                    Усього до виплати: {money(sums.debtAmount)}
                                </span>
                            )}
                            <span className="text-ink-muted">
                                Нараховано за {spanWord}: {money(sums.periodAmount)}
                            </span>
                        </div>
                    </div>
                )}

                {visible.length > 0 && (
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
                                    {days.map((iso, index) => (
                                        <th
                                            key={iso}
                                            className="w-7 px-0 py-2 text-center text-xs font-semibold whitespace-nowrap text-ink-muted"
                                        >
                                            {dayHeading(iso, index === 0)}
                                        </th>
                                    ))}
                                    <th className="px-3 py-2 text-right font-semibold whitespace-nowrap">
                                        За {spanWord}
                                    </th>
                                    {counted && (
                                        <th className="px-3 py-2 text-right font-semibold whitespace-nowrap">
                                            Борг
                                        </th>
                                    )}
                                </tr>
                            </thead>
                            <tbody>
                                {visible.map((row) => (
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
                                            {sheetButton(
                                                row.worker_id,
                                                row.full_name,
                                                'mt-0.5 -ml-1 flex px-1 py-0.5 text-xs',
                                            )}
                                            {sheetRefusal(
                                                row.worker_id,
                                                'mt-1 max-w-64 whitespace-normal',
                                            )}
                                        </td>
                                        {days.map((iso) => {
                                            const cell = row.cells[iso];
                                            const state = cell ? payStateOf(cell) : null;
                                            const look = state ? CELL_LOOK[state] : '';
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
                                            const said =
                                                cell && state
                                                    ? `${dayMonth(iso)}: ${cell.hours} год, ${money(cell.amount)}${CELL_WORDS[state]}`
                                                    : undefined;
                                            return (
                                                <td key={iso} className="px-0 py-1.5">
                                                    <div
                                                        className={`mx-auto h-5 w-5 rounded-sm ${look}`}
                                                        role={said ? 'img' : undefined}
                                                        aria-label={said}
                                                        title={
                                                            said
                                                                ? `${said}${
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
                                            {money(row.period_amount)}
                                        </td>
                                        {counted && (
                                            <td className="px-3 py-1.5 text-right whitespace-nowrap">
                                                {row.debt_days === 0 ? (
                                                    <span className="text-ink-muted">-</span>
                                                ) : (
                                                    <span className="font-semibold text-warning">
                                                        {money(row.debt_amount)}
                                                    </span>
                                                )}
                                            </td>
                                        )}
                                    </tr>
                                ))}
                            </tbody>
                            {/* The foot adds up the rows on screen, not the
                                plant: narrowed to the welders, it is what the
                                welders are owed — which is the question the
                                filter was set to answer. The plant's own
                                total stays in «Борг заводу» above. */}
                            <tfoot>
                                <tr className="tnum border-t-2 border-line">
                                    <th
                                        scope="row"
                                        className="sticky left-0 z-10 bg-surface px-3 py-2 text-left font-semibold whitespace-nowrap"
                                    >
                                        {/* «БХ-5»: with no date nothing is
                                            «до виплати» — the row then sums
                                            what the period earned, and says
                                            only that. */}
                                        {counted ? 'Усього до виплати' : 'Усього'}
                                    </th>
                                    <td colSpan={days.length} />
                                    <td className="px-3 py-2 text-right font-semibold whitespace-nowrap">
                                        {money(sums.periodAmount)}
                                    </td>
                                    {counted && (
                                        <td className="px-3 py-2 text-right font-semibold whitespace-nowrap">
                                            {sums.debtDays === 0 ? (
                                                <span className="text-ink-muted">-</span>
                                            ) : (
                                                <span className="text-warning">
                                                    {money(sums.debtAmount)}
                                                </span>
                                            )}
                                        </td>
                                    )}
                                </tr>
                            </tfoot>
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
                        canManageRates={canManageRates}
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
                    <DateField
                        label="Від:"
                        value={salaryStart}
                        onChange={(iso) => {
                            setSalaryStart(iso ?? '');
                            setSalaryError(null);
                        }}
                    />
                    <DateField
                        label="До:"
                        value={salaryEnd}
                        onChange={(iso) => {
                            setSalaryEnd(iso ?? '');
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
