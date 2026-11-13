import { lazy, Suspense, useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useSearchParams } from 'react-router-dom';
import {
    CalendarDays,
    LogOut,
    Printer,
    QrCode,
    SlidersHorizontal,
    TrendingDown,
    TrendingUp,
    UserRound,
} from 'lucide-react';

import { authApi } from '@/api/authService';
import { authKeys } from '@/api/queryKeys';
import { useLogout } from '@/features/auth/hooks/useLogout';
import { ChunkUnavailable } from '@/features/instructions/ChunkUnavailable';
import MyProfileModal from '@/features/profile/MyProfileModal';
import type { WorkerStats } from '@/api/stats.api';
import {
    Avatar,
    Badge,
    Button,
    Card,
    Skeleton,
    StatCard,
    TabPanel,
    ThemeToggleButton,
} from '@/components/ui';
import { monthStart } from '@/features/control-panel/sections/payments/payments.utils';
import { formatFullDate, todayKyivISO } from '@/lib/date';
import { ShiftToday } from './ShiftToday';
import { WorkerPayTab } from './WorkerPayTab';
import { MyLabelsBlock } from './MyLabelsBlock';
import { MyBadge } from './MyBadge';
import { useMyBadgeOffer } from '@/MobileAuth/hooks/useMyBadgeOffer';
import { MyProductionBlock } from './MyProductionBlock';
import { TableTab } from './TableTab';
import { TakeTableTab } from './TakeTableTab';
import { refusalText, retryTransient } from '@/features/workplace/useTakeTable';
import { CabinetPrintTargets, type PrintForOthers } from './CabinetPrintTargets';
import { CabinetDock, type CabinetScreen } from './CabinetDock';
import { SubScreen } from './SubScreen';
import { TodayCard } from './TodayCard';
import { TableCard } from './TableCard';
import { SelfProfile } from '@/features/people/SelfProfile';
import { PayCard } from './PayCard';

/**
 * The chat went with the phone that bound it («СК-35»): told on the next open of the
 * cabinet, because that person may not open «Мій профіль» for a month, and until
 * they bind again a new phone of theirs has no chat to ask. Stays until then. A table
 * session is refused the route and draws nothing.
 */
function ChatWentWithPhone({ onOpenProfile }: { onOpenProfile: () => void }) {
    const profile = useQuery({
        queryKey: authKeys.myProfile(),
        queryFn: authApi.getProfile,
        retry: false,
    });
    if (profile.data?.telegram_lost_with_phone !== true) return null;
    return (
        <div className="flex flex-col items-start gap-3 rounded-md border border-warning/40 bg-warning/10 p-3">
            <p className="m-0 text-sm font-semibold text-ink">
                Telegram відв'язано разом із телефоном — підключіть знову
            </p>
            <Button variant="secondary" size="sm" onClick={onOpenProfile}>
                Відкрити «Мій профіль»
            </Button>
        </div>
    );
}

interface DashboardProps {
    workerName: string;
    workerNumber: string;
    /** The card's own id, which «Стіл» recognises this person's seat by («И-6h»). */
    workerId: number | null;
    stats: WorkerStats | null;
    /**
     * Why the counters are missing, in the server's own words, or null.
     *
     * Told apart from `stats === null` on purpose (invariant 29): a day nobody
     * has marked yet and a refused request both used to arrive here as an empty
     * screen, and it said neither which it was nor what to do.
     */
    statsError: Error | null;
    /** Ask for the counters again — the «Спробувати ще раз» beside the error. */
    onRetryStats: () => void;
    /** «Дані за день» on «Табель»: which day it and «Друк» are showing, as an ISO date. */
    day: string;
    onDayChange: (day: string) => void;
    onPrintClick: () => void;
    /**
     * The best panel this session may open — «Панель керування» for the
     * director, «Панель бригадира» for a senior. Absent for an ordinary
     * worker, and then no such control exists on the screen.
     */
    panelAction?: { label: string; onClick: () => void };
    /**
     * «Етикетки для стажерів», for whoever holds `print_trainee_labels`.
     *
     * Passed in rather than decided here: the right is data the director edits
     * from «Системні ролі», and a copy of that rule in a component is a copy
     * that goes stale without a deploy.
     */
    traineePrintAction?: { label: string; onClick: () => void };
    /**
     * «Друк за працівника» on «Друк», for a senior or a foreman («Л-1»).
     *
     * Absent for everybody else, and then the section does not exist — which
     * is also why the roster request is never made from an ordinary worker's
     * cabinet. Whether it is present is the server's answer (`print_for` in
     * check-session), not a right this component looks up.
     */
    printForOthers?: PrintForOthers;
}

function Trend({ value }: { value: number }) {
    const up = value > 0;
    return (
        <Badge tone={up ? 'success' : 'danger'} size="sm">
            {up ? (
                <TrendingUp size={12} aria-hidden="true" />
            ) : (
                <TrendingDown size={12} aria-hidden="true" />
            )}
            {Math.abs(value)}%
        </Badge>
    );
}

const trendBadge = (value: number | null | undefined) =>
    value == null ? undefined : <Trend value={value} />;

/** The backend substitutes the string "-" for a zero count — render it as a dash. */
const displayCount = (value: number | string | undefined): number | string =>
    value === undefined || value === '-' ? '—' : value;

// Lazy: react-markdown and the viewer arrive the first time the instructions
// are opened, not with the cabinet every worker loads to print a label. The
// instructions chunk is the one the service worker does not precache
// (`vite.config.ts`, «З-11»), so on a phone that has lost its network the
// import fails — and a failed lazy import thrown up the tree would take the
// whole cabinet with it, for one page nobody could open anyway.
const EmbeddedInstructions = lazy(() =>
    import('@/features/instructions/InstructionsViewer.tsx')
        .then((m) => ({ default: m.EmbeddedInstructions }))
        .catch(() => ({ default: ChunkUnavailable })),
);

/** A page opened from a card over the cabinet, or none. */
type SubPage = 'table' | 'take' | 'pay' | 'instructions' | null;

/**
 * A worker's personal cabinet on their own phone.
 *
 * Four screens under a dock since «Р-27» pass 2 (the owner's approved round-2
 * picture, 07.11.2026), replacing the strip of five tabs:
 *
 * - **«Сьогодні»** — the person, «Мій бейдж», the panel for whoever holds one,
 *   then three cards: the day against its norm («До норми …» is the «У-5»
 *   clock the phone keeps), the table, and the month's pay. The table and the
 *   pay cards open their full pages over the cabinet with «Назад»; the
 *   instructions, a tab until now, are a line at the foot of the table card.
 * - **«Друк»** — the print button, the trainees' labels, printing for others,
 *   and the label counters with this person's own paper under them.
 * - **«Табель»** — the day picker, the shift as the foreman marked it, and the
 *   scanned day with its strip, its norm and its credit lines. Past days live
 *   here; «Сьогодні» is always today.
 * - **«Профіль»** — the person card in its `self` mode («Р-27» pass 3), then the
 *   account: «Налаштування акаунта», the theme, «Вийти з акаунта».
 *
 * A person handed over from `/w/:code` («?from=table») lands on the table's
 * full page, as they landed on the table tab before.
 */
export function Dashboard({
    workerName,
    workerNumber,
    workerId,
    stats,
    statsError,
    onRetryStats,
    day,
    onDayChange,
    onPrintClick,
    panelAction,
    traineePrintAction,
    printForOthers,
}: DashboardProps) {
    const logout = useLogout();
    const [profileOpen, setProfileOpen] = useState(false);
    const [badgeOpen, setBadgeOpen] = useState(false);
    // The card: the face, the post and whether «Мій бейдж» is offered («Т-7»).
    const { profile, offersBadge, ownPhoto } = useMyBadgeOffer();
    const [screen, setScreen] = useState<CabinetScreen>('today');
    const [params, setParams] = useSearchParams();
    /**
     * Which table this person holds, if any.
     *
     * Polled rather than pushed: the cabinet cannot subscribe to a
     * `station:<code>` topic — that channel asks for the kiosk cookie, which a
     * phone never carries — so a person displaced at the bench learns it here,
     * within half a minute, or the moment they look at the phone again.
     */
    const table = useQuery({
        queryKey: authKeys.myTable(),
        queryFn: () => authApi.getMyTable(),
        // A 403 is the floor proof («СК-24»: no table code scanned on this
        // phone today) — asking again changes nothing until the person scans.
        retry: retryTransient,
        refetchInterval: 30_000,
        refetchOnWindowFocus: true,
    });
    /**
     * The month «Оплата» is drawing, held here rather than inside the page.
     *
     * The page unmounts when it is closed, so a month paged back to July would
     * come back as the current one on the next open. It also follows the day
     * picker on «Табель», for the same reason it always did: two controls must
     * not disagree about which period the screen is showing. Kyiv's month, as
     * the day is Kyiv's.
     */
    const [payMonth, setPayMonth] = useState<string>(monthStart(todayKyivISO()));

    /*
     * `/w/:code` sends a person here with `?from=table` the moment they take a
     * table. Read once, at mount, and then kept: the parameter is dropped from
     * the URL below, so a reload or a back-button days later does not drag
     * anybody onto the table's page again.
     */
    const [sub, setSub] = useState<SubPage>(() =>
        params.get('from') === 'table' ? 'table' : null,
    );
    /** The table «Пересісти» was tapped at; the doors' page names it. */
    const [movingFrom, setMovingFrom] = useState<{ code: string; label: string } | null>(null);

    useEffect(() => {
        if (params.get('from') !== 'table') return;
        const next = new URLSearchParams(params);
        next.delete('from');
        setParams(next, { replace: true });
    }, [params, setParams]);

    // Was a two-tap button that silently re-armed itself after 3 seconds:
    // tapping once and looking away left no trace of what had happened.
    const handleLogout = () =>
        void logout({
            title: 'Вийти з акаунта?',
            message: 'Щоб зайти знову, знадобиться QR-код з екрана стола в цеху.',
            confirmLabel: 'Вийти',
            danger: true,
        });

    const pickDay = (picked: string) => {
        if (!picked) return;
        onDayChange(picked);
        setPayMonth(monthStart(picked));
    };

    const binding = table.data?.binding ?? null;
    const post = profile.data?.specialization_label;

    const openTake = () => {
        setMovingFrom(
            binding ? { code: binding.workplace.code, label: binding.workplace.label_uk } : null,
        );
        setSub('take');
    };

    /*
     * The table's full page. While the server has not answered it says it is
     * checking, never the doors; a refusal is said where the table would be.
     */
    const tablePage = () => {
        if (binding && table.data)
            return <TableTab table={table.data} onReleased={() => setSub(null)} />;
        if (table.data) return <TakeTableTab workerId={workerId} />;
        if (table.error) {
            return (
                <Card padding="lg">
                    <p role="alert" className="text-lg leading-relaxed font-semibold text-ink">
                        {refusalText(
                            table.error,
                            'Спочатку відскануйте код зі столу — так завод бачить, що ви тут',
                        )}
                    </p>
                    <Button
                        size="xl"
                        className="mt-6"
                        onClick={() => void table.refetch()}
                        isLoading={table.isFetching}
                    >
                        Спробувати ще раз
                    </Button>
                </Card>
            );
        }
        return <p className="text-sm text-ink-muted">Перевіряємо, чи ви за столом…</p>;
    };

    // The doors, until the person is seated somewhere new — then that table's page.
    const takePage = () =>
        binding && table.data && binding.workplace.code !== movingFrom?.code ? (
            <TableTab table={table.data} onReleased={() => setSub(null)} />
        ) : (
            <TakeTableTab workerId={workerId} movingFrom={movingFrom?.label} />
        );

    const person = (
        <header className="flex min-w-0 items-center gap-3">
            <Avatar name={workerName} src={ownPhoto('thumb')} size="lg" />
            <div className="min-w-0 flex-1">
                <h1 className="m-0 text-[17px] leading-tight font-bold break-words text-ink">
                    {workerName}
                </h1>
                {post && <p className="m-0 text-[13px] text-ink-muted">{post}</p>}
            </div>
        </header>
    );

    return (
        // Phone first, and the desktop gets the same screen rather than a
        // second one, capped so the column does not stretch to 1900px.
        <div className="mx-auto flex min-h-dvh w-full max-w-3xl flex-col bg-canvas px-4 pt-3 pb-28">
            <TabPanel id="today" active={screen}>
                <div className="flex flex-col gap-3">
                    {person}
                    {/* P-63: on the first screen, beside the name and the face:
                        at a scanner this is the one thing the phone is for. */}
                    {offersBadge && (
                        <button
                            type="button"
                            onClick={() => setBadgeOpen(true)}
                            aria-label="Мій бейдж"
                            aria-describedby="badge-helper"
                            className="flex min-h-14 w-full items-center gap-3.5 rounded-md bg-accent px-[18px] text-left text-on-accent focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                        >
                            <QrCode size={30} aria-hidden="true" className="shrink-0" />
                            <span className="flex min-w-0 flex-col">
                                <span className="text-xl leading-tight font-bold">Мій бейдж</span>
                                <small
                                    id="badge-helper"
                                    className="text-base leading-snug font-semibold"
                                >
                                    показати код сканеру на столі
                                </small>
                            </span>
                        </button>
                    )}
                    {/* A foreman's way back to work: right under the badge,
                        never hidden lower. */}
                    {panelAction && (
                        <Button
                            size="lg"
                            variant="secondary"
                            className="w-full"
                            onClick={panelAction.onClick}
                        >
                            <SlidersHorizontal size={16} aria-hidden="true" />
                            {panelAction.label}
                        </Button>
                    )}
                    <ChatWentWithPhone onOpenProfile={() => setProfileOpen(true)} />
                    <TodayCard />
                    <TableCard
                        table={table}
                        onOpenTable={() => setSub('table')}
                        onTakeTable={openTake}
                        onOpenInstructions={() => setSub('instructions')}
                        onReleased={() => setSub(null)}
                    />
                    <PayCard month={payMonth} onOpen={() => setSub('pay')} />
                </div>
            </TabPanel>

            <TabPanel id="print" active={screen}>
                <div className="flex flex-col gap-4">
                    {/* The one thing this screen exists for, thumb-sized,
                        before anything else on it. */}
                    <div className="flex flex-col items-center gap-4 pt-4">
                        <Button size="xl" onClick={onPrintClick}>
                            <Printer size={20} aria-hidden="true" />
                            Друк етикетки
                        </Button>
                        {traineePrintAction && (
                            <Button
                                size="lg"
                                variant="secondary"
                                onClick={traineePrintAction.onClick}
                            >
                                <Printer size={16} aria-hidden="true" />
                                {traineePrintAction.label}
                            </Button>
                        )}
                    </div>

                    {/* Below the person's own button: printing for oneself is
                        what every holder of this phone does most days. */}
                    {printForOthers && <CabinetPrintTargets {...printForOthers} />}

                    {/* The label counters belong with printing, not with the day. */}
                    <section className="flex flex-col gap-4" aria-label="Друк етикеток">
                        <h2 className="overline text-ink-muted">Друк етикеток</h2>
                        <StatCard
                            label={
                                day === todayKyivISO()
                                    ? 'Етикеток за сьогодні'
                                    : `Етикеток за ${formatFullDate(day)}`
                            }
                            value={displayCount(stats?.today)}
                            hint={trendBadge(stats?.trends?.vs_last_active)}
                        />
                        <div className="grid grid-cols-2 gap-4">
                            <StatCard
                                label="Минула зміна"
                                value={displayCount(stats?.last_active)}
                            />
                            <StatCard
                                label="Середнє (7 днів)"
                                value={displayCount(stats?.week_avg)}
                                hint={trendBadge(stats?.trends?.vs_week_avg)}
                            />
                        </div>
                    </section>
                    <MyLabelsBlock day={day} />
                </div>
            </TabPanel>

            <TabPanel id="days" active={screen}>
                <div className="flex flex-col gap-4">
                    {/* `max` is today IN KYIV — a day that has not happened is
                        refused by the server anyway, and a picker that offers
                        one invites the refusal. */}
                    <Card padding="md">
                        <label className="flex max-w-full min-w-0 flex-col gap-2 sm:max-w-[280px]">
                            <span className="flex items-center gap-2 text-sm font-semibold text-ink">
                                <CalendarDays size={16} aria-hidden="true" />
                                Дані за день
                            </span>
                            <input
                                type="date"
                                value={day}
                                max={todayKyivISO()}
                                onChange={(e) => pickDay(e.target.value)}
                                className="max-w-full min-w-0 rounded-lg border border-line-strong bg-surface-raised/50 px-4 py-3 text-sm font-semibold text-ink shadow-sm outline-none transition-colors focus:border-accent"
                            />
                        </label>
                    </Card>

                    {/* The refusal, before anything that would be drawn empty
                        because of it — the server's sentence word for word
                        (invariant 29), with the way to ask again under it. */}
                    {statsError && (
                        <Card padding="md">
                            <div className="flex flex-col items-start gap-3">
                                <p className="overline">Дані за цей день не показані</p>
                                <p className="text-sm font-semibold text-danger">
                                    {statsError.message}
                                </p>
                                <Button variant="secondary" size="sm" onClick={onRetryStats}>
                                    Спробувати ще раз
                                </Button>
                            </div>
                        </Card>
                    )}

                    {stats?.work && <ShiftToday work={stats.work} date={day} />}
                    <MyProductionBlock day={day} />
                </div>
            </TabPanel>

            <TabPanel id="profile" active={screen}>
                <div className="flex flex-col gap-4">
                    <h1 className="m-0 text-[22px] leading-tight font-bold text-ink">
                        Мій профіль
                    </h1>
                    {/* «Р-27» pass 3: the person card in its own mode — the
                        same card a foreman opens, read from the same route. */}
                    <SelfProfile
                        fallback={
                            <div className="flex min-w-0 items-center gap-3">
                                <Avatar name={workerName} src={ownPhoto('thumb')} size="lg" />
                                <div className="min-w-0 flex-1">
                                    <p className="m-0 text-[17px] leading-tight font-bold break-words text-ink">
                                        {workerName}
                                    </p>
                                    <p className="m-0 text-[13px] text-ink-muted tabular-nums">
                                        {[post, `табельний № ${workerNumber}`]
                                            .filter(Boolean)
                                            .join(' · ')}
                                    </p>
                                </div>
                            </div>
                        }
                    />
                    <Card padding="md" className="flex flex-col gap-3">
                        {/* Devices, phones, Telegram, settings: the account's
                            own page, as it was behind «Мій профіль». */}
                        <Button
                            variant="secondary"
                            size="lg"
                            className="w-full"
                            onClick={() => setProfileOpen(true)}
                        >
                            <UserRound size={16} aria-hidden="true" />
                            Налаштування акаунта
                        </Button>
                        <div className="flex items-center justify-between gap-3">
                            <span className="text-sm font-semibold text-ink">Тема екрана</span>
                            <ThemeToggleButton />
                        </div>
                    </Card>
                    <Button variant="ghost" size="lg" className="w-full" onClick={handleLogout}>
                        <LogOut size={16} aria-hidden="true" />
                        Вийти з акаунта
                    </Button>
                </div>
            </TabPanel>

            <CabinetDock active={screen} onChange={setScreen} />

            {sub === 'table' && (
                <SubScreen
                    title={binding ? `Стіл · ${binding.workplace.label_uk}` : 'Стіл'}
                    onClose={() => setSub(null)}
                >
                    {tablePage()}
                    {/* «СК-25»: what the table's code records about the phone. */}
                    <p className="text-sm text-ink-subtle">
                        Позиція записується лише в момент, коли ви берете стіл.
                    </p>
                </SubScreen>
            )}
            {sub === 'take' && (
                <SubScreen
                    title={movingFrom ? 'Пересісти' : 'Взяти стіл'}
                    onClose={() => setSub(null)}
                >
                    {takePage()}
                    <p className="text-sm text-ink-subtle">
                        Позиція записується лише в момент, коли ви берете стіл.
                    </p>
                </SubScreen>
            )}
            {sub === 'pay' && (
                <SubScreen title="Оплата" onClose={() => setSub(null)}>
                    <WorkerPayTab month={payMonth} onMonthChange={setPayMonth} />
                </SubScreen>
            )}
            {sub === 'instructions' && (
                <SubScreen title="Інструкції" onClose={() => setSub(null)}>
                    <Suspense fallback={<Skeleton lines={5} />}>
                        <EmbeddedInstructions />
                    </Suspense>
                </SubScreen>
            )}

            {profileOpen && <MyProfileModal onClose={() => setProfileOpen(false)} />}
            {badgeOpen && (
                <MyBadge
                    name={workerName}
                    post={post}
                    photoSrc={ownPhoto('full')}
                    onClose={() => setBadgeOpen(false)}
                />
            )}
        </div>
    );
}
