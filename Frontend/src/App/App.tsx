import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { lazy, Suspense } from 'react';

import { InstructionsPageUnavailable } from '@/features/instructions/ChunkUnavailable';
import { ControlPanelRedirect } from '@/features/panel/PanelRedirects';
import HallRedirect from '@/features/personnel/HallRedirect';
import { ProfileDrawerProvider } from '@/features/people/ProfileDrawerProvider';

import { PasswordChangeGate } from './PasswordChangeGate';
import { PromotionGate } from './PromotionGate';
import { RoleChangeNotice } from './RoleChangeNotice';
import { SessionExpiredGate } from './SessionExpiredGate';
import { ViewAsBanner } from './ViewAsBanner';

/**
 * Every route is loaded on demand.
 *
 * These were static imports, so a single chunk held the kiosk, the phone
 * cabinet, the foreman panel, the director dashboard, HR and the warehouse.
 * Lighthouse measured 157 KiB of that 187 KiB chunk as unused on the shop-floor
 * TV page (`/tv`, retired 11.11.2026, «Р-27b»): it downloaded and parsed every
 * management screen in the product in order to show a leaderboard, on a device
 * that never navigated anywhere else.
 *
 * It matters most on the screens that are not personal computers -- the
 * station tablets and PCs, which run unattended for a whole shift.
 *
 * The service worker precaches the chunks, so the extra request happens once per
 * deploy rather than once per load.
 */
const MobileAuth = lazy(() => import('@/MobileAuth/MobileAuth.tsx'));
const ForemanConfirm = lazy(() => import('@/TabletApp/components/ForemanConfirm.tsx'));
const ReadOnlyShift = lazy(() => import('@/TabletApp/components/ReadOnlyShift.tsx'));
const ForemanDashboardDirect = lazy(
    () => import('@/TabletApp/components/ForemanDashboardDirect.tsx'),
);
// «Панель» («Р-27», pass 3): the control panel, the foreman's panel inside it
// and the HR page, one application with sections by rights.
const PanelApp = lazy(() => import('@/features/panel/PanelApp.tsx'));
const WarehouseApp = lazy(() => import('@/TabletApp/components/WarehouseApp.tsx'));
const WorkplaceBindScreen = lazy(() => import('@/features/workplace/WorkplaceBindScreen.tsx'));
const StationApp = lazy(() => import('@/features/stations/StationApp.tsx'));
const PersonnelBoard = lazy(() => import('@/features/personnel/PersonnelBoard.tsx'));
// «Р-27» pass 3: one person's card and dossier as a page.
const PersonPage = lazy(() => import('@/features/people/PersonPage.tsx'));
// «ПГ-5b»: «Допомога за столом» on a phone and on paper; no sign-in.
const HelpPage = lazy(() => import('@/features/guide/HelpPage.tsx'));
const HelpPrint = lazy(() => import('@/features/guide/HelpPrint.tsx'));
// The one route whose chunk the service worker does NOT precache
// (vite.config.ts, «З-11»): the station screens install the precache and
// never open an instruction. So it is also the one route whose import can
// fail on a device that has the app: an offline phone opening a link to an
// instruction gets a sentence and a reload, not the root error screen.
const InstructionsViewer = lazy(() =>
    import('@/features/instructions/InstructionsViewer.tsx').catch(() => ({
        default: InstructionsPageUnavailable,
    })),
);

/**
 * Deliberately blank, and deliberately the same shape as what replaces it.
 *
 * A spinner here would be a layout shift in waiting: it occupies a different box
 * from the screen that follows, so the first paint would move. `min-h-screen
 * bg-canvas` matches the root element of every route, which makes the swap
 * invisible. The chunk comes from the service worker or the same LAN, so there
 * is nothing worth announcing in between.
 *
 * The test id is for `e2e/panel-nav.spec.ts` («Р-27e»): a switch inside
 * «Панель» must never reach this fallback — the panel's content area has its
 * own boundary.
 */
function RouteFallback() {
    return <div data-testid="route-fallback" className="min-h-screen bg-canvas" />;
}

export default function App() {
    return (
        <BrowserRouter>
            {/* One <main> for the whole application.
                There was no <main> anywhere, so Lighthouse reported
                landmark-one-main on all nine routes: a screen reader user had no
                way to skip to the primary content and had to listen through the
                header on every screen. It wraps the router rather than each page
                so that <main> can never appear twice on one page, which breaks
                the landmark just as thoroughly as its absence. */}
            {/* Outside <main> and outside <Routes>: each must survive every
                navigation and cover whatever screen is on top. All three
                render nothing until they have something to say, and none of
                them appears on a station screen — see unattendedRoutes.ts.

                Order is the stacking order they were given: the password gate
                sits above the modal layer, so a role notice underneath it
                waits its turn rather than competing for the same click. */}
            {/* «К-N15»: whose screen this is, when it is not your own. First
                in the document and in normal flow, so it sits above every
                route's header instead of covering it. */}
            <ViewAsBanner />
            <SessionExpiredGate />
            <RoleChangeNotice />
            <PasswordChangeGate />
            {/* «Х-4»: a promotion still waiting for its password or its bot.
                Last, so it stacks above the password gate it shares a layer
                with — the two never stand at once. */}
            <PromotionGate />
            {/* «Р-27» pass 3: the person card over any screen, from `?person=<id>`. */}
            <ProfileDrawerProvider />
            <main>
                <Suspense fallback={<RouteFallback />}>
                    <Routes>
                        {/* Home page (phone/desktop) -- profile or registration */}
                        <Route path="/" element={<MobileAuth />} />

                        {/* The worker cabinet, reachable by choice: `/` sends a
                            panel holder to their panel, so the panels' own
                            «Кабінет працівника» link needs a door that does not
                            bounce them straight back. */}
                        <Route path="/cabinet" element={<MobileAuth cabinet />} />

                        {/* Redirect from the old link so existing QR codes keep working. */}
                        <Route path="/auth" element={<Navigate to="/" replace />} />

                        {/* Retired screens. The wall kiosk `/tablet` («СК-9b»)
                            and the shop-floor display `/tv` («Р-27b») went on
                            11.11.2026; an old bookmark lands on the login page
                            rather than on a blank one. Two named paths and no
                            catch-all: a `*` would dress a future routing
                            mistake as the login page. */}
                        <Route path="/tablet" element={<Navigate to="/" replace />} />
                        <Route path="/tv" element={<Navigate to="/" replace />} />

                        {/* The remaining system screens */}
                        <Route path="/foreman-confirm" element={<ForemanConfirm />} />
                        <Route path="/read-only-shift/:shiftId" element={<ReadOnlyShift />} />
                        <Route path="/foreman-dashboard" element={<ForemanDashboardDirect />} />
                        {/* «Р-27» pass 3: `/panel/people/<id>` is the person page,
                            drawn by the panel inside «Люди». */}
                        <Route
                            path="/panel/*"
                            element={
                                <PanelApp
                                    renderPerson={(workerId) => (
                                        <PersonPage workerId={workerId} inPanel />
                                    )}
                                />
                            }
                        />
                        {/* Old bookmarks and muscle memory: the control panel,
                            "/director" before it and the HR page live on as
                            redirects into «Панель». */}
                        <Route path="/control-panel/*" element={<ControlPanelRedirect />} />
                        <Route path="/director" element={<Navigate to="/panel" replace />} />
                        <Route path="/warehouse" element={<WarehouseApp />} />
                        <Route
                            path="/hr-dashboard"
                            element={<Navigate to="/panel/people/list" replace />}
                        />
                        {/* A worker's phone at a table's QR (batch «З», «З-5»). */}
                        <Route path="/w/:code" element={<WorkplaceBindScreen />} />
                        {/* The wall PC at a table (batch «З», «З-6»). The
                            bare path is a PC that has not been told which
                            bench it stands at («О-4»): the kiosk unit is the
                            same on every station, so the screen opens the
                            table it remembers, or asks for its sticker. */}
                        <Route path="/station" element={<StationApp />} />
                        <Route path="/station/:code" element={<StationApp />} />
                        {/* The hall plan («О-5») is drawn in «Розподіл» since «Я»
                            (17.10.2026): the scheme lies under every plan, and
                            its editor is the board's «Схема» mode. */}
                        <Route path="/hall" element={<HallRedirect />} />
                        {/* «Розподіл персоналу» («И-6»): rank 5 and up arranges
                            the plant's people; the door is the profile's bottom. */}
                        <Route path="/personnel" element={<PersonnelBoard />} />
                        {/* The instructions knowledge base (batch «З», «З-11»):
                            any signed-in reader, the lists and one instruction. */}
                        <Route path="/instructions" element={<InstructionsViewer />} />
                        <Route path="/instructions/:id" element={<InstructionsViewer />} />
                        {/* «Допомога за столом» («ПГ-5b»): open to anybody, it
                            asks the server nothing. `/help/print` is the paper. */}
                        <Route path="/help" element={<HelpPage />} />
                        <Route path="/help/print" element={<HelpPrint />} />
                        <Route path="/help/:id" element={<HelpPage />} />
                    </Routes>
                </Suspense>
            </main>
        </BrowserRouter>
    );
}
