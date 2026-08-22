import { useState, useMemo } from 'react';
import type { WorkerInfo } from '@/types';
import { Button, Input } from '@/components/ui';
import { compareWorkers } from '@/lib/roles';

// Label and filter are separate fields on purpose: the label used to BE the
// key, so shouting it in caps was load-bearing and the caps could not be
// dropped without breaking the filter.
const WORKER_TAGS: { label: string; spec: string | null }[] = [
    { label: 'Усі', spec: null },
    { label: 'Паяння', spec: 'solderer' },
    { label: 'Зварювання', spec: 'welder' },
    { label: 'Збірка', spec: 'assembler' },
    { label: 'Інші', spec: 'handyman' },
];

/** The «show everything» tag, and the initial selection. */
const ALL_TAG = 'Усі';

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
        const specNeedle = WORKER_TAGS.find((t) => t.label === activeTag)?.spec;

        // Sorted, which it never was: this grid took whatever order the
        // dashboard query happened to return, so the same worker sat in a
        // different place after every refetch — on the screen where output is
        // typed in, one wrong card at a time.
        const matched = workers.filter((w) => {
            if (activeTag === RECORDED_TAG) {
                const figures = totals?.get(w.id);
                if (!figures || (figures.good === 0 && figures.defect === 0)) return false;
            } else if (specNeedle && !(w.specialization || '').includes(specNeedle)) {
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
                {[...WORKER_TAGS.map((t) => t.label), RECORDED_TAG].map((label) => (
                    <Button
                        key={label}
                        size="sm"
                        aria-pressed={activeTag === label}
                        variant={activeTag === label ? 'primary' : 'secondary'}
                        onClick={() => setActiveTag(label)}
                    >
                        {label}
                    </Button>
                ))}
            </div>

            {filteredWorkers.length === 0 ? (
                <div className="mt-2 flex flex-col items-center gap-3 rounded-lg border border-dashed border-surface-hover bg-canvas p-6">
                    <span className="text-sm font-semibold text-ink-muted">Нікого не знайдено</span>
                    <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => {
                            setQuery('');
                            setActiveTag(ALL_TAG);
                        }}
                    >
                        Скинути пошук
                    </Button>
                </div>
            ) : (
                <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-2 mt-2">
                    {filteredWorkers.map((w: WorkerInfo) => {
                        const figures = totals?.get(w.id);
                        return (
                            <Button
                                key={w.id}
                                variant={selectedId === w.id ? 'success' : 'secondary'}
                                onClick={() => onSelect(w)}
                                className="h-auto flex-col items-start gap-1 py-3 text-left text-sm leading-tight"
                            >
                                <span className="w-full truncate">{w.full_name}</span>
                                {/* Today's figures on the card the foreman is
                                    about to tap: the panel could not answer
                                    «кого я вже записав» without scrolling to
                                    the history at the bottom of the screen. */}
                                {figures && (figures.good > 0 || figures.defect > 0) && (
                                    <span className="tnum flex w-full items-center gap-1.5 text-xs font-semibold">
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
