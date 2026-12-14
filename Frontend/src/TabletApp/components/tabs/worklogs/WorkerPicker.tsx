import { useState, useMemo } from 'react';
import { Users } from 'lucide-react';
import type { WorkerInfo } from '@/types';
import { Button, EmptyState, Input } from '@/components/ui';
import { compareWorkers, TRADE_GROUPS, tradeGroupOf } from '@/lib/roles';

/** The «show everything» tag, and the initial selection. */
const ALL_TAG = 'Усі';

/**
 * «Everybody the three trade tags do not claim.»
 *
 * It used to mean `handyman` and nothing else, so a preparator, a packer and
 * every post a director invented answered to no tag at all: three of the five
 * buttons hid them and the fourth did not admit them. Now it is the
 * complement, which is what the word on the button says.
 */
const OTHER_TAG = 'Інші';

/** «Show only the people I have already recorded something for today.» */
const RECORDED_TAG = 'З виробітком';

/** Today's figures for one worker, across every phase of the day. */
export interface WorkerDayTotals {
    good: number;
    defect: number;
}

interface WorkerPickerProps {
    workers: WorkerInfo[];
    selectedId: number | '';
    onSelect: (worker: WorkerInfo) => void;
    /** worker_id -> today's output. Absent while the shift is still loading. */
    totals?: Map<number, WorkerDayTotals>;
}

/** Step 1 of the output form: search, specialization tags, one card per worker. */
export default function WorkerPicker({ workers, selectedId, onSelect, totals }: WorkerPickerProps) {
    const [activeTag, setActiveTag] = useState<string>(ALL_TAG);
    const [query, setQuery] = useState('');

    const filteredWorkers = useMemo(() => {
        const needle = query.trim().toLowerCase();
        const activeGroup = TRADE_GROUPS.find((g) => g.processLabel === activeTag);

        // Sorted, which it never was: this grid took whatever order the
        // dashboard query happened to return, so the same worker sat in a
        // different place after every refetch — on the screen where output is
        // typed in, one wrong card at a time.
        const matched = workers.filter((w) => {
            if (activeTag === RECORDED_TAG) {
                const figures = totals?.get(w.id);
                if (!figures || (figures.good === 0 && figures.defect === 0)) return false;
            } else if (activeGroup) {
                // Membership, not a substring: `'senior_solderer'.includes('solderer')`
                // put every senior on the «Паяння» tag by accident while
                // «Стажер зварник» matched nothing at all. The server's
                // trade is read first («Л-2a»), the post lists after it.
                const group = tradeGroupOf(w.specialization, w.trade_group);
                if (group?.key !== activeGroup.key) return false;
            } else if (activeTag === OTHER_TAG && tradeGroupOf(w.specialization, w.trade_group)) {
                return false;
            }
            if (!needle) return true;
            // Payroll number as well as name: half the shop is «Шевченко», and
            // the number is what is printed on the label the foreman is holding.
            return (
                w.full_name.toLowerCase().includes(needle) ||
                (w.unique_code || '').toLowerCase().includes(needle)
            );
        });

        return matched.sort(compareWorkers);
    }, [workers, activeTag, query, totals]);

    return (
        <div className="flex flex-col gap-3">
            <span className="overline border-b border-surface-hover pb-2">1 · Працівник</span>

            {/* No autofocus, deliberately: on a tablet the keyboard would open
                over the grid this field exists to narrow down. */}
            <Input
                type="search"
                inputMode="search"
                aria-label="Пошук працівника за прізвищем або табельним номером"
                placeholder="Пошук: прізвище або номер…"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
            />

            {/* Five columns straight from two put «Зварювання» in a ~130px box on
                a 768 tablet; the intermediate step keeps every tag readable. */}
            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 gap-2">
                {[ALL_TAG, ...TRADE_GROUPS.map((g) => g.processLabel), OTHER_TAG, RECORDED_TAG].map(
                    (label) => (
                        <Button
                            key={label}
                            size="md"
                            aria-pressed={activeTag === label}
                            variant={activeTag === label ? 'primary' : 'secondary'}
                            onClick={() => setActiveTag(label)}
                        >
                            {label}
                        </Button>
                    ),
                )}
            </div>

            {/* «Нікого не знайдено» with a reset button underneath is the
                wrong thing to say when there is nobody to find: on a panel
                opened before anyone has been registered it offers to clear a
                search that is already empty (C-15). */}
            {filteredWorkers.length === 0 ? (
                <EmptyState
                    icon={<Users size={20} aria-hidden="true" />}
                    title={workers.length === 0 ? 'Бригади ще немає' : 'Нікого не знайдено'}
                    description={
                        workers.length === 0
                            ? 'За зміною ще нікого не закріплено. Додайте працівника у вкладці «Штат» — він одразу з’явиться тут.'
                            : 'Ні прізвище, ні табельний номер не збіглися з пошуком — або людину ховає тег зверху.'
                    }
                    action={
                        workers.length > 0 ? (
                            <Button
                                size="md"
                                variant="secondary"
                                onClick={() => {
                                    setQuery('');
                                    setActiveTag(ALL_TAG);
                                }}
                            >
                                Скинути пошук
                            </Button>
                        ) : undefined
                    }
                />
            ) : (
                /* One column on a phone. Two cards of ~170px each turned
                   every surname into «Кравченк…», and this is the grid that
                   decides whose month the next row counts into — half the shop
                   shares a surname, and the half of a name that is cut off is the
                   half that tells them apart («Л-3»).
                   From `sm` up a card is never narrower than 15rem and there
                   are never more than four per row: four fixed columns beside
                   the sidebar at 1024 left ≈ 40 px for the name and broke it
                   letter by letter (night smoke, FAIL 4). The tablet gets
                   fewer cards per row; 1440 keeps its four. */
                <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-[repeat(auto-fill,minmax(max(15rem,calc(25%_-_0.5rem)),1fr))]">
                    {filteredWorkers.map((w: WorkerInfo) => {
                        const figures = totals?.get(w.id);
                        return (
                            <Button
                                key={w.id}
                                variant={selectedId === w.id ? 'success' : 'secondary'}
                                onClick={() => onSelect(w)}
                                className="h-auto! flex-row items-center justify-between gap-2 py-3 text-left text-sm leading-tight"
                            >
                                {/* The number the label in his hand is printed
                                    with, first and never wrapped. `opacity` and
                                    not `text-ink-muted`: the selected card is
                                    solid green, and a muted ink token on it is
                                    unreadable. */}
                                {w.unique_code && (
                                    <span className="tnum shrink-0 text-xs opacity-70">
                                        № {w.unique_code}
                                    </span>
                                )}
                                {/* Wrapped between words (`break-normal`, never
                                    inside one), two lines at most; a longer
                                    name ends in «…» and the whole of it is
                                    in `title`. */}
                                <span
                                    title={w.full_name}
                                    className="line-clamp-2 min-w-0 flex-1 break-normal"
                                >
                                    {w.full_name}
                                </span>
                                {/* Today's figures on the card the foreman is
                                    about to tap: the panel could not answer
                                    «кого я вже записав» without scrolling to
                                    the history at the bottom of the screen. */}
                                {figures && (figures.good > 0 || figures.defect > 0) && (
                                    <span className="tnum flex shrink-0 items-center gap-1.5 text-xs font-semibold">
                                        <span className="text-success">{figures.good} шт</span>
                                        {figures.defect > 0 && (
                                            <span className="text-danger">
                                                −{figures.defect} брак
                                            </span>
                                        )}
                                    </span>
                                )}
                            </Button>
                        );
                    })}
                </div>
            )}
        </div>
    );
}
