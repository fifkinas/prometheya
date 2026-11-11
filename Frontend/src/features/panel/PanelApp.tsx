import { Suspense, useEffect, useState, type ReactNode } from 'react';
import { AlertTriangle, Home, Search } from 'lucide-react';
import { Navigate, useLocation, useNavigate, useParams } from 'react-router-dom';

import {
    Button,
    Card,
    ConnectionBadge,
    EmptyState,
    FullScreenLoader,
    Skeleton,
    TabPanel,
    Tabs,
} from '@/components/ui';
import TopBar from '@/components/layout/TopBar';
import { panelLinksFor } from '@/components/layout/panelLinks';
import type { NavItem } from '@/components/layout/types';
import { useLogout } from '@/features/auth/hooks/useLogout';
import GlobalSearch, { type SearchTarget } from '@/features/control-panel/GlobalSearch';
import ChangesStrip from '@/features/control-panel/changes/ChangesStrip';
import { freshBySection } from '@/features/control-panel/changes/changesCodes';
import { useChanges } from '@/features/control-panel/changes/useChanges';
import { NAV } from '@/features/control-panel/nav';
import { useDirectorData } from '@/features/control-panel/sections/useDirectorData';
import { useOpenTrialCount } from '@/features/control-panel/useOpenTrialCount';
import MyProfileModal from '@/features/profile/MyProfileModal';
import { usePersistentState } from '@/hooks/usePersistentState';
import { noteServerBuild } from '@/lib/appUpdate';
import { todayLocalISO } from '@/lib/date';
import { CardBoundary } from '@/TabletApp/components/CardBoundary';
import { bundleLabel, rankOf } from '@/lib/roles';

import PanelHeader from './PanelHeader';
import PanelItemBody, { type PanelItemContext } from './PanelItemBody';
import PanelNav from './PanelNav';
import { resolvePanelPlace, type PanelPlace } from './panelLanding';
import { itemPath, openSections, type PanelItemId } from './sections';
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

/**
 * «Панель» («Р-27», pass 3; P-79): the control panel, the foreman's panel and
 * the HR page as one application, eight sections by rights (`sections.ts`).
 *
 * The shell: the sections in a sidebar (a desktop with a mouse) or a rail
 * (a finger up to 1280 px, any screen 768–1023 px), the bar of S8 above the
 * section, and below 768 px the phone's strip (`TopBar`) instead of both. The
 * address names the section and the item; a section with more than one open
 * item draws them as a row of tabs under its heading.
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
    const open = openSections({ permissions, allowed, rank: viewerStep });
    const openIds = new Set(open.flatMap((section) => section.items.map((item) => item.id)));
    const behindDoor = permissions.includes('access_control_panel');

    const [attDate, setAttDate] = useState<string>(todayLocalISO());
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
    const activeItem = place.kind === 'item' ? place.item.id : null;

    // The item already open is not opened again: no navigation, no history
    // entry, nothing drawn anew. A person asked for on it is still handed over.
    const goTo = (id: PanelItemId, worker?: number) => {
        setFocusWorkerId(worker ?? null);
        if (id === activeItem) return;
        void navigate(itemPath(id));
    };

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
    const [arrivalItem] = useState<PanelItemId | null>(() =>
        arrivedFor !== null ? 'people' : boardAsk !== null ? 'personnel' : null,
    );
    const [arrivalDone, setArrivalDone] = useState(false);
    if (arrivalItem !== null && !arrivalDone && activeItem === arrivalItem) setArrivalDone(true);
    const arrivalPending =
        isReady && arrivalItem !== null && !arrivalDone && openIds.has(arrivalItem);

    // Leaving «Розподіл» forgets the ask: coming back opens the mode this
    // person left it in.
    const [lastItem, setLastItem] = useState<PanelItemId | null>(activeItem);
    if (lastItem !== activeItem) {
        setLastItem(activeItem);
        if (lastItem === 'personnel' && boardAsk !== null) setBoardAsk(null);
    }

    if (isAuthChecking || !isReady) {
        return <FullScreenLoader label="Завантажуємо панель" />;
    }

    if (arrivalPending && arrivalItem !== activeItem) {
        return <Navigate to={itemPath(arrivalItem)} replace />;
    }

    const goToHit = (target: SearchTarget) => goTo(target.section, target.workerId);
    const canOpenBoard = openIds.has('personnel');
    const openScheme = () => {
        setBoardAsk('scheme');
        void navigate(itemPath('personnel'));
    };

    const userLabel = bundleLabel(role, roleLabel);
    const links = panelLinksFor(permissions, location.pathname, isExternal).filter(
        // «Панель бригадира» is «Зміна» here.
        (link) => !(link.to === '/foreman-dashboard' && openIds.has('shift')),
    );

    // Each section links its first open item by the whole address: the bare
    // `/panel/<section>` is only ever redirected («Р-27e»).
    const sectionNav: (NavItem & { to: string })[] = open.map((section) => {
        const trials = section.items.some((item) => item.id === 'people') ? openTrials : 0;
        const dot = section.items.some((item) => fresh.has(item.id));
        const first = section.items[0];
        return {
            id: section.id,
            to: first ? itemPath(first.id) : `/panel/${section.path}`,
            label: section.label,
            icon: section.icon,
            ...(trials > 0 ? { badge: trials } : {}),
            ...(dot ? { dot } : {}),
        };
    });

    const activeSection = place.kind === 'door' ? null : place.section;
    const title = activeSection?.label ?? 'Панель';

    const openSearch = () => {
        setFocusWorkerId(null);
        setSearchOpen(true);
    };

    // The phone's strip only: from 768 px up the search heads the sidebar and
    // the connection line sits at its foot, and the bar is S8's alone.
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
        openScheme: canOpenBoard ? openScheme : undefined,
        focusWorkerId,
        boardAsk,
        paymentsOpen: openIds.has('payments'),
    };

    // «И-6i»: on a computer «Розподіл» fills the panel's height and the page has
    // nothing to scroll; every other item scrolls as before.
    const fill = activeItem === 'personnel';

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
        const { section, item } = place;
        const items = section.items;
        const freshHere = fresh.get(item.id);
        body = (
            <>
                {/* «Ю»: only the item a change is about says so, in one line. */}
                {changes.data?.entries[0] && freshHere && (
                    <ChangesStrip entries={freshHere} upTo={changes.data.entries[0].at} />
                )}
                <h1 className="hidden text-2xl leading-tight font-bold tracking-tight text-ink md:block">
                    {section.label}
                </h1>
                {items.length > 1 ? (
                    <>
                        <Tabs
                            variant="line"
                            label={`Розділ «${section.label}»`}
                            tabs={items.map((entry) => {
                                const trials = entry.id === 'people' ? openTrials : 0;
                                const marked = fresh.has(entry.id);
                                return {
                                    id: entry.id,
                                    label: entry.label,
                                    ...(trials > 0
                                        ? { badge: trials }
                                        : marked
                                          ? { badge: 'нове' }
                                          : {}),
                                };
                            })}
                            active={item.id}
                            onChange={(id) => goTo(id as PanelItemId)}
                            scrollHint
                        />
                        <TabPanel
                            id={item.id}
                            active={item.id}
                            {...(fill && {
                                className: 'lg:flex lg:min-h-0 lg:flex-1 lg:flex-col',
                            })}
                        >
                            <CardBoundary key={item.id} name={item.label}>
                                <PanelItemBody id={item.id} ctx={ctx} />
                            </CardBoundary>
                        </TabPanel>
                    </>
                ) : (
                    <TabPanel nested id={item.id} active={item.id}>
                        <CardBoundary key={item.id} name={item.label}>
                            <PanelItemBody id={item.id} ctx={ctx} />
                        </CardBoundary>
                    </TabPanel>
                )}
            </>
        );
    }

    return (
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
                />
            )}

            <PanelNav
                sections={sectionNav}
                active={activeSection?.id ?? ''}
                onSearch={dashboardData ? openSearch : undefined}
                footer={
                    dashboardData ? (
                        <ConnectionBadge
                            isLive={isLive}
                            isError={isError}
                            updatedAt={dataUpdatedAt}
                        />
                    ) : undefined
                }
            />

            <div className={`flex min-w-0 flex-1 flex-col ${fill ? 'lg:min-h-0' : ''}`}>
                <PanelHeader
                    fullName={fullName}
                    roleLabel={userLabel}
                    links={links}
                    onOpenProfile={() => setProfileOpen(true)}
                    onLogout={() => void logout()}
                />
                {/* Below 768: the phone's strip of sections, with the bar's
                    controls behind its «Меню». */}
                <TopBar
                    className="md:hidden"
                    title={title}
                    actions={actions}
                    nav={sectionNav}
                    active={activeSection?.id ?? ''}
                    onSelect={(id) => {
                        if (id === activeSection?.id) return;
                        const target = sectionNav.find((section) => section.id === id);
                        if (target) void navigate(target.to);
                    }}
                    permissions={permissions}
                    isExternal={isExternal}
                    userName={fullName}
                    roleLabel={userLabel}
                    onLogout={() => void logout()}
                    onOpenProfile={() => setProfileOpen(true)}
                />
                {/* A <div>, not <main>: App.tsx renders the one <main> around
                    every route. It is the panel the phone strip switches, so
                    its tabs' `aria-controls` land somewhere. */}
                <div
                    id={activeSection ? `panel-${activeSection.id}` : undefined}
                    role={activeSection ? 'tabpanel' : undefined}
                    aria-labelledby={activeSection ? `tab-${activeSection.id}` : undefined}
                    className={`flex flex-1 flex-col gap-3.5 px-4 py-4 md:px-6 md:pt-[18px] md:pb-6 ${
                        fill ? 'lg:min-h-0' : ''
                    }`}
                >
                    {asked.kind === 'redirect' && <Navigate to={asked.to} replace />}
                    {/* «Р-27e»: the content area's own boundary. An item that
                        suspends — a lazy screen (the person page, «Розподіл»),
                        a chart's chunk without a nearer boundary — shows this
                        skeleton here, and the sidebar and the bar stay; without
                        it the suspension reached App.tsx's route fallback and
                        blanked the whole page. Keyed by what is drawn, so a new
                        item gets a fresh boundary: the router runs navigations
                        inside `startTransition`, which would otherwise keep the
                        previous item on screen with no sign that a click took. */}
                    <Suspense
                        key={
                            place.kind === 'item'
                                ? place.item.id
                                : place.kind === 'person'
                                  ? `person-${place.workerId}`
                                  : place.kind
                        }
                        fallback={
                            <div data-testid="panel-content-loading">
                                <Skeleton lines={8} />
                            </div>
                        }
                    >
                        {body}
                    </Suspense>
                </div>
            </div>
        </div>
    );
}
