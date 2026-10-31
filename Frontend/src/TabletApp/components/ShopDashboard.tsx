import { useQuery } from '@tanstack/react-query';
import { useEffect, useMemo, useState } from 'react';
import { ShieldCheck, Trophy, User } from 'lucide-react';
import { publicApi } from '@/api/public.api';
import { publicKeys } from '@/api/queryKeys';

/** How many leaderboard slots the screen reserves, loaded or not. */
const LEADER_SLOTS = 5;

/**
 * Scrap share thresholds for the quality tile, worst first.
 *
 * The colour is on the figure, not on the tile: a filled panel would need a
 * foreground that works on amber in both themes, and every candidate token
 * fails the contrast check in one of them. These three are the text tokens the
 * palette already guarantees against `bg-surface`.
 */
const QUALITY_BANDS = [
    { from: 10, ink: 'text-danger' },
    { from: 5, ink: 'text-warning' },
    { from: 0, ink: 'text-success' },
] as const;

/**
 * The three states of the shop banner, each with its own foreground.
 *
 * The colour used to be one token reused for both roles: the pill got
 * `bg-success` and the heading got the same token with `bg-` swapped for `text-`
 * by string surgery. That renders green text on a green pill -- the largest
 * element on the wall display, showing whether the shop is running, was a blank
 * coloured bar. It had been like that in production, and axe's contrast rule
 * passed it, so nothing caught it but a screenshot.
 */
const STATUS = {
    loading: { label: 'Оновлення даних…', surface: 'bg-line-strong', ink: 'text-ink' },
    active: { label: 'Виробництво активне', surface: 'bg-success', ink: 'text-on-accent' },
    closed: { label: 'Зміну закрито', surface: 'bg-danger-solid', ink: 'text-white' },
} as const;

const STATUS_LABELS = Object.values(STATUS).map((s) => s.label);

/**
 * The scanned day in four figures («З-8»), in the order a pack meets the stages.
 *
 * Aggregates only, on purpose: who scanned what is the foreman's board,
 * behind a right, and a percent league of named people on a wall is the one
 * thing this screen must not become. The public route carries no names, so
 * the tile row could not show one if it tried.
 *
 * «Зібрано» counted labels minted today and was taken off this wall on
 * 19.09.2026 («П-0») because paper is not output. It is back since «П-1»
 * (20.09.2026) counting assembly scans — work somebody did — and for the
 * first week it reads low while the racks built before the change drain
 * through the line.
 */
const PRODUCTION_TILES = [
    { key: 'assembled', label: 'Зібрано' },
    { key: 'welded', label: 'Зварено' },
    { key: 'soldered', label: 'Спаяно' },
    { key: 'ready', label: 'Готово сьогодні' },
] as const;

/**
 * Renders one label but reserves the width of the longest.
 *
 * All candidates occupy the same grid cell, so the cell is as wide as the widest
 * and the visible one never resizes it. `ЗМІНУ ЗАКРИТО` becoming
 * `ВИРОБНИЦТВО АКТИВНЕ` when the first poll lands was a ~200 px horizontal jump
 * of a 96 px-tall banner, and the single largest contributor to this screen's
 * 0.248 CLS.
 *
 * `visibility: hidden` rather than `display: none` on purpose: it keeps the box
 * for measurement and still leaves the text out of the accessibility tree. It
 * also means adding a fourth status cannot reintroduce the shift.
 */
function ReservedLabel({
    options,
    active,
    className,
}: {
    options: readonly string[];
    active: string;
    className?: string;
}) {
    return (
        <span className="grid">
            {options.map((option) => (
                <span
                    key={option}
                    className={`col-start-1 row-start-1 ${className ?? ''} ${option === active ? '' : 'invisible'}`}
                >
                    {option}
                </span>
            ))}
        </span>
    );
}

/**
 * The wall clock, isolated on purpose.
 *
 * It ticks every second, and it used to sit in `ShopDashboard`'s own state --
 * so once a second the whole TV screen re-rendered: the leaderboard, every
 * shift row, the countdown. A component that owns the ticking state re-renders
 * alone, and the rest of the screen only redraws when the data actually changes.
 *
 * `tabular-nums` is not cosmetic here: with proportional digits a 72 px clock
 * changes width as the numbers change, which is a layout shift once a second for
 * as long as the screen is up.
 */
function ShopClock() {
    const [now, setNow] = useState(() => new Date());

    useEffect(() => {
        const timer = setInterval(() => setNow(new Date()), 1000);
        return () => clearInterval(timer);
    }, []);

    return (
        <span className="text-7xl font-semibold text-accent-text tracking-tighter tnum">
            {now.toLocaleTimeString('uk-UA', {
                hour: '2-digit',
                minute: '2-digit',
                second: '2-digit',
            })}
        </span>
    );
}

/** Same reasoning as ShopClock: minute resolution, so it ticks once a minute. */
function ShiftCountdown() {
    const [now, setNow] = useState(() => new Date());

    useEffect(() => {
        const timer = setInterval(() => setNow(new Date()), 30_000);
        return () => clearInterval(timer);
    }, []);

    const end = new Date(now);
    end.setHours(18, 0, 0, 0);
    if (now >= end) return <>00:00</>;

    const diff = end.getTime() - now.getTime();
    const h = Math.floor(diff / (1000 * 60 * 60));
    const m = Math.floor((diff / (1000 * 60)) % 60);
    return <>{`${h}г ${m}хв`}</>;
}

/**
 * One leaderboard slot.
 *
 * The row's height comes from the 64 px rank badge, which is taller than any
 * text it contains, so a placeholder row and a filled row are exactly the same
 * size by construction rather than by a measured magic number. That is what lets
 * the list swap from loading to loaded without moving anything.
 */
/**
 * One line of the board: a name and the day's two counts.
 *
 * They are two different questions about one person and they disagree all day
 * on purpose — the label is printed before the battery is built, the work is
 * written up after it. The shop read the printed figure as «скільки зробив»
 * for years because it was the only number on the wall. Both are here now,
 * each under its own word (owner decision, 22.08.2026), and «Друк» keeps the
 * large type because it is the one that moves while a batch is running.
 */
function LeaderRow({
    rank,
    name,
    printed,
    made,
}: {
    rank: number;
    name?: string;
    printed?: number;
    made?: number;
}) {
    const pending = name === undefined;

    return (
        <div className="flex shrink-0 items-center justify-between gap-4 rounded-2xl border border-line-strong bg-surface p-6">
            <div className="flex min-w-0 items-center gap-6">
                <div
                    className={`flex h-16 w-16 shrink-0 items-center justify-center rounded-full bg-surface-raised text-3xl font-semibold tnum ${rank <= 3 ? 'text-accent-text' : 'text-ink-muted'}`}
                >
                    #{rank}
                </div>
                {pending ? (
                    <div className="h-9 w-64 animate-pulse rounded-lg bg-line-strong" />
                ) : (
                    <h3 className="truncate text-3xl font-semibold text-ink">{name}</h3>
                )}
            </div>
            {pending ? (
                <div className="h-12 w-40 shrink-0 animate-pulse rounded-lg bg-line-strong" />
            ) : (
                <div className="flex shrink-0 items-end gap-8">
                    <div className="text-right">
                        <div className="text-base tracking-[0.08em] uppercase font-semibold text-ink-subtle">
                            Друк
                        </div>
                        <div className="text-6xl font-semibold text-accent-text tnum">
                            {printed} <span className="text-2xl text-ink-subtle">шт</span>
                        </div>
                    </div>
                    <div className="text-right">
                        <div className="text-base tracking-[0.08em] uppercase font-semibold text-ink-subtle">
                            Записано
                        </div>
                        <div className="text-4xl font-semibold text-ink-muted tnum">
                            {made} <span className="text-xl text-ink-subtle">шт</span>
                        </div>
                    </div>
                </div>
            )}
        </div>
    );
}

export default function ShopDashboard() {
    // The TV calls the public routes: they return only a name and a counter.
    // A hardcoded admin-code used to sit here, which shipped in the bundle
    // and gave full API access to anyone who opened DevTools.
    const { data: leaderboard = [], isPending: leaderboardPending } = useQuery({
        queryKey: publicKeys.leaderboard(),
        queryFn: () => publicApi.getLeaderboard(),
        refetchInterval: 15000,
    });

    const { data: liveShifts = [], isPending: shiftsPending } = useQuery({
        queryKey: publicKeys.liveShifts(),
        queryFn: () => publicApi.getLiveShifts(),
        refetchInterval: 15000,
    });

    // Slower than the other two on purpose: the figure moves in single
    // percentage points over a whole shift, and a wall display that repaints a
    // number nobody saw change is just flicker.
    const { data: quality } = useQuery({
        queryKey: publicKeys.qualityToday(),
        queryFn: () => publicApi.getQualityToday(),
        refetchInterval: 60000,
    });

    // Between the two above: the counts move with every scan, but the route
    // is public and rate-limited, and half a minute is still «now» from
    // across the shop.
    const { data: production } = useQuery({
        queryKey: publicKeys.productionToday(),
        queryFn: () => publicApi.getProductionToday(),
        refetchInterval: 30000,
    });

    // Sorted inside useMemo and on a copy: .sort() mutates the array in place,
    // and this is the very object sitting in the React Query cache.
    const topWorkers = useMemo(
        () => [...leaderboard].sort((a, b) => b.today_total - a.today_total).slice(0, LEADER_SLOTS),
        [leaderboard],
    );
    const activeShifts = useMemo(
        () => liveShifts.filter((s) => s.status !== 'closed' && s.status !== 'exported'),
        [liveShifts],
    );

    const built = (quality?.good ?? 0) + (quality?.defect ?? 0);
    const qualityBand =
        QUALITY_BANDS.find((band) => (quality?.defect_rate ?? 0) >= band.from) ?? QUALITY_BANDS[2];

    // "Shift closed" is a claim about the factory, and until the first poll
    // answers we do not know it. Asserting it and then correcting it a moment
    // later is both a layout shift and, on a wall display, a lie.
    const status = shiftsPending
        ? STATUS.loading
        : activeShifts.length > 0
          ? STATUS.active
          : STATUS.closed;

    return (
        // h-screen with min-h-0 on the flex children, not min-h-screen.
        //
        // min-h-screen let the content grow past the viewport, and flex items
        // default to min-height:auto so they refuse to shrink below their
        // content -- the page scrolled and the "Кінець зміни через" panel sat
        // permanently half off the bottom of a screen nobody can scroll.
        <div
            data-screen="tv"
            className="flex h-screen flex-col overflow-hidden bg-canvas p-8 font-sans text-ink"
        >
            {/* HEADER: clock and status banner */}
            <header className="mb-8 flex shrink-0 items-center justify-between gap-8 rounded-3xl border border-surface bg-canvas p-6 shadow-2xl">
                <div className="flex min-w-0 flex-col">
                    <span className="text-2xl font-semibold tracking-tight text-ink-muted">
                        Прометея — дашборд цеху
                    </span>
                    <ShopClock />
                </div>

                <div
                    className={`flex shrink-0 items-center gap-6 rounded-2xl px-10 py-6 ${status.surface}`}
                >
                    {/* bg-current so the dot takes the foreground colour: it used to
                        take the same token as the pill and was invisible too. Static
                        since P-39: the colour already says the state, and a pulse
                        on a screen that is always on reads as an alarm. */}
                    <div className={`h-3 w-3 shrink-0 rounded-full bg-current ${status.ink}`} />
                    <h1 className={`text-3xl font-semibold ${status.ink}`}>
                        <ReservedLabel options={STATUS_LABELS} active={status.label} />
                    </h1>
                </div>
            </header>

            {/* TODAY'S SCANS — one row, four counts, no names. shrink-0 and a
                fixed type size, so the row costs the leaderboard the same
                height loaded or not; «—» until the first answer, never a
                zero the plant did not produce. */}
            <section
                aria-label="Виробництво сьогодні"
                className="mb-8 grid shrink-0 grid-cols-4 gap-6"
            >
                {PRODUCTION_TILES.map((tile) => (
                    <div
                        key={tile.key}
                        className="flex items-baseline justify-between gap-4 rounded-2xl border border-line-strong bg-surface px-6 py-4"
                    >
                        <span className="text-xl font-semibold text-ink-subtle">{tile.label}</span>
                        <span className="text-5xl font-semibold tnum text-ink">
                            {production ? production[tile.key] : '—'}
                        </span>
                    </div>
                ))}
            </section>

            <div className="flex min-h-0 flex-1 gap-8">
                {/* LEFT COLUMN: leaderboard */}
                <section className="flex min-h-0 flex-1 flex-col rounded-3xl border border-surface bg-canvas p-8 shadow-2xl">
                    {/* .overline is 11 px — unreadable from across the shop, so the
                        overline treatment is written out at TV scale literally. */}
                    <h2 className="mb-2 flex shrink-0 items-center gap-4 text-base tracking-[0.08em] uppercase font-semibold text-ink-subtle">
                        <Trophy size={28} aria-hidden="true" />
                        Лідери дня
                    </h2>
                    {/* The board is ordered by what was printed, and it says so:
                        the recorded column is honestly empty for most of the
                        shift, and ranking by it would leave the wall looking
                        broken until the evening. */}
                    <p className="mb-6 shrink-0 text-xl text-ink-subtle">
                        Порядок — за друком. «Записано» з&apos;являється, коли бригадир здає зміну.
                    </p>

                    {/* The key crossfades the list when a poll changes any total —
                        overlay-level fade, the page painted long ago. */}
                    <div
                        key={topWorkers
                            .map((l) => `${l.full_name}${l.today_total}/${l.today_output}`)
                            .join('|')}
                        className="animate-fade-in-up flex min-h-0 flex-1 flex-col gap-6 overflow-hidden"
                    >
                        {leaderboardPending
                            ? // Placeholder rows rather than "no data": the same
                              // geometry, and it does not claim anything untrue
                              // while the first request is still in flight.
                              Array.from({ length: LEADER_SLOTS }, (_, i) => (
                                  <LeaderRow key={`slot-${i}`} rank={i + 1} />
                              ))
                            : topWorkers.map((worker, index) => (
                                  // Keyed by name: the public leaderboard row deliberately
                                  // carries no id -- it is the one payload the TV in the
                                  // shop can read without a session -- so `worker.id` was
                                  // always undefined and React fell back to the index.
                                  <LeaderRow
                                      key={worker.full_name}
                                      rank={index + 1}
                                      name={worker.full_name}
                                      printed={worker.today_total}
                                      made={worker.today_output}
                                  />
                              ))}
                        {!leaderboardPending && topWorkers.length === 0 && (
                            <p className="mt-5 text-center text-2xl font-semibold text-ink-subtle">
                                Немає даних за сьогодні
                            </p>
                        )}
                    </div>
                </section>

                {/* RIGHT COLUMN: crew status and plan */}
                <div className="flex w-1/3 min-h-0 shrink-0 flex-col gap-8">
                    <section className="flex min-h-0 flex-1 flex-col rounded-3xl border border-surface bg-canvas p-8 shadow-2xl">
                        <h2 className="mb-6 flex shrink-0 items-center gap-4 text-base tracking-[0.08em] uppercase font-semibold text-ink-subtle">
                            <User size={28} aria-hidden="true" />
                            На зміні
                        </h2>
                        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-hidden">
                            {shiftsPending ? (
                                <div className="h-16 animate-pulse rounded-2xl bg-surface" />
                            ) : activeShifts.length > 0 ? (
                                activeShifts.map((shift) => (
                                    // The public route deliberately does not return the foreman's id,
                                    // so the key is the name -- this used to be shift.foreman_id,
                                    // which was never in this response.
                                    <div
                                        key={shift.foreman_name}
                                        className="flex shrink-0 items-center justify-between gap-4 rounded-2xl border-l-4 border-success bg-surface p-5"
                                    >
                                        <span className="truncate text-2xl font-semibold text-ink">
                                            {shift.foreman_name}
                                        </span>
                                        <span className="flex shrink-0 items-center gap-2 rounded-full bg-success/20 px-4 py-2 font-semibold text-success">
                                            <span
                                                aria-hidden="true"
                                                className="h-1.5 w-1.5 rounded-full bg-success"
                                            />
                                            Працює
                                        </span>
                                    </div>
                                ))
                            ) : (
                                <p className="text-xl font-semibold text-ink-subtle">
                                    Всі зміни закриті
                                </p>
                            )}
                        </div>
                    </section>

                    {/* TODAY'S QUALITY — the one number the floor can act on
                        while the day is still running. No names: this hangs
                        where everyone reads it, and the point is the process. */}
                    <section className="flex shrink-0 flex-col items-center justify-center rounded-2xl border border-line-strong bg-surface p-6 text-center shadow-2xl">
                        <span className="flex items-center gap-3 text-xl font-semibold text-ink-subtle">
                            <ShieldCheck size={24} aria-hidden="true" />
                            Брак сьогодні
                        </span>
                        <div className={`text-6xl font-semibold tnum ${qualityBand.ink}`}>
                            {built > 0 ? `${quality?.defect_rate ?? 0}%` : '—'}
                        </div>
                        <span className="text-lg font-semibold tnum text-ink-muted">
                            {built > 0
                                ? `${quality?.good ?? 0} придатних · ${quality?.defect ?? 0} брак`
                                : 'Виробітку ще немає'}
                        </span>
                    </section>

                    {/* Time left in the shift */}
                    <section className="flex shrink-0 flex-col items-center justify-center rounded-lg bg-gradient-to-br from-accent-hover to-accent p-8 text-center shadow-2xl shadow-accent/20">
                        <span className="mb-2 text-2xl font-semibold text-on-accent">
                            Кінець зміни через
                        </span>
                        <div className="text-7xl font-semibold tabular-nums text-on-accent">
                            <ShiftCountdown />
                        </div>
                    </section>
                </div>
            </div>
        </div>
    );
}
