import { useLayoutEffect, useRef, useState, type CSSProperties } from 'react';
import { useNavigate } from 'react-router-dom';
import {
    AlertTriangle,
    ClipboardCheck,
    Hammer,
    LogOut,
    Package,
    Printer,
    Save,
    SlidersHorizontal,
    Table2,
    UserRound,
    Users,
    type LucideIcon,
} from 'lucide-react';
import type { WorkerInfo } from '@/types';
import { Button, TabPanel, Tabs, useConfirm, useToast } from '@/components/ui';
import PageHeader from '@/components/layout/PageHeader';
import MyProfileModal from '@/features/profile/MyProfileModal';
import { useForemanDashboard } from '@/TabletApp/components/useForemanDashboard';
import OfflineShiftNotice from '@/features/foreman/OfflineShiftNotice';
import { useOfflineShiftReplay } from '@/features/foreman/useOfflineShiftReplay';
import { useReopenShiftMutation } from '@/features/foreman/api/foremanMutations';
import { useTraineePromotionsQuery } from '@/features/foreman/api/foremanQueries';
import { stationErrorText } from '@/features/stations/stationErrors';
import { useForemanStore, type ForemanStep } from '@/store/useForemanStore';

// Tab and modal imports
import AttendanceTab from '@/TabletApp/components/tabs/AttendanceTab';
import WorkLogsTab from '@/TabletApp/components/tabs/WorkLogsTab';
import DefectsTab from '@/TabletApp/components/tabs/DefectsTab';
import TablesTab from '@/TabletApp/components/tabs/TablesTab';
import ForemanWarehouseTab from '@/TabletApp/components/tabs/ForemanWarehouseTab';
import ConfirmModal from '@/TabletApp/components/modals/ConfirmModal';
import AbsenceModal from '@/TabletApp/components/modals/AbsenceModal';
import TraineePromotionModal from '@/TabletApp/components/modals/TraineePromotionModal';
import { useTraineeSnooze } from '@/TabletApp/components/useTraineeSnooze';
import PrintPanel from '@/features/staff/PrintPanel';
import type { PrintFor } from '@/features/staff/printTargets';
import type { PrintRole } from '@/api/staff.api';
import RegisterWorkerPanel from '@/features/staff/RegisterWorkerPanel';
import { ShiftStatusBar } from '@/TabletApp/components/ShiftStatusBar';
import ForemanNewPhones from '@/TabletApp/components/ForemanNewPhones';

/**
 * What this panel does, each behind the right that makes it possible
 * («Л-3», «О-4»).
 *
 * A tab nobody may open is not drawn at all. Below `md` the visible ones
 * share the width of a phone in a dock under the thumb, and «Штат» — the
 * one a foreman has no right to — was the tab that pushed «Друк» off the
 * edge of a 360px screen with nothing on screen to say it was there.
 *
 * «Столи» is the fifth, and its cost is stated rather than hidden: a
 * foreman who holds every right here reads «Виробіток» at 360px with the
 * word filling its tab to the last pixel. It is worth the width because
 * the person who narrows a bench to welders is standing beside it, and
 * the only other place to do it is a desktop in another building.
 *
 * «Склад» («Ж-4b») is the sixth and the last, so no tab moves under a
 * thumb that knows where it is. It is a tab rather than a block inside
 * «Виробіток» because a take is not output: the foreman on his way to the
 * warehouse looks for «Склад».
 *
 * Six tabs share a 360px strip at about 51px each, and «Виробіток» is
 * wider than that — for every foreman, since the «Бригадир» bundle holds
 * all six rights. It used to end in an ellipsis; now it takes two lines,
 * «Виробі-» over «ток» (owner's «a», «В-27», 23.10.2026: every tab whole,
 * nothing scrolls or moves under the finger, the dock grows by a line).
 * The break is a soft hyphen written into the word, not `hyphens: auto`:
 * the Ukrainian dictionary is missing from some Android WebViews, and
 * without it the word would overflow instead of breaking. A soft hyphen
 * breaks only where the word does not fit, so the same label stays one
 * line on a wider phone and beside its icon on the tablet. The screen
 * reader is given the word without it, so «Виробіток» is read as one word.
 */
const TABS: { id: ForemanStep; need: string; icon: LucideIcon; word: string }[] = [
    { id: 'ATTENDANCE', need: 'submit_reports', icon: ClipboardCheck, word: 'Явка' },
    { id: 'WORK_LOGS', need: 'submit_reports', icon: Hammer, word: 'Виробі\u00ADток' },
    { id: 'PRINT', need: 'print_labels', icon: Printer, word: 'Друк' },
    { id: 'STAFF', need: 'register_workers', icon: Users, word: 'Штат' },
    { id: 'TABLES', need: 'manage_production', icon: Table2, word: 'Столи' },
    { id: 'WAREHOUSE', need: 'submit_reports', icon: Package, word: 'Склад' },
];

/**
 * Icon over word on a phone, icon beside word on the tablet.
 *
 * `w-full` on the word is what makes it wrap: in a column flex box a child
 * is sized by its content first, so «Виробіток» would widen its tab instead
 * of breaking at its soft hyphen — and six tabs cannot share 360px if one
 * of them decides how wide it is. `whitespace-normal` undoes the tab's
 * `nowrap`, under which a soft hyphen never breaks; at most two lines,
 * since every word here has at most one. From `md` the row has room and
 * stays one line, as it was.
 *
 * The visible word is `aria-hidden` and the plain word beside it is what a
 * screen reader reads: a soft hyphen in an accessible name is read by some
 * readers as a break, «Виробі ток».
 */
/**
 * The tabs of «Панель › Зміна» this book is drawn as («Р-27d»):
 * «Люди і години», «Виробіток» and, since 3d-2, «Брак» — the defect form that used to
 * sit inside «Виробіток»'s history modal. «Брак» is never in the dock of six:
 * the book is drawn only inside the panel now, where the section's row names
 * it.
 */
export type ShiftTab = 'ATTENDANCE' | 'WORK_LOGS' | 'DEFECTS';

function tabLabel(Icon: LucideIcon, word: string) {
    const plain = word.replaceAll('\u00AD', '');
    return (
        <span className="flex w-full min-w-0 flex-col items-center gap-0.5 md:flex-row md:justify-center md:gap-2">
            <Icon size={18} aria-hidden="true" className="shrink-0" />
            <span
                aria-hidden="true"
                className="w-full min-w-0 text-center text-xs leading-4 whitespace-normal md:w-auto md:text-sm md:whitespace-nowrap"
            >
                {word}
            </span>
            <span className="sr-only">{plain}</span>
        </span>
    );
}

/**
 * The save bar's line, by what it is about. Never by colour alone: a failure is
 * bold as well, and a warning carries its icon.
 */
const STATUS_TONE = {
    error: 'font-semibold text-danger',
    warning: 'text-warning',
    success: 'text-success',
    '': 'text-ink',
} as const;

export default function ForemanDashboard({
    foremanCode,
    permissions,
    printFor = 'nobody',
    selfName = '',
    selfPrintRole = null,
    askedAboutTrials = false,
    earliestKindSince = null,
    onLogout,
    logoutLabel = 'Вийти',
    embedded = false,
    tab,
    onTab,
}: {
    foremanCode: string;
    permissions: string[];
    /**
     * How far this session prints for other people («Л-1»), straight from
     * check-session. Threaded rather than recomputed: the answer is a right
     * AND a post's trade, and only the server holds both.
     */
    printFor?: PrintFor;
    /**
     * The holder's own name and the sticker series his post suggests, from
     * check-session («Ч-4»): «Друк» draws his «Я — …» row from them, so his own
     * labels never depend on «Може відмічати себе».
     */
    selfName?: string;
    selfPrintRole?: PrintRole | null;
    /**
     * Whether the trial question is put to this session at all («Р-17»,
     * owner 20.09.2026: «Груп лідер» and «Керівник зміни»). Straight from
     * check-session for the same reason as `printFor`: the rule is a rank,
     * the client knows only a permission list.
     */
    askedAboutTrials?: boolean;
    /**
     * «Ж-11b»: the session's floor for a date of «Оформлення», for the
     * registration form on «Штат» (check-session's `guards.employment`).
     */
    earliestKindSince?: string | null | undefined;
    /** The header's way out. The panel («Зміна», `embedded`) has its own. */
    onLogout?: () => void;
    /**
     * What that button actually does on this screen. A director who opened the
     * foreman panel from the control panel is only stepping back into it — the
     * button said «Вийти» and signed nobody out of anything.
     */
    logoutLabel?: string;
    /**
     * Drawn inside «Панель» as «Зміна» («Р-27», pass 3), the way
     * `PersonnelBoard` is drawn inside «Розподіл»: no header of its own (the
     * panel's bar says who is signed in and carries «Вийти»), no page frame,
     * and the save bar stands at the foot of the section from `md` up instead
     * of across the whole window, where it would lie over the panel's rail.
     * Its tab strip stays — it is the section's own row of sub-sections.
     */
    embedded?: boolean;
    /**
     * «Р-27d» 3d-3: the tab of «Зміна» this is — «Люди і години»,
     * «Виробіток» or (3d-2) «Брак». Given, the strip of six is not drawn: the
     * shift's tabs are the section's, and «Друк», «Штат», «Столи» and «Склад»
     * moved to their own sections. A jump to another tab goes through `onTab`.
     */
    tab?: ShiftTab | undefined;
    onTab?: ((tab: ShiftTab) => void) | undefined;
}) {
    const navigate = useNavigate();
    const { foremanStep, setForemanStep, modalConfig, setModalConfig } = useForemanStore();

    const visible = TABS.filter(
        (entry) => permissions.includes(entry.need) && (tab === undefined || entry.id === tab),
    );
    const shows = (id: ForemanStep) => visible.some((entry) => entry.id === id);
    const hasDock = tab === undefined && visible.length > 0;

    // The dock is as tall as its tabs («В-27»): one line of words where they
    // fit, two where «Виробіток» breaks. The save bar above it and the room
    // the column leaves under itself read that height from `--dock-h`, so it
    // is measured rather than guessed — a fixed 88px would leave a blank
    // line under four short tabs, a fixed 72px would push the save bar onto
    // the second line of «Виробі-ток». The dock's own floor is the constant
    // 4.5rem and never the variable, or a dock that grew once could never
    // shrink back. `paddingBottom` is the safe area, which the three users
    // of the variable add themselves.
    const dockRef = useRef<HTMLDivElement>(null);
    const [dockH, setDockH] = useState<number | null>(null);
    useLayoutEffect(() => {
        const el = dockRef.current;
        if (!el) return;
        const read = () => {
            const h = Math.round(
                el.offsetHeight - (parseFloat(getComputedStyle(el).paddingBottom) || 0),
            );
            // Zero is a dock not laid out yet (or jsdom): keep the default.
            if (h > 0) setDockH((prev) => (prev === h ? prev : h));
        };
        read();
        const ro = new ResizeObserver(read);
        ro.observe(el);
        return () => ro.disconnect();
    }, [hasDock]);
    // The remembered tab belongs to the device, not to the person: a tablet
    // keeps whatever the last foreman was reading. This one's rights may be
    // narrower, so the render falls back — and the store is left alone, or a
    // senior walking past would erase the foreman's place on his own panel.
    const activeTab: ForemanStep | 'DEFECTS' =
        tab ?? (shows(foremanStep) ? foremanStep : (visible[0]?.id ?? 'ATTENDANCE'));
    const canSubmit = permissions.includes('submit_reports');
    // The shift's two bars cost 128px of a 640px screen. Below `md` they
    // belong to the tabs that are about the shift; from `md` up there is
    // room and they stay on all of them.
    const shiftChrome =
        activeTab === 'ATTENDANCE' || activeTab === 'WORK_LOGS' || activeTab === 'DEFECTS'
            ? ''
            : 'hidden md:block';

    // «СК-43»: the reports a close with no network kept on this device are
    // sent from here, wherever the book is open — and said at the top of it.
    const offlineReports = useOfflineShiftReplay({ foremanCode, enabled: canSubmit });
    const { state, actions, computed } = useForemanDashboard({
        foremanCode,
        enabled: canSubmit,
        reportWaiting: offlineReports.rows.some(
            (row) => row.owner === 'own' && row.state === 'waiting',
        ),
    });
    const confirm = useConfirm();
    const toast = useToast();
    const reopenShiftMut = useReopenShiftMutation();
    // Trial periods that ended overnight. Gated on the right rather than on
    // the screen: a director who opened this panel from the control panel is
    // standing at the same tablet and may answer the same question.
    // Nobody else's tablet even asks for the list («Р-17»): a senior or a
    // foreman who may not answer has no use for the rows.
    const traineePromotions = useTraineePromotionsQuery(canSubmit && askedAboutTrials);
    const trainees = useTraineeSnooze(traineePromotions.data);

    const [absenceModalOpen, setAbsenceModalOpen] = useState(false);
    const [profileOpen, setProfileOpen] = useState(false);
    const [selectedWorkerForAbsence, setSelectedWorkerForAbsence] = useState<WorkerInfo | null>(
        null,
    );

    // An exported shift is already inside a report on Google Drive. Its own
    // foreman may still pull it back (owner decision) — that is the only way to
    // fix a mistake noticed after the evening export — but he has to be told
    // plainly what it costs, because the day then needs a fresh file.
    const isExported = state.shiftStatus === 'exported';
    const isSubmitted = state.shiftStatus === 'closed' || isExported;

    // Nobody hands in a day they have not answered for (owner, 28.08.2026).
    //
    // `computed.me` is non-null only for the people who are in their own roster
    // at all — «Може відмічати себе» on, rank above a line worker, not HR — so
    // an ordinary foreman never sees this: his presence is still written for
    // him by the submit itself. For everyone else «no row» means «has not said»
    // since the auto-row was taken out of `get_or_create_shift`, and this is
    // the same question `_assert_marked_self` asks on the server.
    //
    // Checked here rather than only there because the tablet is regularly
    // offline: a refusal that only exists on the server would let the panel
    // queue the shift, tell the foreman it was saved, and drop the answer.
    const selfUnmarked = Boolean(computed.me && !state.attendance[computed.me.id] && !isExported);

    // Closed and never handed in: the self-mark from the control panel closed
    // it («ДФ-1»). Reopening it is not a recall — nothing was submitted — but
    // the door a crew takes into a day the holder has already marked; the
    // refetched shift comes back as a draft with the roster at nine hours.
    const selfMarkedOnly = state.shiftStatus === 'closed' && state.submittedAt === null;

    // «ДФ-3» C2: the two lines a supervisor's book puts in the save bar — what
    // the press will leave out, and what the last press did.
    const showUndecidedLine = state.decidedOnly && !isSubmitted && (state.undecidedCount ?? 0) > 0;
    const showHandIn = isSubmitted && Boolean(state.handInSummary);
    // «АУ-1»: what the last press or read came to. Until 24.12.2026 the hook
    // wrote it and nothing drew it, so a refused «Зберегти зміну» was silent.
    // A supervisor's two numbers are `handInSummary` already: said once.
    const said = state.statusMsg;
    const statusLine =
        said.text && !(showHandIn && said.text === state.handInSummary) ? said : null;
    // The lines take about three rows at 375 px, and the bar is fixed over the
    // column: the column's bottom room grows by what the bar grew past its
    // one-row floor (64 px), measured, so the last roster row stays reachable.
    const barRef = useRef<HTMLDivElement>(null);
    const [barExtra, setBarExtra] = useState(0);
    const barNote = showUndecidedLine || showHandIn || statusLine !== null;
    useLayoutEffect(() => {
        const el = barRef.current;
        if (!el || !barNote) {
            setBarExtra(0);
            return;
        }
        const read = () => {
            const h = el.offsetHeight - (parseFloat(getComputedStyle(el).paddingBottom) || 0);
            const extra = Math.max(0, Math.round(h - 64));
            setBarExtra((prev) => (prev === extra ? prev : extra));
        };
        read();
        const ro = new ResizeObserver(read);
        ro.observe(el);
        return () => ro.disconnect();
    }, [barNote]);

    const handleReopenShift = async () => {
        if (!state.currentShiftId) return;
        const ok = selfMarkedOnly
            ? await confirm({
                  title: 'Відкрити зміну для бригади?',
                  message:
                      'Зміна відкриється як чернетка з усіма вашими людьми за замовчуванням ' +
                      '(9 год). Здайте її наприкінці дня - інакше ваша відмітка не потрапить ' +
                      'у зведення.',
                  confirmLabel: 'Відкрити',
              })
            : await confirm({
                  title: isExported ? 'Відкликати вивантажений звіт?' : 'Відкликати здані звіти?',
                  message: isExported
                      ? 'Табель за цей день уже вивантажено на Google Drive. Зміна повернеться у ' +
                        'чернетку, керівництво отримає сповіщення, і після ваших правок знадобиться ' +
                        'нова корекція звіту.'
                      : 'Зміна повернеться у чернетку - її треба буде здати повторно.',
                  confirmLabel: 'Відкликати',
                  danger: true,
              });
        if (!ok) return;
        try {
            await reopenShiftMut.mutateAsync(state.currentShiftId);
            toast.success(
                selfMarkedOnly
                    ? 'Зміну відкрито - бригада у чернетці'
                    : 'Звіти відкликано - зміна знову у чернетці',
            );
        } catch (e) {
            toast.error(stationErrorText(e), 6000);
        }
    };

    const handleAbsenceReasonSelect = (reason: string) => {
        if (!selectedWorkerForAbsence) return;
        setAbsenceModalOpen(false);
        actions.setAbsenceReasonLocally(selectedWorkerForAbsence.id, reason);
        setSelectedWorkerForAbsence(null);
    };

    return (
        // `--dock-h` is one number in three places: the docked tab strip's own
        // height, the room the content column leaves under itself, and where
        // the save bar sits. It is declared here and not on the column because
        // the save bar is the column's sibling, and a custom property only
        // reaches what is inside the element that sets it.
        <div
            className={
                embedded
                    ? `flex w-full min-w-0 flex-col ${hasDock ? '[--dock-h:4.5rem]' : '[--dock-h:var(--panel-dock-h,0px)]'}`
                    : 'flex min-h-screen w-full justify-center overflow-x-hidden bg-canvas font-sans [--dock-h:4.5rem]'
            }
            style={dockH ? ({ '--dock-h': `${dockH}px` } as CSSProperties) : undefined}
        >
            {/* 900 was a tablet-shaped cap applied to every screen. The attendance
                tab lays out a 240px filter rail beside the roster from `lg` up, and
                the two of them were sharing a column narrower than a laptop. */}
            {/* `animate-rise` used to sit here and now sits on the panels
                below. It is a transform, and a transformed element is the
                containing block of every `fixed` descendant — the docked strip
                would have been positioned against this column and would have
                scrolled away with it. */}
            <div
                className={
                    embedded
                        ? 'box-border flex w-full min-w-0 flex-col gap-4 pb-[calc(var(--dock-h)+6rem+var(--bar-extra,0px))] md:pb-4'
                        : 'box-border flex w-full max-w-[900px] lg:max-w-[1200px] flex-col gap-4 px-3 pt-4 pb-[calc(var(--dock-h)+6rem+var(--bar-extra,0px))] sm:px-6 sm:pt-6 md:pb-[calc(6rem+var(--bar-extra,0px))]'
                }
                style={
                    barExtra > 0 ? ({ '--bar-extra': `${barExtra}px` } as CSSProperties) : undefined
                }
            >
                <ConfirmModal
                    modalConfig={modalConfig}
                    setModalConfig={setModalConfig}
                    executeCloseShift={actions.executeCloseShift}
                    goToAttendance={() =>
                        onTab ? onTab('ATTENDANCE') : setForemanStep('ATTENDANCE')
                    }
                />

                <AbsenceModal
                    isOpen={absenceModalOpen}
                    worker={selectedWorkerForAbsence}
                    onClose={() => setAbsenceModalOpen(false)}
                    onSelect={handleAbsenceReasonSelect}
                />

                {profileOpen && <MyProfileModal onClose={() => setProfileOpen(false)} />}

                {/* Over everything, with a cross that brings it back in an
                    hour («Р-17», owner 20.09.2026 — the undismissable dialog of
                    03.09.2026 is withdrawn). Only the questions still waiting:
                    those closed within the hour stay away until it passes. */}
                {trainees.waiting.length > 0 && (
                    <TraineePromotionModal
                        promotions={trainees.waiting}
                        onSnooze={trainees.snoozeAll}
                    />
                )}

                {!embedded && (
                    <PageHeader
                        title="Панель бригадира"
                        actions={
                            <>
                                {/* Non-elite foremen see no button at all — the panel
                                must not tease a 403. */}
                                {permissions.includes('access_control_panel') && (
                                    <Button
                                        variant="ghost"
                                        size="md"
                                        onClick={() => navigate('/panel')}
                                    >
                                        <SlidersHorizontal size={16} aria-hidden="true" />
                                        Панель
                                    </Button>
                                )}
                                {/* The wall tablet is the device most likely to
                                be left signed in by whoever used it last, so
                                the list of open sessions has to be reachable
                                from it and not only from a desktop panel the
                                foreman never opens. */}
                                <Button
                                    variant="ghost"
                                    size="icon"
                                    aria-label="Мій профіль"
                                    onClick={() => setProfileOpen(true)}
                                >
                                    <UserRound size={20} aria-hidden="true" />
                                </Button>
                                {onLogout && (
                                    <Button
                                        variant="ghost"
                                        size="icon"
                                        aria-label={logoutLabel}
                                        onClick={onLogout}
                                    >
                                        <LogOut size={20} aria-hidden="true" />
                                    </Button>
                                )}
                            </>
                        }
                    />
                )}

                {/* Above the shift's own strip: a report this device still
                    holds is the first thing the strip's «здана» may be wrong
                    about. Nothing is drawn while the queue is empty. */}
                <OfflineShiftNotice
                    rows={offlineReports.rows}
                    onRetry={offlineReports.retry}
                    onRemove={offlineReports.remove}
                />

                {/* Where the shift is, in words, at every width. The sticky
                    bar below carries the actions and nothing else now — its
                    status label was `hidden sm:flex`, so on a phone the only
                    clue was which of two words the save button had chosen. */}
                {canSubmit && (
                    <div className={shiftChrome}>
                        <ShiftStatusBar
                            status={state.shiftStatus}
                            submittedAt={state.submittedAt}
                            onRecall={handleReopenShift}
                            recallPending={reopenShiftMut.isPending}
                            day={computed.shiftDate}
                            people={computed.tabCounts.present + computed.tabCounts.absent}
                        />
                    </div>
                )}

                {/* «СК-30»: on every tab, since somebody is waiting at a table. */}
                {canSubmit && <ForemanNewPhones />}

                {/* Under the thumb below `md`, an ordinary row above it — and
                    ONE element either way. Two copies would be two tablists,
                    and a screen reader would read this panel as having eight
                    sections. */}
                {hasDock && (
                    <div
                        ref={dockRef}
                        className="fixed inset-x-0 bottom-0 z-30 flex min-h-[calc(4.5rem+env(safe-area-inset-bottom))] items-center border-t border-line bg-surface px-2 pt-0.5 pb-[env(safe-area-inset-bottom)] sm:px-6 md:static md:min-h-0 md:border-0 md:pt-0 md:bg-transparent md:px-0 md:pb-0"
                    >
                        <Tabs
                            tabs={visible.map((entry) => ({
                                id: entry.id,
                                label: tabLabel(entry.icon, entry.word),
                            }))}
                            active={activeTab}
                            onChange={(id) => setForemanStep(id as ForemanStep)}
                            size="lg"
                            fill
                            wrap
                            label="Розділи панелі"
                            className="mb-0.5 w-full md:mb-0"
                        />
                    </div>
                )}

                <div className="animate-rise">
                    {shows('ATTENDANCE') && (
                        <TabPanel id="ATTENDANCE" active={activeTab} nested={tab !== undefined}>
                            {/* Only for whoever «Може відмічати себе» is off for: they
                        have no «Моя явка» block, and the submit still writes
                        their nine hours for them. With the switch on, saying
                        this as well would contradict the block above the list. */}
                            {!computed.me && (
                                <p className="mb-2 text-xs text-ink-muted">
                                    Вашу явку буде зараховано автоматично після здачі звіту.
                                </p>
                            )}
                            <AttendanceTab
                                attendance={state.attendance}
                                me={computed.me}
                                filteredWorkers={computed.filteredWorkers}
                                rosterInTab={computed.rosterInTab}
                                tabCounts={computed.tabCounts}
                                justMarked={computed.justMarked}
                                availableSpecs={computed.availableSpecs}
                                managementSpecs={computed.managementSpecs}
                                tradeOfSpec={computed.tradeOfSpec}
                                othersComments={computed.othersComments}
                                othersMarks={computed.othersMarks}
                                notifyConflict={actions.notifyConflict}
                                toggleAttendance={actions.toggleAttendance}
                                clearAttendance={actions.clearAttendance}
                                markEverybodyPresent={actions.markEverybodyPresent}
                                handleHoursChange={actions.handleHoursChange}
                                handleHoursBlur={actions.handleHoursBlur}
                                handleMinutesChange={actions.handleMinutesChange}
                                archiveWorker={actions.archiveWorker}
                                onRequireAbsenceReason={(worker: WorkerInfo) => {
                                    setSelectedWorkerForAbsence(worker);
                                    setAbsenceModalOpen(true);
                                }}
                                onSaveComment={actions.saveComment}
                                dayByWorker={computed.dayByWorker}
                                applyToMany={actions.applyToMany}
                            />
                        </TabPanel>
                    )}
                    {shows('WORK_LOGS') && (
                        <TabPanel id="WORK_LOGS" active={activeTab} nested={tab !== undefined}>
                            <WorkLogsTab />
                        </TabPanel>
                    )}
                    {/* «Брак» (3d-2): behind the right that opens the shift,
                        like the two tabs beside it. */}
                    {tab === 'DEFECTS' && canSubmit && (
                        <TabPanel id="DEFECTS" active={activeTab} nested>
                            <DefectsTab
                                {...(onTab && { onOpenOutput: () => onTab('WORK_LOGS') })}
                            />
                        </TabPanel>
                    )}
                    {shows('PRINT') && (
                        <TabPanel id="PRINT" active={activeTab} nested={tab !== undefined}>
                            <PrintPanel
                                foremanCode={foremanCode}
                                permissions={permissions}
                                printFor={printFor}
                                selfName={selfName}
                                selfPrintRole={selfPrintRole}
                            />
                        </TabPanel>
                    )}
                    {shows('TABLES') && (
                        <TabPanel id="TABLES" active={activeTab} nested={tab !== undefined}>
                            <TablesTab />
                        </TabPanel>
                    )}
                    {shows('WAREHOUSE') && (
                        <TabPanel id="WAREHOUSE" active={activeTab} nested={tab !== undefined}>
                            <ForemanWarehouseTab />
                        </TabPanel>
                    )}
                    {shows('STAFF') && (
                        <TabPanel id="STAFF" active={activeTab} nested={tab !== undefined}>
                            {/* False for a foreman, and true when the owner happens to
                        be standing at the tablet — the right decides, not the
                        screen. */}
                            <RegisterWorkerPanel
                                canSetEmployment={permissions.includes('export_salary')}
                                earliestKindSince={earliestKindSince}
                                canRestore={permissions.includes('archive_workers')}
                            />
                        </TabPanel>
                    )}
                </div>
            </div>

            {/* Sticky action bar — state + action as one unit, in thumb reach.
                It now stands one dock above the floor below `md`, and back on
                the floor from `md` up where the strip is an ordinary row. */}
            {canSubmit && (
                <div
                    ref={barRef}
                    className={`fixed inset-x-0 bottom-[calc(var(--dock-h)+env(safe-area-inset-bottom))] z-20 border-t border-line bg-surface md:bottom-0 md:pb-[env(safe-area-inset-bottom)] ${embedded ? 'md:sticky md:rounded-md md:border' : ''} ${shiftChrome}`}
                >
                    {/* h-auto with a floor, not a fixed h-16: a closed shift puts three
                    items in this bar, and on a 360px phone they used to overflow it
                    sideways with no way to reach the last one. */}
                    <div className="mx-auto flex min-h-16 w-full max-w-[900px] lg:max-w-[1200px] flex-wrap items-center justify-between gap-2 px-3 py-2 sm:gap-3 sm:px-6">
                        {/* The state used to be repeated here as a coloured dot and
                        eleven grey characters, and only from `sm` up. It is now
                        said properly at the top of the panel, so this bar is
                        the actions and nothing else. */}
                        {/* One action only. «Відкликати» used to stand here, to the
                        left of this button and rendered only once the shift was
                        submitted — so it appeared under the thumb the moment the
                        submit landed, in the band the confirmation modal had just
                        been tapped in. It now lives in the status strip at the
                        top; see ShiftStatusBar. */}
                        {/* «ДФ-3» C2: a supervisor's press hands in only the people
                        he marked. Said before the press, not after it, and only
                        while there is somebody it would leave out. */}
                        {showUndecidedLine && (
                            <p className="w-full text-right text-sm text-ink-muted">
                                У звіт підуть лише люди, яких ви відмітили. Ще{' '}
                                {state.undecidedCount} ви не чіпали - їх здають їхні бригадири; щоб
                                здати людину самому, відмітьте її.
                            </p>
                        )}
                        {/* The press's answer, kept while the shift stays handed in:
                        the strip at the top says «здана», this says what went. */}
                        {showHandIn && (
                            <p role="status" className="w-full text-right text-sm text-ink">
                                {state.handInSummary}
                            </p>
                        )}
                        {/* «АУ-1»: its own row above the button on a phone, beside
                        it from `md` up. It wraps, so a long sentence of the
                        server makes the bar taller and never moves the button. */}
                        {statusLine && (
                            <p
                                role={statusLine.type === 'error' ? 'alert' : 'status'}
                                className={`w-full min-w-0 text-right text-sm break-words md:flex-1 ${STATUS_TONE[statusLine.type]}`}
                            >
                                {statusLine.type === 'warning' && (
                                    <AlertTriangle
                                        size={16}
                                        aria-hidden="true"
                                        className="mr-1.5 inline-block align-text-bottom"
                                    />
                                )}
                                {statusLine.text}
                            </p>
                        )}
                        <span className="ml-auto flex flex-wrap items-center justify-end gap-2">
                            <Button
                                variant={isSubmitted ? 'danger' : 'primary'}
                                size="md"
                                className="px-6"
                                // An exported shift refuses a re-close on the server
                                // («повторне закриття неможливе»), so offering the
                                // button here would only produce an error toast.
                                // «Відкликати звіт» is the way out, and it is right
                                // next to this one.
                                disabled={isExported}
                                onClick={() =>
                                    setModalConfig({
                                        show: true,
                                        type: selfUnmarked
                                            ? 'self-unmarked'
                                            : isSubmitted
                                              ? 'overwrite'
                                              : 'initial',
                                    })
                                }
                            >
                                <Save size={16} aria-hidden="true" />
                                {isSubmitted ? 'Перезаписати зміну' : 'Зберегти зміну'}
                            </Button>
                        </span>
                    </div>
                </div>
            )}
        </div>
    );
}
