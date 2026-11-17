import { useId, useState } from 'react';

import { boardCell, clockLines } from '@/features/production/normClock';
import type { DashboardPerson, ProductionDashboard } from '@/api/production.api';
import type { NormBalanceSummary } from '@/api/productionCharts.api';
import { Badge } from '@/components/ui';
import { creditTitle, creditTotal, signed } from '@/features/production/credit';
import { EVENT_STAGE_LABELS } from '@/features/production/stageLabels';
import { balanceDays, balanceTone } from '@/features/production/normBalance';
import { perPack, TEMPO_FAMILY_LABELS } from '@/features/production/tempo';
import { formatFullDate, todayLocalISO } from '@/lib/date';
import { plural } from '@/lib/plural';
import { idleText } from './idle';
import NormBar from './NormBar';
import { kyivClock } from './kyivClock';
import UnattributedRuns from './UnattributedRuns';

/** A person's day, in the order a pack meets it. */
const COUNTED = ['printed', 'assembled', 'welded', 'soldered', 'checked', 'defects'] as const;
type Column = (typeof COUNTED)[number];

/**
 * A column's figure for one person.
 *
 * «Перевірено» is what a tester's hands did — both verdicts, ok and defect
 * alike. «Брак» is the defects found in this person's OWN work («П-5», owner
 * 26.09.2026): until then the column counted the tester's defect verdicts, so
 * a welder's row read «—» however many of his packs failed.
 */
function figure(person: DashboardPerson, column: Column): number {
    switch (column) {
        case 'checked':
            return person.counts.tested_ok + person.counts.tested_defect;
        case 'defects':
            return person.defects_made ?? 0;
        default:
            return person.counts[column];
    }
}

/**
 * The column headings.
 *
 * The five scan stages keep their one Ukrainian word from `EVENT_STAGE_LABELS`
 * — this board and the station must not call a stage by two names.
 * «Надруковано» is spelled here because minting a label is not a scan stage
 * and has no row in that map. It said «Зібрано» until 19.09.2026, when the
 * owner read that word over printed stickers; since «П-1» (20.09.2026) the
 * word is back where it belongs, on the assembly scan beside it, and the two
 * columns stand next to each other on purpose — paper printed, packs built.
 */
const COLUMN_LABELS: Record<Column, string> = {
    printed: 'Надруковано',
    assembled: EVENT_STAGE_LABELS.assembled,
    welded: EVENT_STAGE_LABELS.welded,
    soldered: EVENT_STAGE_LABELS.soldered,
    checked: 'Перевірено',
    defects: 'Брак',
};

interface PeopleBoardProps {
    people: DashboardPerson[];
    /** The board's day — «Нічиї скани» reads the same one («КЯ-13»). */
    day?: string | undefined;
    /**
     * correct_production: «Не зараховано нікому» opens «Нічиї скани», where a
     * run of them is credited to a person («КЯ-13»). Without it the line is text.
     */
    canCorrect?: boolean;
    /** Scans on the day that nobody was bound for — credited to no one. */
    unattributed: number;
    /**
     * Today's idle count and the threshold it was measured against («Р-18»).
     * Null or absent on a past day: a silence that ended yesterday is not
     * something a foreman can walk over and ask about.
     */
    idle?: ProductionDashboard['idle'];
    /** Defects found on the day that name nobody («П-5»). */
    defectsUnattributed?: number;
    /**
     * «КЯ-5»: each person's norm balance over the unpaid days of the window
     * ending on the board's day, by worker id. Absent while it loads or when
     * the read failed — the column then says «—», never a zero.
     */
    balances?: Map<number, NormBalanceSummary> | undefined;
}

const TONE_CLASS = { danger: 'text-danger', success: 'text-success', muted: 'text-ink-muted' };

/** The «Баланс» cell: ± days, one decimal; the sentence and the first unpaid day on hover. */
function BalanceCell({ balance }: { balance: NormBalanceSummary | undefined }) {
    if (balance?.balance_days === undefined || balance.balance_days === null) {
        return (
            <td
                className="tnum px-3 py-2 text-right"
                title="За неоплачені дні місяця немає днів з нормою"
            >
                <span className="text-ink-subtle">—</span>
            </td>
        );
    }
    const since = balance.since ? `з ${formatFullDate(balance.since)}: ` : '';
    return (
        <td
            className={`tnum px-3 py-2 text-right font-semibold ${TONE_CLASS[balanceTone(balance.balance_days)]}`}
            title={`${since}${balance.text ?? ''}${balance.reset_note ? ` (${balance.reset_note})` : ''}`}
        >
            {balanceDays(balance.balance_days)}
        </td>
    );
}

/**
 * Who scanned what on the chosen day («З-8»).
 *
 * One row per person with the counts of their own day and one norm bar.
 * The bar is the server's single figure for the day, welding and soldering
 * blended: whether it should be one bar per task is an open owner question,
 * and the board draws what the API gives rather than splitting it here.
 *
 * Manual events are not in these counts (a defect marked at a desk belongs to
 * the desk's user, not to a table), so a row agrees with the person's own
 * «Сканування» tab.
 *
 * «Надруковано» carries no norm and feeds no bar: there is no norm for
 * printing, and a figure under a bar that cannot move would read as a target
 * missed. Nor is it work — it is how many labels this person minted.
 */
export default function PeopleBoard({
    people,
    day,
    canCorrect = false,
    unattributed,
    idle,
    defectsUnattributed = 0,
    balances,
}: PeopleBoardProps) {
    const [runsOpen, setRunsOpen] = useState(false);
    const runsId = useId();
    return (
        <div className="flex flex-col gap-3">
            {people.length === 0 ? (
                <p className="text-sm text-ink-muted">
                    За цей день жоден працівник не закріпився за столом.
                </p>
            ) : (
                <div className="max-h-[480px] overflow-auto rounded-md border border-line">
                    <table className="w-full min-w-[880px] border-collapse text-sm">
                        <thead className="sticky top-0 z-10 bg-surface-raised">
                            <tr className="text-left text-xs uppercase tracking-wide text-ink-muted">
                                <th scope="col" className="px-3 py-2 font-semibold">
                                    Працівник
                                </th>
                                {COUNTED.map((stage) => (
                                    <th
                                        key={stage}
                                        scope="col"
                                        className="px-3 py-2 text-right font-semibold"
                                    >
                                        {COLUMN_LABELS[stage]}
                                    </th>
                                ))}
                                {/* «КЯ-3»: the scans above are what the person
                                    scanned; this is what the day is worth — a
                                    pass-through weld is a scan and no credit. */}
                                <th
                                    scope="col"
                                    className="px-3 py-2 text-right font-semibold"
                                    title="Перші сканування і переробки, мінус брак у роботі цієї людини, знайдений за день"
                                >
                                    Зараховано
                                </th>
                                <th scope="col" className="px-3 py-2 text-right font-semibold">
                                    Темп
                                </th>
                                <th scope="col" className="px-3 py-2 font-semibold">
                                    Норма
                                </th>
                                <th scope="col" className="px-3 py-2 text-right font-semibold">
                                    До норми
                                </th>
                                <th
                                    scope="col"
                                    className="px-3 py-2 text-right font-semibold"
                                    title="Недобір і перевиконання норми за неоплачені дні останнього місяця"
                                >
                                    Баланс
                                </th>
                                <th scope="col" className="px-3 py-2 text-right font-semibold">
                                    Останній скан
                                </th>
                            </tr>
                        </thead>
                        <tbody>
                            {people.map((person, index) => (
                                <tr
                                    // A hidden person below the stealth gate has no id («КЯ-13»).
                                    key={person.worker_id ?? `hidden:${index}`}
                                    className="border-t border-line"
                                >
                                    <th scope="row" className="px-3 py-2 text-left font-normal">
                                        <span className="flex min-w-0 flex-col">
                                            <span className="truncate font-semibold text-ink">
                                                {person.full_name}
                                            </span>
                                            <span className="truncate text-xs text-ink-muted">
                                                {[person.post_label, person.workplace_code]
                                                    .filter(Boolean)
                                                    .join(', ') || 'Без посади'}
                                            </span>
                                            {/* The server marks only a person
                                                sitting at a table past the
                                                threshold, today; everybody else
                                                carries null and draws nothing. */}
                                            {person.idle_minutes != null && (
                                                <span className="mt-1">
                                                    <Badge tone="warning" size="sm">
                                                        {`простій ${idleText(person.idle_minutes)}`}
                                                    </Badge>
                                                </span>
                                            )}
                                        </span>
                                    </th>
                                    {COUNTED.map((column) => {
                                        const value = figure(person, column);
                                        return (
                                            <td
                                                key={column}
                                                className={`tnum px-3 py-2 text-right ${
                                                    column === 'defects' && value > 0
                                                        ? 'font-semibold text-danger'
                                                        : 'text-ink'
                                                }`}
                                            >
                                                {value > 0 ? (
                                                    value
                                                ) : (
                                                    <span className="text-ink-subtle">—</span>
                                                )}
                                            </td>
                                        );
                                    })}
                                    {person.credit ? (
                                        <td
                                            className={`tnum px-3 py-2 text-right ${
                                                creditTotal(person.credit) < 0
                                                    ? 'font-semibold text-danger'
                                                    : 'text-ink'
                                            }`}
                                            title={creditTitle(person.credit)}
                                        >
                                            {creditTotal(person.credit) !== 0 ||
                                            person.credit.debits > 0 ? (
                                                signed(creditTotal(person.credit))
                                            ) : (
                                                <span className="text-ink-subtle">—</span>
                                            )}
                                        </td>
                                    ) : (
                                        <td className="px-3 py-2 text-right">
                                            <span className="text-ink-subtle">—</span>
                                        </td>
                                    )}
                                    {/* «П-6»: the median, never a mean — a lunch
                                        moves it by nothing. Under two intervals the
                                        server sends null and the cell says why. */}
                                    <td
                                        className="tnum px-3 py-2 text-right text-ink"
                                        title={
                                            person.tempo
                                                ? `${TEMPO_FAMILY_LABELS[person.tempo.stage]}: медіана з ${person.tempo.n} ${plural(
                                                      person.tempo.n,
                                                      'проміжку',
                                                      'проміжків',
                                                      'проміжків',
                                                  )} між сканами`
                                                : 'Замало сканів поспіль, щоб порахувати темп'
                                        }
                                    >
                                        {person.tempo ? (
                                            perPack(person.tempo.median_seconds)
                                        ) : (
                                            <span className="text-ink-subtle">—</span>
                                        )}
                                    </td>
                                    <td className="px-3 py-2">
                                        <NormBar
                                            percent={person.norm.percent}
                                            withoutNorm={person.norm.without_norm}
                                        />
                                    </td>
                                    {/* «У-5»: what is left at the person's own
                                        tempo; the sentence behind it on hover. */}
                                    <td
                                        className="tnum px-3 py-2 text-right text-ink"
                                        title={
                                            person.norm.clock
                                                ? clockLines(person.norm.clock, false).main
                                                : !day || day === todayLocalISO()
                                                  ? 'Сьогодні ще не сканував'
                                                  : 'Того дня не сканував'
                                        }
                                    >
                                        {boardCell(person.norm.clock)}
                                    </td>
                                    <BalanceCell
                                        balance={
                                            person.worker_id === null
                                                ? undefined
                                                : balances?.get(person.worker_id)
                                        }
                                    />
                                    <td className="tnum px-3 py-2 text-right text-ink-muted">
                                        {kyivClock(person.last_scan_at)}
                                    </td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            )}

            {/* The share of the day that went to nobody. It is the number the
                pilot is judged on — a table nobody bound is output nobody is
                paid for — so it sits under the board, not in a tooltip. */}
            {unattributed > 0 && canCorrect && day ? (
                <div className="flex flex-col gap-2">
                    {/* «КЯ-13»: the cause is told, and the repair is one click away. */}
                    <button
                        type="button"
                        aria-expanded={runsOpen}
                        aria-controls={runsId}
                        onClick={() => setRunsOpen((was) => !was)}
                        className="min-h-11 self-start text-left text-sm text-warning underline underline-offset-2 hover:text-ink md:min-h-0"
                    >
                        {`Не зараховано нікому: ${unattributed} · за столами…`}
                    </button>
                    {runsOpen && (
                        <div id={runsId}>
                            <UnattributedRuns day={day} />
                        </div>
                    )}
                </div>
            ) : (
                unattributed > 0 && (
                    <p className="text-sm text-warning">
                        Не зараховано нікому: {unattributed} — на столі ніхто не був закріплений.
                    </p>
                )
            )}

            {/* A defect the tester could not trace to a stage, or traced to
                work nobody was bound for. Said, not hidden: it is a defect
                with no name on it, and the column above cannot hold it. */}
            {defectsUnattributed > 0 && (
                <p className="text-sm text-warning">
                    {`Брак без винуватця: ${defectsUnattributed} — етап не вказано або стіл не був закріплений.`}
                </p>
            )}

            {/* Nothing at zero: «0 людей без сканувань» is a line that says
                nothing happened, and the board already says that. */}
            {idle && idle.count > 0 && (
                <p className="text-sm text-warning">
                    {`Без сканувань понад ${idleText(idle.after_minutes)}: ${idle.count} ${plural(
                        idle.count,
                        'людина',
                        'людини',
                        'людей',
                    )} за столами.`}
                </p>
            )}
        </div>
    );
}
