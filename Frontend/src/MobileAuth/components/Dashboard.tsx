import { lazy, Suspense, useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useSearchParams } from 'react-router-dom';
import {
    CalendarDays,
    Printer,
    QrCode,
    SlidersHorizontal,
    TrendingDown,
    TrendingUp,
} from 'lucide-react';

import { authApi } from '@/api/authService';
import { NetworkError } from '@/api/client';
import { authKeys } from '@/api/queryKeys';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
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
    Tabs,
    ThemeToggleButton,
    type TabItem,
} from '@/components/ui';
import { monthStart } from '@/features/control-panel/sections/payments/payments.utils';
import { formatFullDate, todayKyivISO } from '@/lib/date';
import { ShiftToday } from './ShiftToday';
import { WorkerPayTab } from './WorkerPayTab';
import { MyLabelsBlock } from './MyLabelsBlock';
import { MyBadge } from './MyBadge';
import { MyProductionBlock } from './MyProductionBlock';
import { TableTab } from './TableTab';
import { TakeTableTab } from './TakeTableTab';
import { refusalText, retryTransient } from '@/features/workplace/useTakeTable';
import { CabinetPrintTargets, type PrintForOthers } from './CabinetPrintTargets';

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
     * «Огляд», and the screen said neither which it was nor what to do.
     */
    statsError: Error | null;
    /** Ask for the counters again — the «Спробувати ще раз» beside the error. */
    onRetryStats: () => void;
    /** «Дані за день»: which day the «Огляд» tab is showing, as an ISO date. */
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
     * Passed in rather than decided here, for the same reason the panel above
     * is: the right is data the director edits from «Системні ролі», and a
     * copy of that rule in a component is a copy that goes stale without a
     * deploy.
     */
    traineePrintAction?: { label: string; onClick: () => void };
    /**
     * «Друк за працівника» on the «Друк» tab, for a senior or a foreman («Л-1»).
     *
     * Absent for everybody else, and then the section does not exist — which
     * is also why the roster request is never made from an ordinary worker's
     * cabinet. Whether it is present is the server's answer (`print_for` in
     * check-session), not a right this component looks up.
     */
    printForOthers?: PrintForOthers;
}

/**
 * A worker's personal cabinet on their own phone.
 *
 * Every class this screen used to reference — dashboard-view, stat-card,
 * code-badge, welcome-subtext — existed in no stylesheet, so the whole page
 * rendered as unstyled text on a black background. Rebuilt on the shared
 * primitives and semantic tokens, so it follows the theme like everything else.
 *
 * The hero used to be «Етикеток за сьогодні», and every counter on the screen
 * measured the same thing: labels that came off a printer. Nobody at a machine
 * is asking that. The shift leads instead — hours credited, pieces made, and
 * whether anyone has marked the person at all (`ShiftToday`) — and the label
 * counters sit below it, at ordinary size, under a heading that says what they
 * count.
 *
 * It became three tabs on 03.09.2026, when the owner put money back on the
 * phone. One scrolling column had reached the point where «Друк етикетки» — the
 * single thing this screen exists to do — was four screenfuls below the fold on
 * the day the month was long. Three questions, three tabs: what did the day
 * credit me, what am I owed, and print. Nothing is nested deeper than that.
 */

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

// Lazy: react-markdown and the viewer arrive the first time the tab is opened,
// not with the cabinet every worker loads to print a label. The instructions
// chunk is the one the service worker does not precache (`vite.config.ts`,
// «З-11»), so on a phone that has lost its network the import fails — and a
// failed lazy import thrown up the tree would take the whole cabinet with it,
// pay and print included, for one tab nobody could open anyway.
const EmbeddedInstructions = lazy(() =>
    import('@/features/instructions/InstructionsViewer.tsx')
        .then((m) => ({ default: m.EmbeddedInstructions }))
        .catch(() => ({ default: ChunkUnavailable })),
);

/**
 * The strip. «Стіл» is second, right after «Огляд»: whoever holds a table came
 * to the phone for it, and «Оплата» is not what they are holding it for.
 *
 * Always there since «П-10» (owner, 19.09.2026; built 26.09.2026). Under «М-5»
 * it appeared only while the person held a table, because the sticker they
 * scanned was the only way to one; now the tab is also where a table is taken
 * — by the camera inside this page, by its code, or on the hall plan — so a
 * person standing nowhere reads «Ви зараз не за столом» and three doors.
 *
 * Seated, the table is the big button (owner, 02.10.2026, «У-0b»):
 * «стол должен становиться такой большой кнопкой… с него можно зайти в свой профиль, в инструкции».
 * First in the strip, twice the share, filled in the accent and named by the
 * table, with the other four beside it as they are.
 * Unbound, the strip is the plain one — the three doors need no emphasis.
 */
const REST: TabItem[] = [
    { id: 'pay', label: 'Оплата' },
    { id: 'print', label: 'Друк' },
    // «З-11»: the knowledge base, opened on the worker's own post.
    { id: 'instructions', label: 'Інструкції' },
];

function tabsFor(tableLabel: string | null): TabItem[] {
    if (tableLabel === null) {
        return [{ id: 'overview', label: 'Огляд' }, { id: 'table', label: 'Стіл' }, ...REST];
    }
    return [
        { id: 'table', label: `Стіл · ${tableLabel}`, emphasis: true },
        { id: 'overview', label: 'Огляд' },
        ...REST,
    ];
}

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
    /**
     * The card: the face, the post and whether «Мій бейдж» is offered («Т-7»).
     *
     * The server's answer decides the button: a table session is refused this
     * read, and a management account («Т-9») or a view-as session reads
     * `phone_badge: false`. A read that never reached the server still offers it,
     * because that person is the one the card's offline sentence is for.
     */
    const profile = useQuery({
        queryKey: authKeys.myProfile(),
        queryFn: authApi.getProfile,
        retry: false,
    });
    const offersBadge = profile.data
        ? profile.data.phone_badge === true
        : profile.error instanceof NetworkError;
    const ownPhoto = (size: 'thumb' | 'full') =>
        profile.data?.worker_id === undefined
            ? undefined
            : workerPhotoUrl(profile.data.worker_id, size, profile.data.photo_version);
    /**
     * The tab the person has chosen, or null while they have chosen none.
     *
     * Null rather than «overview» because two things outside this screen can
     * decide the tab — the hand-off from `/w/:code` and the table itself going
     * away — and a stored choice would have to be corrected after the fact.
     * Derived below instead, so there is nothing to correct.
     */
    const [tab, setTab] = useState<string | null>(null);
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
     * The month «Оплата» is drawing, held here rather than inside the tab.
     *
     * `TabPanel` unmounts what is not active, so a month paged back to July
     * would come back as September after a glance at «Огляд». It also follows
     * the day picker: choosing a day in July and finding «Оплата» still on
     * September would be two controls disagreeing about which period the
     * screen is showing.
     *
     * Kyiv's month, for the same reason the day above it is Kyiv's: a phone
     * running ahead on the last evening of a month would open «Оплата» on the
     * next one and find it empty.
     */
    const [payMonth, setPayMonth] = useState<string>(monthStart(todayKyivISO()));

    // Was a two-tap button that silently re-armed itself after 3 seconds:
    // tapping once and looking away left no trace of what had happened.
    const handleLogout = () =>
        void logout({
            title: 'Вийти з акаунта?',
            message: 'Щоб зайти знову, знадобиться QR-код на планшеті.',
            confirmLabel: 'Вийти',
            danger: true,
        });

    const pickDay = (picked: string) => {
        if (!picked) return;
        onDayChange(picked);
        setPayMonth(monthStart(picked));
    };

    /*
     * `/w/:code` sends a person here with `?from=table` the moment they take a
     * table. Read once, at mount, and then kept: the parameter is dropped from
     * the URL below, so a reload or a back-button days later does not drag
     * anybody onto «Стіл» again, and the answer that is still arriving from
     * the server must not be undone by the stripping.
     */
    const [handedOver] = useState(() => params.get('from') === 'table');

    useEffect(() => {
        if (params.get('from') !== 'table') return;
        const next = new URLSearchParams(params);
        next.delete('from');
        setParams(next, { replace: true });
    }, [params, setParams]);

    /*
     * Whether this person has been seen at a table since the cabinet opened.
     * Latched rather than read live: it decides the starting tab, and a table
     * taken by somebody else at the wall must not move the strip on its own.
     * Set during render (the «state from the previous render» pattern), so the
     * first answer that names a binding already draws «Стіл».
     */
    const seated = Boolean(table.data?.binding);
    const [seenSeated, setSeenSeated] = useState(false);
    if (seated && !seenSeated) setSeenSeated(true);

    /*
     * Where the strip actually is. A person at a table lands on «Стіл» —
     * through the hand-off from `/w/:code` at once, and otherwise the moment
     * the server says they hold one (owner, 02.10.2026, «У-0»: the table is
     * the big button; until then the cabinet opened on «Огляд» unless the
     * person came straight from the sticker). Until the server
     * answers a hand-off, the tab says it is checking, never the doors. The
     * person's own tap wins from then on. A table let go at this tab's own
     * button falls back to «Огляд»; one taken by somebody else at the wall
     * leaves the person on «Стіл», which then says they are at no table and
     * offers the way to another. Following the binding instead would drop the
     * displaced person on «Огляд» with nothing said. Nobody at a table opens
     * on «Огляд».
     */
    const active = tab ?? (handedOver || seenSeated ? 'table' : 'overview');

    return (
        // Phone first, and the desktop gets the same screen rather than a
        // second one: a director opening «Кабінет працівника» on a laptop reads
        // the very thing the shop floor reads, capped so the column does not
        // stretch to 1900px of white space.
        <div className="mx-auto flex min-h-screen w-full max-w-3xl flex-col gap-5 bg-canvas p-5 pb-8">
            <header className="flex flex-col gap-4 pt-2">
                <div className="flex items-start justify-between gap-3">
                    <div className="flex min-w-0 items-start gap-3">
                        <Avatar name={workerName} src={ownPhoto('thumb')} size="lg" />
                        <div className="min-w-0">
                            <p className="overline">З поверненням,</p>
                            <h1 className="mt-1 break-words text-2xl font-semibold tracking-tight text-ink">
                                {workerName}
                            </h1>
                            <Badge tone="accent" className="mt-3">
                                Табельний № {workerNumber}
                            </Badge>
                        </div>
                    </div>
                    <ThemeToggleButton />
                </div>
                {/* P-63: on the first screen, beside the name and the face, and in
                    no tab: at a scanner this is the one thing the phone is for. */}
                {offersBadge && (
                    <Button size="xl" className="w-full" onClick={() => setBadgeOpen(true)}>
                        <QrCode size={20} aria-hidden="true" />
                        Мій бейдж
                    </Button>
                )}
            </header>

            <ChatWentWithPhone onOpenProfile={() => setProfileOpen(true)} />

            {/* Above the tab strip and outside it, exactly as the day sits
                above the control panel's sections: it governs what «Огляд» and
                «Оплата» are showing, so switching tabs must not change or hide
                it. `max` is today IN KYIV — a day that has not happened is
                refused by the server anyway, and a picker that offers one is a
                picker that invites the refusal. The phone's own clock is not
                the plant's: see `todayKyivISO`. */}
            <Card padding="md">
                <label className="flex min-w-0 max-w-full flex-col gap-2 sm:max-w-[280px]">
                    <span className="flex items-center gap-2 text-sm font-semibold text-ink">
                        <CalendarDays size={16} aria-hidden="true" />
                        Дані за день
                    </span>
                    <input
                        type="date"
                        value={day}
                        max={todayKyivISO()}
                        onChange={(e) => pickDay(e.target.value)}
                        className="min-w-0 max-w-full rounded-lg border border-line-strong bg-surface-raised/50 px-4 py-3 text-sm font-semibold text-ink shadow-sm outline-none transition-colors focus:border-accent"
                    />
                </label>
            </Card>

            <Tabs
                tabs={tabsFor(table.data?.binding?.workplace.label_uk ?? null)}
                active={active}
                onChange={setTab}
                size="lg"
                fill
                label="Розділи кабінету"
            />

            <TabPanel id="overview" active={active}>
                <div className="flex flex-col gap-5 pt-5">
                    {/* The refusal, before anything that would be drawn empty
                        because of it. A refused day («Цей день ще не настав»)
                        and a dead network send a person to two different next
                        steps, and neither of them is a blank card — so the
                        server's sentence is repeated word for word (invariant
                        29) with the way to ask again directly under it. */}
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

                    {/* The other book, under the foreman's: what this person's
                        own scans came to on the day above. */}
                    {/* This person's own paper: the labels they printed on
                        the day above and what became of each. It stands
                        between the foreman's counters and the scans because
                        it is the one book that is neither — paper is not
                        work done. */}
                    <MyLabelsBlock day={day} />

                    <MyProductionBlock day={day} />
                </div>
            </TabPanel>

            <TabPanel id="table" active={active}>
                {table.data?.binding ? (
                    <TableTab table={table.data} onReleased={() => setTab('overview')} />
                ) : table.data ? (
                    <TakeTableTab workerId={workerId} />
                ) : table.error ? (
                    // «СК-24»: off the floor the table block answers 403 with
                    // what to do — said where the table would be, while the
                    // rest of the cabinet reads as usual.
                    <Card padding="lg">
                        <p role="alert" className="text-lg font-semibold leading-relaxed text-ink">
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
                ) : (
                    <p className="text-sm text-ink-muted">Перевіряємо, чи ви за столом…</p>
                )}
                {/* «СК-25»: what the table's code records about the phone,
                    said where the table is taken. */}
                <p className="mt-4 text-sm text-ink-subtle">
                    Позиція записується лише в момент, коли ви берете стіл.
                </p>
            </TabPanel>

            <TabPanel id="pay" active={active}>
                <WorkerPayTab month={payMonth} onMonthChange={setPayMonth} />
            </TabPanel>

            <TabPanel id="print" active={active}>
                {/* The one thing this screen exists for, thumb-sized and alone
                    on its own tab — where a hand holding a phone reaches it in
                    one tap instead of scrolling past a month of days. */}
                <div className="flex flex-col items-center gap-4 pt-8">
                    <Button size="xl" onClick={onPrintClick}>
                        <Printer size={20} aria-hidden="true" />
                        Друк етикетки
                    </Button>
                    {traineePrintAction && (
                        <Button size="lg" variant="secondary" onClick={traineePrintAction.onClick}>
                            <Printer size={16} aria-hidden="true" />
                            {traineePrintAction.label}
                        </Button>
                    )}
                </div>

                {/* Below the person's own button, not above it: printing for
                    oneself is what every holder of this phone does most days,
                    and a senior's own labels are not a rarer errand for having
                    a list under them. */}
                {printForOthers && (
                    <div className="pt-8">
                        <CabinetPrintTargets {...printForOthers} />
                    </div>
                )}
            </TabPanel>

            <TabPanel id="instructions" active={active}>
                <div className="pt-5">
                    <Suspense fallback={<Skeleton lines={5} />}>
                        <EmbeddedInstructions />
                    </Suspense>
                </div>
            </TabPanel>

            {/* Outside the tabs, because none of these belong to one of them:
                the way into a panel, the account and the way out are about
                whoever is holding the phone, not about the day on screen. The
                panel button keeps its size and its place above the ghost links
                — for somebody who holds one, this is the way back to their
                actual work, and it must not hide between «Мій профіль» and
                «Вийти». */}
            <div className="mt-auto flex flex-col items-center gap-3 pt-8">
                {panelAction && (
                    <Button size="lg" variant="secondary" onClick={panelAction.onClick}>
                        <SlidersHorizontal size={16} aria-hidden="true" />
                        {panelAction.label}
                    </Button>
                )}
                {/* Beside «Вийти», because the two are asked in one breath:
                    somebody who suspects their number was used from a phone
                    they do not own reaches for the way out first. This is the
                    only screen a worker with no rights ever sees, so if the
                    device list is not here, it is nowhere for most of the
                    plant. */}
                <Button variant="ghost" size="sm" onClick={() => setProfileOpen(true)}>
                    Мій профіль
                </Button>
                <Button variant="ghost" size="sm" onClick={handleLogout}>
                    Вийти з акаунта
                </Button>
            </div>

            {profileOpen && <MyProfileModal onClose={() => setProfileOpen(false)} />}
            {badgeOpen && (
                <MyBadge
                    name={workerName}
                    post={profile.data?.specialization_label}
                    photoSrc={ownPhoto('full')}
                    onClose={() => setBadgeOpen(false)}
                />
            )}
        </div>
    );
}
