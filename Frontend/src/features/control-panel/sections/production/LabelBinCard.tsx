import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Trash2 } from 'lucide-react';

import {
    productionApi,
    type DiscardedLabels,
    type ErasableLabels,
    type ErasedLabels,
    type LabelEraseBody,
} from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Badge, Button, Card, CardHeader, Skeleton, useConfirm } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { daysBeforeISO, daysInRange, formatFullDate, todayKyivISO } from '@/lib/date';
import { plural } from '@/lib/plural';
import { serialForPeople } from '@/lib/serial';
import { kyivDayClock } from './kyivClock';

/** The server's own ceiling, so the screen refuses before the request does. */
const MAX_DAYS = 92;

/** Accusative after a number: «повернути 1 етикетку», «2 етикетки», «5 етикеток». */
const labelsAcc = (n: number) => plural(n, 'етикетку', 'етикетки', 'етикеток');

/** «вона залишиться» / «вони залишаться» — the one agreement that moves here. */
const staysWord = (n: number) => (n === 1 ? 'вона залишиться' : 'вони залишаться');

/** A row of the bin, and of the tombstone: the shape the two lists share. */
type BinGroup = DiscardedLabels['groups'][number];
type BinnedRow = BinGroup['labels'][number];
type ErasedRow = ErasedLabels['labels'][number];

interface Preset {
    id: string;
    label: string;
    back: number;
}

const WEEK: Preset = { id: 'week', label: 'Тиждень', back: 6 };

/*
 * The bin keeps its own presets, wider than the printed card's and without
 * «Вчора»: a label lies here at least seven days before anything can erase it,
 * so a one-day window would show a list with nothing to decide about, and a
 * month is the span a brigadier actually clears.
 */
const PRESETS: Preset[] = [
    { id: 'today', label: 'Сьогодні', back: 0 },
    WEEK,
    { id: 'month', label: 'Місяць', back: 29 },
    { id: 'quarter', label: '92 дні', back: MAX_DAYS - 1 },
];

function rangeOf(preset: Preset): { start: string; end: string } {
    const today = todayKyivISO();
    return { start: daysBeforeISO(today, preset.back), end: today };
}

/**
 * What a sweep deliberately did not take, in the server's own two numbers.
 *
 * Each has its own repair, and neither is an error: a scanned label is a pack
 * somebody built, and an owed one is paper a run still has to finish. The
 * sentences are written here rather than in the backend because they are a
 * description of the screen's own two lists, not of a rule the write enforces.
 */
function residueLines(scanned: number, owed: number): string[] {
    const lines: string[] = [];
    if (scanned > 0) {
        lines.push(
            `${scanned} ${labelsAcc(scanned)} у цьому проміжку сканували — ${staysWord(scanned)} у «Викинутих».`,
        );
    }
    if (owed > 0) {
        lines.push(
            `${owed} ${labelsAcc(owed)} ${plural(owed, 'чекає', 'чекають', 'чекають')} на недодрукований запуск — спершу додрукуйте його кнопкою «Надрукувати решту».`,
        );
    }
    return lines;
}

/** One line of a list: the serial first, because that is what a person reads aloud. */
function LabelLine({ row, stamp }: { row: BinnedRow; stamp: string }) {
    return (
        <div className="flex min-w-0 flex-col gap-0.5">
            <div className="flex flex-wrap items-baseline gap-x-2">
                <span className="tnum text-sm font-semibold text-ink">
                    {serialForPeople(row.serial)}
                </span>
                <span className="min-w-0 break-words text-sm text-ink-muted">
                    {row.battery_name}
                </span>
            </div>
            <span className="text-xs text-ink-muted">{stamp}</span>
        </div>
    );
}

/** «надруковано 08.09 о 11:30, Іваненко» — where a label came from. */
function printedStamp(row: BinnedRow): string {
    const when = row.printed_at ? kyivDayClock(row.printed_at) : 'дата друку невідома';
    return row.worker_name ? `надруковано ${when}, ${row.worker_name}` : `надруковано ${when}`;
}

interface LabelBinCardProps {
    /** Whether this person holds `erase_labels` — rank 5 and up since «Х-1». */
    canErase: boolean;
}

/**
 * «Викинуті й стерті етикетки»: the bin under the printed card, and the
 * tombstone beside it («П-8», 20.09.2026).
 *
 * It is a card of its own rather than a third section of `PrintedLabelsCard`
 * because the two read different clocks. That card counts paper by the day it
 * was printed; this one lists labels by the day they were binned and erased,
 * and a single picker could only ever be right for one of them.
 *
 * The two acts are explained in full above their own buttons, because they are
 * not degrees of the same thing: the first is refusable at every bench and
 * undoable by anybody here, the second removes the row and cannot be undone by
 * anyone.
 */
export default function LabelBinCard({ canErase }: LabelBinCardProps) {
    const queryClient = useQueryClient();
    const confirm = useConfirm();

    const [preset, setPreset] = useState(WEEK.id);
    const [range, setRange] = useState(() => rangeOf(WEEK));
    const [swept, setSwept] = useState<string | null>(null);

    const inverted = range.end < range.start;
    const span = daysInRange(range.start, range.end);
    const tooLong = !inverted && span > MAX_DAYS;
    const rangeOk = !inverted && !tooLong;

    const bin = useQuery({
        queryKey: productionKeys.discarded(range.start, range.end),
        queryFn: () => productionApi.getDiscarded(range.start, range.end),
        enabled: rangeOk,
        staleTime: 30_000,
    });

    const erased = useQuery({
        queryKey: productionKeys.erased(range.start, range.end),
        queryFn: () => productionApi.getErased(range.start, range.end),
        enabled: rangeOk,
        staleTime: 30_000,
    });

    // Two dry runs, because the card offers two erases: one over the range on
    // screen, one over whatever the server itself considers old enough. Both
    // sit behind the right, so a viewer without it asks neither.
    const hereDry = useQuery({
        queryKey: productionKeys.erasable(range.start, range.end),
        queryFn: () => productionApi.getErasable(range.start, range.end),
        enabled: rangeOk && canErase,
        staleTime: 30_000,
    });

    const oldDry = useQuery({
        queryKey: productionKeys.erasable(),
        queryFn: () => productionApi.getErasable(),
        enabled: canErase,
        staleTime: 30_000,
    });

    // A sweep in either direction moves the bin, the tombstone, both dry runs
    // and the printed card above — and this card does not know which runs the
    // serials came from, so the whole prefix goes.
    const refresh = () => {
        void queryClient.invalidateQueries({ queryKey: productionKeys.all });
    };

    const restore = useMutation({
        mutationFn: (serials: string[]) => productionApi.restorePrinted(serials),
        onSuccess: (result) => {
            const n = result.restored ?? result.serials.length;
            setSwept(`Повернуто в роботу ${n} ${labelsAcc(n)}.`);
            refresh();
        },
    });

    const erase = useMutation({
        mutationFn: (body: LabelEraseBody) => productionApi.erasePrinted(body),
        onSuccess: (result) => {
            const n = result.erased ?? result.serials.length;
            setSwept(
                [
                    `Стерто назавжди ${n} ${labelsAcc(n)}.`,
                    ...residueLines(result.blocked_scanned, result.blocked_owed),
                ].join(' '),
            );
            refresh();
        },
    });

    const applyPreset = (next: Preset) => {
        setPreset(next.id);
        setRange(rangeOf(next));
        setSwept(null);
    };

    const setEdge = (edge: 'start' | 'end', value: string) => {
        if (!value) return;
        setPreset('custom');
        setRange((current) => ({ ...current, [edge]: value }));
        setSwept(null);
    };

    const askAndRestore = (serials: string[]) => {
        setSwept(null);
        restore.mutate(serials);
    };

    // The write is given the dry run's own ends, never the picker's: the server
    // clamps a range whose newest day is too young, and the erase must take
    // exactly what the confirm above it described.
    const askAndErase = async (dry: ErasableLabels) => {
        const n = dry.erasable;
        const confirmed = await confirm({
            title: `Стерти назавжди ${n} ${labelsAcc(n)}?`,
            message: [
                `Це етикетки, які викинули ${formatFullDate(dry.start)}–${formatFullDate(dry.end)} ` +
                    'і жодного разу не сканували. Їхні рядки зникнуть з бази: «Повернути» для них ' +
                    'більше не працюватиме, номери не відновлюються. У списку «Стерті» залишиться ' +
                    'запис про кожну — номер, виріб, день друку, хто викинув і хто стер, — тому ' +
                    '«надруковано» за ті дні не зміниться.',
                ...residueLines(dry.blocked_scanned, dry.blocked_owed),
            ].join(' '),
            confirmLabel: `Стерти ${n} ${labelsAcc(n)}`,
            danger: true,
            requireText: 'СТЕРТИ',
        });
        if (!confirmed) return;
        setSwept(null);
        erase.mutate({
            discarded_from: dry.start,
            discarded_to: dry.end,
            expected: dry.erasable,
        });
    };

    const sweeping = restore.isPending || erase.isPending;

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Trash2 size={16} aria-hidden="true" />
                        Викинуті й стерті етикетки
                    </span>
                }
                subtitle="Наклейки, яких ніхто не відсканував на збиранні. Викинуту можна повернути в роботу; стерта не повертається ніколи."
            />

            <div className="mb-4 flex flex-col gap-3 border-b border-line pb-4 lg:flex-row lg:items-center lg:justify-between">
                <div className="flex flex-wrap items-center gap-2">
                    <input
                        type="date"
                        aria-label="Початок періоду"
                        value={range.start}
                        onChange={(e) => setEdge('start', e.target.value)}
                        className="min-w-0 rounded-lg border border-line-strong bg-surface-raised/50 px-3 py-2 text-sm font-semibold text-ink outline-none transition-colors focus:border-accent"
                    />
                    <span className="text-ink-muted">—</span>
                    <input
                        type="date"
                        aria-label="Кінець періоду"
                        value={range.end}
                        onChange={(e) => setEdge('end', e.target.value)}
                        className="min-w-0 rounded-lg border border-line-strong bg-surface-raised/50 px-3 py-2 text-sm font-semibold text-ink outline-none transition-colors focus:border-accent"
                    />
                </div>
                <div className="flex flex-wrap gap-2">
                    {PRESETS.map((item) => (
                        <Button
                            key={item.id}
                            size="sm"
                            variant={preset === item.id ? 'primary' : 'secondary'}
                            onClick={() => applyPreset(item)}
                        >
                            {item.label}
                        </Button>
                    ))}
                </div>
            </div>

            <p className="mb-4 text-sm text-ink-muted">
                Період рахується за днем, коли етикетку викинули або стерли, а не за днем друку.
            </p>

            {inverted ? (
                <p role="alert" className="text-sm text-danger">
                    Кінець періоду раніший за початок. Поміняйте дати місцями.
                </p>
            ) : tooLong ? (
                <p role="alert" className="text-sm text-danger">
                    Проміжок довший за {MAX_DAYS} днів ({span}). Виберіть коротший проміжок або
                    відкрийте два.
                </p>
            ) : (
                <div className="flex flex-col gap-8">
                    {/* The sweep says what it did and stays there. A toast would
                        fade while the list under it is still being read. */}
                    {swept !== null && (
                        <p role="status" className="text-sm text-success">
                            {swept}
                        </p>
                    )}

                    {(restore.isError || erase.isError) && (
                        <p role="alert" className="text-sm font-semibold text-danger">
                            {stationErrorText(restore.error ?? erase.error)}
                        </p>
                    )}

                    <section className="flex flex-col gap-3">
                        <div className="flex flex-wrap items-baseline justify-between gap-2">
                            <h4 className="text-sm font-semibold text-ink">Викинуті</h4>
                            {bin.data && (
                                <span className="text-xs text-ink-muted tnum">
                                    {bin.data.shown < bin.data.total
                                        ? `показано ${bin.data.shown} з ${bin.data.total}`
                                        : `усього ${bin.data.total}`}
                                </span>
                            )}
                        </div>

                        <p className="text-sm text-ink-muted">
                            <span className="font-semibold text-ink">Викинути</span> — номер
                            лишається в базі з позначкою «викинуто», з датою та ім&apos;ям того, хто
                            викинув. Такий номер не приймає жоден стіл. Повернути номер у роботу
                            можна будь-коли кнопкою «Повернути» — доки його не стерли назавжди.
                        </p>

                        {bin.isPending ? (
                            <Skeleton lines={4} />
                        ) : bin.isError ? (
                            <div className="flex flex-col items-start gap-3 text-sm text-danger">
                                <span role="alert">{stationErrorText(bin.error)}</span>
                                <Button
                                    size="sm"
                                    variant="secondary"
                                    onClick={() => void bin.refetch()}
                                >
                                    Завантажити ще раз
                                </Button>
                            </div>
                        ) : bin.data.groups.length === 0 ? (
                            <p className="text-sm text-ink-muted">
                                За цей період нічого не викидали.
                            </p>
                        ) : (
                            <div className="flex flex-col gap-4">
                                {bin.data.groups.map((group) => (
                                    <BinSweep
                                        key={`${group.discarded_at ?? ''}|${group.discarded_by_name ?? ''}`}
                                        group={group}
                                        busy={sweeping}
                                        onRestore={askAndRestore}
                                    />
                                ))}
                            </div>
                        )}
                    </section>

                    <section className="flex flex-col gap-3 border-t border-line pt-6">
                        <div className="flex flex-wrap items-baseline justify-between gap-2">
                            <h4 className="text-sm font-semibold text-ink">Стерті назавжди</h4>
                            {erased.data && (
                                <span className="text-xs text-ink-muted tnum">
                                    {erased.data.shown < erased.data.total
                                        ? `показано ${erased.data.shown} з ${erased.data.total}`
                                        : `усього ${erased.data.total}`}
                                </span>
                            )}
                        </div>

                        <p className="text-sm text-ink-muted">
                            <span className="font-semibold text-ink">Стерти назавжди</span> — рядок
                            етикетки видаляють з бази. Номер не повертається ніколи. Стерти можна
                            лише те, що викинули понад 7 днів тому і жодного разу не сканували;
                            решта лишається у «Викинутих».
                        </p>

                        {canErase ? (
                            <div className="flex flex-col gap-2">
                                <EraseOffer
                                    dry={hereDry.data}
                                    loading={hereDry.isPending && rangeOk}
                                    label={(n) => `Стерти назавжди з цього списку (${n})`}
                                    busy={sweeping}
                                    onErase={askAndErase}
                                />
                                <EraseOffer
                                    dry={oldDry.data}
                                    loading={oldDry.isPending}
                                    label={(n) => `Стерти все, що старше 7 днів (${n})`}
                                    busy={sweeping}
                                    onErase={askAndErase}
                                />
                            </div>
                        ) : (
                            <p className="text-sm text-ink-muted">
                                Стирати назавжди можуть керівник зміни, директор і програміст.
                                Попросіть їх, або залиште етикетки у «Викинутих» — вони нікому не
                                заважають.
                            </p>
                        )}

                        {erased.isPending ? (
                            <Skeleton lines={3} />
                        ) : erased.isError ? (
                            <div className="flex flex-col items-start gap-3 text-sm text-danger">
                                <span role="alert">{stationErrorText(erased.error)}</span>
                                <Button
                                    size="sm"
                                    variant="secondary"
                                    onClick={() => void erased.refetch()}
                                >
                                    Завантажити ще раз
                                </Button>
                            </div>
                        ) : erased.data.labels.length === 0 ? (
                            <p className="text-sm text-ink-muted">
                                За цей період нічого не стирали.
                            </p>
                        ) : (
                            <ul className="flex max-h-[320px] flex-col overflow-y-auto">
                                {erased.data.labels.map((row) => (
                                    <li
                                        key={row.serial}
                                        className="border-t border-line py-2 first:border-t-0"
                                    >
                                        <LabelLine row={row} stamp={erasedStamp(row)} />
                                    </li>
                                ))}
                            </ul>
                        )}
                    </section>
                </div>
            )}
        </Card>
    );
}

/** «стерто 12.09 о 14:05, Петренко · викинув Іваненко 05.09 о 09:12 · передруків: 1» */
function erasedStamp(row: ErasedRow): string {
    const parts = [
        `стерто ${row.erased_at ? kyivDayClock(row.erased_at) : 'дата невідома'}${
            row.erased_by_name ? `, ${row.erased_by_name}` : ''
        }`,
    ];
    if (row.discarded_at) {
        parts.push(
            `викинуто ${kyivDayClock(row.discarded_at)}${
                row.discarded_by_name ? `, ${row.discarded_by_name}` : ''
            }`,
        );
    }
    parts.push(printedStamp(row));
    if (row.reprints > 0) parts.push(`передруків: ${row.reprints}`);
    return parts.join(' · ');
}

/**
 * One sweep of the bin, with its own «Повернути всі».
 *
 * The list is grouped because that is how it is undone: somebody cleared a
 * day's leftovers in one press, and the repair for a press is a press.
 */
function BinSweep({
    group,
    busy,
    onRestore,
}: {
    group: BinGroup;
    busy: boolean;
    onRestore: (serials: string[]) => void;
}) {
    const when = group.discarded_at ? kyivDayClock(group.discarded_at) : 'дата невідома';
    const who = group.discarded_by_name ?? 'картку видалено';

    return (
        <div className="rounded-lg border border-line p-3">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <div className="flex min-w-0 flex-wrap items-center gap-2">
                    <Badge tone="warning" size="sm">
                        Викинуто
                    </Badge>
                    <span className="text-sm text-ink">{when}</span>
                    <span className="text-sm text-ink-muted">· {who}</span>
                </div>
                <Button
                    size="sm"
                    variant="secondary"
                    disabled={busy}
                    onClick={() => onRestore(group.labels.map((row) => row.serial))}
                >
                    {`Повернути всі (${group.count})`}
                </Button>
            </div>

            <ul className="flex max-h-[280px] flex-col overflow-y-auto">
                {group.labels.map((row) => (
                    <li
                        key={row.serial}
                        className="flex items-center justify-between gap-3 border-t border-line py-2 first:border-t-0"
                    >
                        <LabelLine row={row} stamp={printedStamp(row)} />
                        <Button
                            size="sm"
                            variant="ghost"
                            disabled={busy}
                            onClick={() => onRestore([row.serial])}
                        >
                            Повернути
                        </Button>
                    </li>
                ))}
            </ul>
        </div>
    );
}

/**
 * One erase button, or the server's own sentence instead of it.
 *
 * A button that names a number it cannot act on is worse than no button: the
 * backend already writes why a range is refused — too young, or nothing old
 * enough in it — and that sentence names the date to wait for.
 */
function EraseOffer({
    dry,
    loading,
    label,
    busy,
    onErase,
}: {
    dry: ErasableLabels | undefined;
    loading: boolean;
    label: (n: number) => string;
    busy: boolean;
    onErase: (dry: ErasableLabels) => void | Promise<void>;
}) {
    if (loading) return <Skeleton lines={1} />;
    if (!dry) return null;
    if (dry.refusal) return <p className="text-sm text-ink-muted">{dry.refusal}</p>;
    if (dry.erasable === 0) return null;

    return (
        <div className="flex flex-col gap-1">
            <Button
                size="sm"
                variant="danger"
                disabled={busy}
                onClick={() => void onErase(dry)}
                className="self-start"
            >
                {label(dry.erasable)}
            </Button>
            {residueLines(dry.blocked_scanned, dry.blocked_owed).map((line) => (
                <span key={line} className="text-xs text-ink-muted">
                    {line}
                </span>
            ))}
        </div>
    );
}
