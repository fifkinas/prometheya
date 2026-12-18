import { useEffect, useState, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, Home, Search } from 'lucide-react';
import { Navigate, useLocation, useNavigate, useParams } from 'react-router-dom';

import {
    Button,
    Card,
    ConnectionBadge,
    EmptyState,
    FullScreenLoader,
    TabPanel,
    Tabs,
} from '@/components/ui';
import TopBar from '@/components/layout/TopBar';
import { panelLinksFor } from '@/components/layout/panelLinks';
import type { NavItem } from '@/components/layout/types';
import { useLogout } from '@/features/auth/hooks/useLogout';
import { assistantShown, withAssistant } from '@/features/assistant/assistantRoutes';
import {
    HandedQuestionContext,
    type HandedQuestion,
    type HandedQuestionSlot,
} from '@/features/assistant/useHandedQuestion';
import GlobalSearch, { type SearchTarget } from '@/features/control-panel/GlobalSearch';
import ChangesStrip from '@/features/control-panel/changes/ChangesStrip';
import { freshBySection } from '@/features/control-panel/changes/changesCodes';
import { useChanges } from '@/features/control-panel/changes/useChanges';
import { NAV } from '@/features/control-panel/nav';
import { useDirectorData } from '@/features/control-panel/sections/useDirectorData';
import { useOpenTrialCount } from '@/features/control-panel/useOpenTrialCount';
import { useUnreadRequestCount } from '@/features/control-panel/useUnreadRequestCount';
import MyProfileModal from '@/features/profile/MyProfileModal';
import { usePersistentState } from '@/hooks/usePersistentState';
import { usePrefersReducedMotion } from '@/hooks/usePrefersReducedMotion';
import { noteServerBuild } from '@/lib/appUpdate';
import { assistantApi } from '@/api/assistant.api';
import { assistantKeys } from '@/api/queryKeys';
import { toLocalISO } from '@/lib/date';
import { CardBoundary } from '@/TabletApp/components/CardBoundary';
import { bundleLabel, rankOf } from '@/lib/roles';

import PanelHeader from './PanelHeader';
import { useLendPersonPage } from '@/features/people/personPageLink';
import PanelDock from './PanelDock';
import PanelItemBody, { type PanelItemContext } from './PanelItemBody';
import PanelNav from './PanelNav';
import {
    PanelDayContext,
    resolveDay,
    storeDay,
    useMinuteClock,
    type ChosenDay,
    type PanelDay,
} from './panelDay';
import { resolvePanelPlace, type PanelPlace } from './panelLanding';
import { ENTRY_CLASS, entryDirection, type EntryDirection } from './panelMotion';
import { usePanelPrefetch } from './panelPrefetch';
import { requestsHome } from './requestsHome';
import { PanelSuspense } from './PanelSkeleton';
import {
    SOURCE_HOME,
    openSections,
    opensSource,
    sourcePath,
    tabPath,
    type OpenTab,
    type SourceId,
} from './sections';
import { useCoarsePointer, usePanelSession } from './usePanelSession';

/** The worker id in `?worker=`, or null when there is none or it is not an id. */
function workerFromAddress(search: string): number | null {
    const id = Number(new URLSearchParams(search).get('worker'));
    return Number.isInteger(id) && id > 0 ? id : null;
}

/** `?mode=scheme` («Я-2»): «Розподіл» asked for in its «Схема» mode, or null. */
function boardModeFromAddress(search: string): 'scheme' | null {
    return new URLSearchParams(search).get('mode') === 'scheme' ? 'scheme' : null;
}

/** The control panel's remembered section, retired: the address is the state now. */
const RETIRED_TAB_KEY = 'director_active_tab';

interface PanelAppProps {
    /**
     * A person's page at `/panel/people/<id>`, drawn inside «Люди» when given.
     * Absent — such an address leads to the landing.
     */
    renderPerson?: (workerId: number) => ReactNode;
}

/** Is this tab where an item of the eight-section panel lives now (its «нове» mark, its line)? */
function homeSource(section: string, tab: string): SourceId | null {
    const hit = (Object.keys(SOURCE_HOME) as SourceId[]).find(
        (id) => SOURCE_HOME[id][0] === section && SOURCE_HOME[id][1] === tab,
    );
    return hit ?? null;
}

/**
 * «Панель» («Р-27», pass 3; P-79; ten sections since «Р-27d» 3d-3): the
 * control panel, the foreman's panel and the HR page as one application,
 * sections by rights (`sections.ts`).
 *
 * The shell: the sections in a sidebar (a desktop with a mouse) or a rail
 * (a finger up to 1280 px, any screen 768–1023 px), the bar of S8 above the
 * section, and below 768 px the phone's bar (`TopBar`) with the sections in
 * the dock at the bottom (`PanelDock`, «Р-27d» 3d-5) instead of both. The
 * address names the section and the tab. Two levels (R1): the sidebar and ONE
 * row of tabs under the section's title; a section this session opens with
 * one tab draws no row, and its title is the tab's name (R6).
 *
 * The door: when nothing opens, the panel says so in words and offers the way
 * to the cabinet. Nothing here decides a right — the registry reads the
 * session's own answer, and the server refuses every route behind an item on
 * its own.
 */
export default function PanelApp({ renderPerson }: PanelAppProps) {
    const session = usePanelSession();
    const {
        isLoading: isAuthChecking,
        isReady,
        workerId,
        fullName,
        role,
        rank,
        roleLabel,
        permissions,
        sections: allowed,
        isExternal,
        askedAboutTrials,
    } = session;
    const logout = useLogout();
    const navigate = useNavigate();
    const location = useLocation();
    const params = useParams();
    const coarse = useCoarsePointer();
    const reducedMotion = usePrefersReducedMotion();
    const prefetch = usePanelPrefetch();

    // The control panel remembered its section in the browser; the address
    // does that now, and a stale value must not be read by anything again.
    useEffect(() => {
        try {
            window.localStorage.removeItem(RETIRED_TAB_KEY);
        } catch {
            /* a blocked store has nothing to forget */
        }
    }, []);

    const viewerStep = rankOf(rank, role);
    const rights = { permissions, allowed, rank: viewerStep };
    // «ПМ-1a»: «Асистент» is drawn for its right, and without a key only for
    // whoever can set it up (`assistantShown`).
    const mayAsk = permissions.includes('use_assistant');
    const assistantStatus = useQuery({
        queryKey: assistantKeys.status(),
        queryFn: assistantApi.status,
        enabled: mayAsk,
        staleTime: 60_000,
    });
    const open = withAssistant(
        openSections(rights),
        assistantShown(assistantStatus.data, assistantStatus.isError),
    );
    // The items of the eight-section panel this session opens: the bundle's
    // list, the search and the «нове» marks still speak in their ids.
    const openIds = new Set(
        (Object.keys(SOURCE_HOME) as SourceId[]).filter((id) => opensSource(id, rights)),
    );
    const behindDoor = permissions.includes('access_control_panel');
    // R4 («Р-27d» 3d-1): the person page opens for whoever «Люди» opens for,
    // and the drawer above the router learns it from here.
    useLendPersonPage(open.some((section) => section.path === 'people'));

    // «Р-27m» (P-156 D2): the panel's day. Nothing chosen is today, off the
    // minute clock — a panel left open overnight is on the new day, where
    // `useState(todayLocalISO())` stayed on the day it opened. A choice drops
    // at the turn of the day; picking today stores nothing.
    const now = useMinuteClock();
    const today = toLocalISO(now);
    const [chosenDay, setChosenDay] = useState<ChosenDay | null>(null);
    const attDate = resolveDay(chosenDay, today);
    const setAttDate = (picked: string) => setChosenDay(storeDay(picked, today));
    const panelDay: PanelDay = {
        day: attDate,
        today,
        isToday: attDate === today,
        setDay: setAttDate,
    };
    // Persisted: a standing preference about how this director reads the day.
    // Off by default — an unsubmitted shift is the foreman's, not the board's.
    const [showDrafts, setShowDrafts] = usePersistentState<boolean>('director_show_drafts', false);

    // The director's dashboard read: only for a session behind the panel's
    // door — «Зміна» and «Штат» read their own.
    const {
        data: dashboardData,
        isLoading: isDataLoading,
        isError,
        isLive,
        dataUpdatedAt,
        refetch: loadData,
    } = useDirectorData(behindDoor ? (workerId ?? null) : null, attDate, permissions, showDrafts);

    // The open trial questions, counted on «Люди» for the two ranks they are
    // put to («Р-17»). The list lives in «Люди», so the badge needs its right.
    const openTrials = useOpenTrialCount(
        askedAboutTrials && openIds.has('people') && permissions.includes('register_workers'),
    );

    // «Звернення» («ЗК-4», P-180 D8): the tab that holds the office card for
    // this viewer, and while a written request waits unopened, its section
    // and that tab say «нове». Asked only for a reader of one of its parts.
    const requests = requestsHome({ permissions, opens: (id) => openIds.has(id) }, open);
    const unreadRequests = useUnreadRequestCount(isReady && requests !== null);

    // «Нововведення» («Ю»): one read for the «нове» marks and the line inside
    // an item; the site's version is told inside «Нововведення» itself
    // («Р-27e»). Behind the panel's right, as its route is.
    const changes = useChanges(isReady && behindDoor);
    const serverVersion = changes.data?.version;
    useEffect(() => {
        noteServerBuild(serverVersion);
    }, [serverVersion]);
    const fresh = freshBySection(
        changes.data?.entries ?? [],
        changes.data?.seen_at ?? null,
        new Set(NAV.map((item) => item.id).filter((id) => openIds.has(id))),
    );

    const [searchOpen, setSearchOpen] = useState(false);
    const [profileOpen, setProfileOpen] = useState(false);
    // A person «Люди» was asked to open. Put back to null every time the
    // palette opens, so asking for the same person twice still reads as a change.
    const [focusWorkerId, setFocusWorkerId] = useState<number | null>(null);
    // «ПМ-2f» (P-199 D4): a question the search handed to «Асистент», held
    // here in memory until the screen takes it, the way a person is handed to
    // «Люди»: never in the address, never in browser storage.
    const [handed, setHanded] = useState<HandedQuestion | null>(null);

    const segments = (params['*'] ?? '').split('/');
    const asked = resolvePanelPlace(open, segments, coarse, Boolean(renderPerson));
    // «Р-27e»: a redirect is drawn as the place it leads to, with the shell
    // around it, and the address is put right beside it (`<Navigate>` below).
    // Returning `<Navigate>` instead of the shell unmounted the sidebar, the
    // bar and the item for a commit and mounted them again after — the black
    // flash on every section click, when the sidebar still linked the bare
    // `/panel/<section>`.
    const target =
        asked.kind === 'redirect'
            ? resolvePanelPlace(
                  open,
                  asked.to.replace(/^\/panel\/?/, '').split('/'),
                  coarse,
                  Boolean(renderPerson),
              )
            : asked;
    // Every redirect names a whole address this session opens (the landing
    // or a section's first item), so a second redirect cannot happen; the
    // door is only what the type asks for.
    const place: Exclude<PanelPlace, { kind: 'redirect' }> =
        target.kind === 'redirect' ? { kind: 'door' } : target;
    const activePath = place.kind === 'tab' ? tabPath(place.section.path, place.tab.key) : null;

    // The tab already open is not opened again: no navigation, no history
    // entry, nothing drawn anew. A person asked for on it is still handed over.
    const goToPath = (path: string, worker?: number) => {
        setFocusWorkerId(worker ?? null);
        // «ЗВ-14»: over «Замовлення» may stand a battery's page (`?battery=`);
        // its own tab pressed again goes back to the list.
        const over = new URLSearchParams(location.search).has('battery');
        if (path === activePath && !over) return;
        void navigate(path);
    };
    const goTo = (id: SourceId, worker?: number) => goToPath(sourcePath(id), worker);
    const goToTab = (section: string, tab: string) => goToPath(tabPath(section, tab));

    // Ctrl+K on a desktop, ⌘K on a Mac — for a session the search has rows for.
    const searchable = Boolean(dashboardData);
    useEffect(() => {
        if (!searchable) return;
        const onKeyDown = (event: KeyboardEvent) => {
            if (event.key.toLowerCase() !== 'k' || !(event.ctrlKey || event.metaKey)) return;
            event.preventDefault();
            setFocusWorkerId(null);
            setSearchOpen(true);
        };
        window.addEventListener('keydown', onKeyDown);
        return () => window.removeEventListener('keydown', onKeyDown);
    }, [searchable]);

    // `?worker=<id>` («И-6», the board's «Відкрити картку» from its own page)
    // and `?mode=scheme` («Я-2»), read once as the panel mounts; both leave the
    // address so a reload does not ask again.
    const [arrivedFor] = useState(() => workerFromAddress(location.search));
    const [boardAsk, setBoardAsk] = useState(() => boardModeFromAddress(location.search));
    const [arrivalSeen, setArrivalSeen] = useState(false);
    if (arrivedFor !== null && !arrivalSeen) {
        setArrivalSeen(true);
        setFocusWorkerId(arrivedFor);
    }
    useEffect(() => {
        if (arrivedFor === null && boardAsk === null) return;
        const { pathname, hash } = window.location;
        window.history.replaceState(window.history.state, '', `${pathname}${hash}`);
        // Once, on arrival: the effect reads the first answer only.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);

    // The item the arrival asked for: `?worker=` is a person in «Люди»,
    // `?mode=scheme` is «Розподіл». The panel goes there once, whatever the
    // address said, when this session opens it.
    const [arrivalItem] = useState<SourceId | null>(() =>
        arrivedFor !== null ? 'people' : boardAsk !== null ? 'personnel' : null,
    );
    const arrivalPath = arrivalItem ? sourcePath(arrivalItem) : null;
    const [arrivalDone, setArrivalDone] = useState(false);
    if (arrivalPath !== null && !arrivalDone && activePath === arrivalPath) setArrivalDone(true);
    const arrivalPending =
        isReady && arrivalItem !== null && !arrivalDone && openIds.has(arrivalItem);

    // Leaving «Розподіл» forgets the ask: coming back opens the mode this
    // person left it in.
    const boardPath = sourcePath('personnel');
    const [lastPath, setLastPath] = useState<string | null>(activePath);
    if (lastPath !== activePath) {
        setLastPath(activePath);
        if (lastPath === boardPath && boardAsk !== null) setBoardAsk(null);
    }
    // «Р-27i», m1: where the screen now open came from — the side of the
    // pressed tab, or above / below for another section (`panelMotion`).
    // `drawn` is the tab the shell last drew, so a tab never drawn (the
    // landing an arrival skips, the loader's moment) is never a «from»: the
    // first paint never enters. Decided once per switch: a refetch, a badge,
    // any later render keeps it, and the entering element is keyed by the
    // tab, so it never plays again.
    const [motion, setMotion] = useState<{ drawn: string | null; entry: EntryDirection | null }>({
        drawn: null,
        entry: null,
    });

    if (isAuthChecking || !isReady) {
        return <FullScreenLoader label="Завантажуємо панель" />;
    }

    if (arrivalPending && arrivalPath !== null && arrivalPath !== activePath) {
        return <Navigate to={arrivalPath} replace />;
    }

    if (motion.drawn !== activePath) {
        setMotion({ drawn: activePath, entry: entryDirection(motion.drawn, activePath) });
    }
    const entry = motion.drawn === activePath ? motion.entry : null;

    const goToHit = (target: SearchTarget) => goTo(target.section, target.workerId);
    // «ПМ-2f» (P-199 D2): the search offers the assistant only to a session
    // whose «Асистент» is open and answers: the right and a key. A section
    // drawn for setting it up is not one to hand a question to.
    const mayHandQuestion =
        open.some((section) => section.path === 'assistant') &&
        assistantStatus.data?.configured === true;
    // «ПМ-3» A7: the search window asks and answers by itself; its button to
    // carry on hands over the conversation it started, to be opened there.
    const continueInAssistant = (threadId: number) => {
        setHanded({ text: '', threadId });
        goTo('assistant');
    };
    const handedSlot: HandedQuestionSlot = { handed, take: () => setHanded(null) };
    const canOpenBoard = openIds.has('personnel');
    const openScheme = () => {
        setBoardAsk('scheme');
        void navigate(boardPath);
    };

    const userLabel = bundleLabel(role, roleLabel);
    const links = panelLinksFor(permissions, location.pathname, isExternal).filter(
        // «Панель бригадира» is «Зміна» here.
        (link) => !(link.to === '/foreman-dashboard' && openIds.has('shift')),
    );

    // The tab's «нове»: the changes of the item that lives there now.
    const freshOf = (section: string, tab: OpenTab) => {
        const source = homeSource(section, tab.key);
        return source ? fresh.get(source) : undefined;
    };
    // «Р-17»: the open trial questions, on «Стажування» and its section.
    const trialsOf = (section: string, tab: OpenTab) =>
        section === 'people' && tab.key === 'trainees' ? openTrials : 0;
    // «ЗК-4»: an unread «Звернення» marks the tab that holds the card, by the
    // same «нове» as a change — state while it is unread, not a visit stamp.
    const unreadOn = (section: string, tab: OpenTab) =>
        unreadRequests > 0 && requests?.section === section && requests.tab === tab.key;
    const markedOf = (section: string, tab: OpenTab) =>
        Boolean(freshOf(section, tab)) || unreadOn(section, tab);

    // Each section links its first open tab by the whole address: the bare
    // `/panel/<section>` is only ever redirected («Р-27e»).
    const sectionNav: (NavItem & { to: string })[] = open.map((section) => {
        const trials = section.tabs.reduce((sum, tab) => sum + trialsOf(section.path, tab), 0);
        const dot = section.tabs.some((tab) => markedOf(section.path, tab));
        const first = section.tabs[0];
        return {
            id: section.id,
            to: first ? tabPath(section.path, first.key) : `/panel/${section.path}`,
            label: section.label,
            icon: section.icon,
            ...(trials > 0 ? { badge: trials } : {}),
            ...(dot ? { dot } : {}),
        };
    });

    const activeSection = place.kind === 'door' ? null : place.section;
    // R6: a section left with one tab is called by that tab.
    const soleTab = activeSection?.tabs.length === 1 ? activeSection.tabs[0] : undefined;
    const title = soleTab?.label ?? activeSection?.label ?? 'Панель';

    const openSearch = () => {
        setFocusWorkerId(null);
        setSearchOpen(true);
    };

    // «Р-27i», m2: a section approached in the rail or the dock starts what
    // its first tab needs (the tab its link opens).
    const prefetchSection = (id: string) => {
        const section = open.find((entry) => entry.id === id);
        const first = section?.tabs[0];
        if (section && first) prefetch(section.path, first);
    };

    // The phone's bar only: from 768 px up the search heads the sidebar and
    // the connection line sits at its foot (the rail's too), and the bar is S8's alone.
    const actions = dashboardData ? (
        <div className="flex items-center gap-2">
            {/* Below `sm` the word goes and the icon stays, at 44px; the hint
                is for a keyboard, which a tablet does not have. */}
            <Button
                variant="secondary"
                size="sm"
                onClick={() => {
                    setFocusWorkerId(null);
                    setSearchOpen(true);
                }}
                aria-label="Пошук"
                className="px-3 lg:px-4"
            >
                <Search size={16} aria-hidden="true" />
                <span className="hidden lg:inline">Пошук</span>
                <span className="ml-1 hidden rounded border border-line px-1.5 text-xs font-semibold text-ink-muted xl:inline">
                    Ctrl+K
                </span>
            </Button>
            <ConnectionBadge isLive={isLive} isError={isError} updatedAt={dataUpdatedAt} />
        </div>
    ) : undefined;

    const ctx: PanelItemContext = {
        workerId: workerId ?? null,
        fullName,
        printRole: session.printRole,
        role: role ?? null,
        rank,
        permissions,
        printFor: session.printFor,
        guards: session.guards,
        mayEndTrial: session.mayEndTrial,
        askedAboutTrials,
        dashboard: {
            data: dashboardData,
            isLoading: isDataLoading,
            isLive,
            reload: () => void loadData(),
        },
        attDate,
        setAttDate,
        showDrafts,
        setShowDrafts,
        goTo,
        goToTab,
        opens: (id) => openIds.has(id),
        openScheme: canOpenBoard ? openScheme : undefined,
        focusWorkerId,
        boardAsk,
        requestsHome: requests,
    };

    // «И-6i»: on a computer «Розподіл» fills the panel's height and the page has
    // nothing to scroll; every other tab scrolls as before.
    const fill = activePath === boardPath;

    let body: ReactNode;
    if (place.kind === 'door') {
        body = (
            <Card padding="md" className="w-full max-w-2xl">
                <EmptyState
                    icon={<AlertTriangle size={20} aria-hidden="true" />}
                    title="Панель відкрито, але жоден розділ вам не доступний"
                    description={`Право «Відкриває панель керування» відчиняє двері, а кожен розділ за ними відкриває окреме право: ${NAV.filter(
                        (item: NavItem) => item.permission,
                    )
                        .map((item) => item.label)
                        .join(', ')}. Попросіть директора додати потрібне право вашій посаді.`}
                    action={
                        isExternal ? undefined : (
                            <Button variant="secondary" onClick={() => void navigate('/cabinet')}>
                                <Home size={16} aria-hidden="true" />
                                До кабінету
                            </Button>
                        )
                    }
                />
            </Card>
        );
    } else if (place.kind === 'person') {
        body = renderPerson?.(place.workerId) ?? null;
    } else {
        const { section, tab } = place;
        const tabs = section.tabs;
        const freshHere = freshOf(section.path, tab);
        const tabId = `${section.path}-${tab.key}`;
        // The tab's own boundary, keyed by it: a lazy screen shows the tab's
        // shaped skeleton HERE, and the title and the tab row above stay put.
        const content = (
            <PanelSuspense key={tabId} shape={tab.skeleton}>
                <CardBoundary name={tab.label}>
                    <PanelItemBody
                        section={section.path}
                        tab={tab.key}
                        open={tab.open}
                        shape={tab.skeleton}
                        ctx={ctx}
                    />
                </CardBoundary>
            </PanelSuspense>
        );
        // «Р-27i», m1: the new screen enters alone, keyed by the tab (two
        // screens are never mounted together), from the side of the press —
        // and not at all under reduced motion, where its from-state would
        // otherwise be painted for one frame.
        const enter = entry && !reducedMotion ? ENTRY_CLASS[entry] : '';
        body = (
            <>
                {/* «Ю»: only the tab a change is about says so, in one line. */}
                {changes.data?.entries[0] && freshHere && (
                    <ChangesStrip entries={freshHere} upTo={changes.data.entries[0].at} />
                )}
                {/* «Р-27l» (E1): below 780 px of height the title is not drawn
                    on any tab — the lit section in the rail and the tab row
                    name the place — but it stays the page's one h1, visually
                    hidden and never `display: none`. Below 768 px of width
                    the phone bar's own h1 says the title, so this one is not
                    rendered there and a screen reader meets one heading. */}
                <h1 className="hidden text-2xl leading-tight font-bold tracking-tight text-ink md:block [@media(max-height:779px)]:md:sr-only">
                    {title}
                </h1>
                {tabs.length > 1 ? (
                    <>
                        {/* Keyed by the section: a section switch places the
                            underline afresh — it never slides in from another
                            section's row. */}
                        <Tabs
                            key={section.path}
                            variant="line"
                            label={`Розділ «${section.label}»`}
                            tabs={tabs.map((entry) => {
                                const trials = trialsOf(section.path, entry);
                                const marked = markedOf(section.path, entry);
                                return {
                                    id: `${section.path}-${entry.key}`,
                                    label: entry.label,
                                    ...(trials > 0
                                        ? { badge: trials }
                                        : marked
                                          ? { badge: 'нове' }
                                          : {}),
                                };
                            })}
                            active={tabId}
                            onChange={(id) =>
                                goToTab(section.path, id.slice(section.path.length + 1))
                            }
                            onIntent={(id) => {
                                const next = tabs.find(
                                    (entry) => `${section.path}-${entry.key}` === id,
                                );
                                if (next) prefetch(section.path, next);
                            }}
                            scrollHint
                        />
                        <TabPanel
                            key={tabId}
                            id={tabId}
                            active={tabId}
                            className={`${enter} ${fill ? 'lg:flex lg:min-h-0 lg:flex-1 lg:flex-col' : ''}`}
                        >
                            {content}
                        </TabPanel>
                    </>
                ) : (
                    <TabPanel key={tabId} nested id={tabId} active={tabId} className={enter}>
                        {content}
                    </TabPanel>
                )}
            </>
        );
    }

    return (
        <PanelDayContext.Provider value={panelDay}>
            <div
                data-testid="panel"
                className={`flex min-h-screen w-full bg-canvas text-ink ${fill ? 'lg:h-dvh lg:min-h-0' : ''}`}
            >
                {profileOpen && <MyProfileModal onClose={() => setProfileOpen(false)} />}
                {dashboardData && (
                    <GlobalSearch
                        isOpen={searchOpen}
                        onClose={() => setSearchOpen(false)}
                        workers={dashboardData.workers}
                        materials={dashboardData.materials}
                        permissions={permissions}
                        sections={NAV.map((entry) => entry.id).filter((id) => openIds.has(id))}
                        onGo={goToHit}
                        {...(mayHandQuestion ? { onContinue: continueInAssistant } : {})}
                    />
                )}

                <PanelNav
                    sections={sectionNav}
                    active={activeSection?.id ?? ''}
                    onIntent={prefetchSection}
                    onSearch={dashboardData ? openSearch : undefined}
                    footer={
                        dashboardData ? (
                            <ConnectionBadge
                                isLive={isLive}
                                isError={isError}
                                updatedAt={dataUpdatedAt}
                                rail
                            />
                        ) : undefined
                    }
                />

                <div className={`flex min-w-0 flex-1 flex-col ${fill ? 'lg:min-h-0' : ''}`}>
                    <PanelHeader
                        now={now}
                        fullName={fullName}
                        roleLabel={userLabel}
                        links={links}
                        onOpenProfile={() => setProfileOpen(true)}
                        onLogout={() => void logout()}
                    />
                    {/* Below 768: the phone's bar — the title, who is signed in,
                    the bar's controls behind its «Меню». The sections are the
                    dock at the bottom (3d-5), never a strip up here. */}
                    <TopBar
                        className="md:hidden"
                        title={title}
                        actions={actions}
                        permissions={permissions}
                        isExternal={isExternal}
                        userName={fullName}
                        roleLabel={userLabel}
                        onLogout={() => void logout()}
                        onOpenProfile={() => setProfileOpen(true)}
                    />
                    {/* A <div>, not <main>: App.tsx renders the one <main> around
                    every route. Below 768 it leaves the dock's height free
                    under itself, so the last row is never under the glass. */}
                    <div
                        className={`flex flex-1 flex-col gap-3.5 px-4 pt-4 md:px-6 md:pt-[18px] md:pb-6 ${
                            open.length > 0
                                ? 'pb-[calc(var(--panel-dock-h)+env(safe-area-inset-bottom)+16px)]'
                                : 'pb-4'
                        } ${fill ? 'lg:min-h-0' : ''}`}
                    >
                        {/* The query travels along: `?model=` (the Telegram link to
                        «Налаштування моделі»), `?worker=`, `?mode=scheme`. */}
                        {asked.kind === 'redirect' && (
                            <Navigate to={`${asked.to}${location.search}`} replace />
                        )}
                        {/* «Р-27e»: the content area's own boundary. An item that
                        suspends — a lazy screen (the person page, «Розподіл»),
                        a chart's chunk without a nearer boundary — shows this
                        skeleton here, and the sidebar and the bar stay; without
                        it the suspension reached App.tsx's route fallback and
                        blanked the whole page. Keyed by what is drawn, so a new
                        item gets a fresh boundary: the router runs navigations
                        inside `startTransition`, which would otherwise keep the
                        previous item on screen with no sign that a click took. */}
                        <PanelSuspense
                            key={
                                place.kind === 'tab'
                                    ? `section-${place.section.path}`
                                    : place.kind === 'person'
                                      ? `person-${place.workerId}`
                                      : place.kind
                            }
                            shape={place.kind === 'tab' ? place.tab.skeleton : 'cards'}
                        >
                            <HandedQuestionContext.Provider value={handedSlot}>
                                {body}
                            </HandedQuestionContext.Provider>
                        </PanelSuspense>
                    </div>
                </div>

                {/* Below 768: the sections under the thumb, «Ще» for the rest. */}
                <PanelDock
                    sections={sectionNav}
                    active={activeSection?.id ?? ''}
                    onIntent={prefetchSection}
                />
            </div>
        </PanelDayContext.Provider>
    );
}
