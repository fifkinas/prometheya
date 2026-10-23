import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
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
import { useReopenShiftMutation } from '@/features/foreman/api/foremanMutations';
import { useTraineePromotionsQuery } from '@/features/foreman/api/foremanQueries';
import { useForemanStore, type ForemanStep } from '@/store/useForemanStore';

// Tab and modal imports
import AttendanceTab from '@/TabletApp/components/tabs/AttendanceTab';
import WorkLogsTab from '@/TabletApp/components/tabs/WorkLogsTab';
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
 * thumb that knows where it is. Its cost, stated like the one above: six
 * tabs share a 360px strip at about 56px each, and «Виробіток» no longer
 * fits its tab and ends in an ellipsis — for every foreman, since the
 * «Бригадир» bundle holds all six rights; its hammer still says what it
 * is. It is a tab rather than a block inside «Виробіток» because a take is
 * not output: the foreman on his way to the warehouse looks for «Склад».
 */
const TABS: { id: ForemanStep; need: string; icon: LucideIcon; word: string }[] = [
    { id: 'ATTENDANCE', need: 'submit_reports', icon: ClipboardCheck, word: 'Явка' },
    { id: 'WORK_LOGS', need: 'submit_reports', icon: Hammer, word: 'Виробіток' },
    { id: 'PRINT', need: 'print_labels', icon: Printer, word: 'Друк' },
    { id: 'STAFF', need: 'register_workers', icon: Users, word: 'Штат' },
    { id: 'TABLES', need: 'manage_production', icon: Table2, word: 'Столи' },
    { id: 'WAREHOUSE', need: 'submit_reports', icon: Package, word: 'Склад' },
];

/**
 * Icon over word on a phone, icon beside word on the tablet.
 *
 * `w-full` on the word is what makes `truncate` bite: in a column flex box a
 * child is sized by its content first, so «Виробіток» would widen its tab
 * instead of being cut — and four tabs cannot share 360px if one of them
 * decides how wide it is.
 */
function tabLabel(Icon: LucideIcon, word: string) {
    return (
        <span className="flex w-full min-w-0 flex-col items-center gap-0.5 md:flex-row md:justify-center md:gap-2">
            <Icon size={18} aria-hidden="true" className="shrink-0" />
            <span className="w-full min-w-0 truncate text-center text-xs md:w-auto md:text-sm">
                {word}
            </span>
        </span>
    );
}

export default function ForemanDashboard({
    foremanCode,
    permissions,
    printFor = 'nobody',
    selfName = '',
    selfPrintRole = null,
    askedAboutTrials = false,
    onLogout,
    logoutLabel = 'Вийти',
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
    onLogout: () => void;
    /**
     * What that button actually does on this screen. A director who opened the
     * foreman panel from the control panel is only stepping back into it — the
     * button said «Вийти» and signed nobody out of anything.
     */
    logoutLabel?: string;
}) {
    const navigate = useNavigate();
    const { foremanStep, setForemanStep, modalConfig, setModalConfig } = useForemanStore();

    const visible = TABS.filter((tab) => permissions.includes(tab.need));
    const shows = (id: ForemanStep) => visible.some((tab) => tab.id === id);
    // The remembered tab belongs to the device, not to the person: a tablet
    // keeps whatever the last foreman was reading. This one's rights may be
    // narrower, so the render falls back — and the store is left alone, or a
    // senior walking past would erase the foreman's place on his own panel.
    const activeTab: ForemanStep = shows(foremanStep)
        ? foremanStep
        : (visible[0]?.id ?? 'ATTENDANCE');
    const canSubmit = permissions.includes('submit_reports');
    // The shift's two bars cost 128px of a 640px screen. Below `md` they
    // belong to the two tabs that are about the shift; from `md` up there is
    // room and they stay on all four.
    const shiftChrome =
        activeTab === 'ATTENDANCE' || activeTab === 'WORK_LOGS' ? '' : 'hidden md:block';

    const { state, actions, computed } = useForemanDashboard({ foremanCode, enabled: canSubmit });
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

    const handleReopenShift = async () => {
        if (!state.currentShiftId) return;
        const ok = selfMarkedOnly
            ? await confirm({
                  title: 'Відкрити зміну для бригади?',
                  message:
                      'Зміна відкриється як чернетка з усіма вашими людьми за замовчуванням ' +
                      '(9 год). Здайте її наприкінці дня — інакше ваша відмітка не потрапить ' +
                      'у зведення.',
                  confirmLabel: 'Відкрити',
              })
            : await confirm({
                  title: isExported ? 'Відкликати вивантажений звіт?' : 'Відкликати здані звіти?',
                  message: isExported
                      ? 'Табель за цей день уже вивантажено на Google Drive. Зміна повернеться у ' +
                        'чернетку, керівництво отримає сповіщення, і після ваших правок знадобиться ' +
                        'нова корекція звіту.'
                      : 'Зміна повернеться у чернетку — її треба буде здати повторно.',
                  confirmLabel: 'Відкликати',
                  danger: true,
              });
        if (!ok) return;
        try {
            await reopenShiftMut.mutateAsync(state.currentShiftId);
            toast.success(
                selfMarkedOnly
                    ? 'Зміну відкрито — бригада у чернетці'
                    : 'Звіти відкликано — зміна знову у чернетці',
            );
        } catch (e) {
            toast.error(e instanceof Error ? e.message : 'Не вдалося відкликати звіти', 6000);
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
        <div className="flex min-h-screen w-full justify-center overflow-x-hidden bg-canvas font-sans [--dock-h:4.5rem]">
            {/* 900 was a tablet-shaped cap applied to every screen. The attendance
                tab lays out a 240px filter rail beside the roster from `lg` up, and
                the two of them were sharing a column narrower than a laptop. */}
            {/* `animate-rise` used to sit here and now sits on the panels
                below. It is a transform, and a transformed element is the
                containing block of every `fixed` descendant — the docked strip
                would have been positioned against this column and would have
                scrolled away with it. */}
            <div className="box-border flex w-full max-w-[900px] lg:max-w-[1200px] flex-col gap-4 px-3 pt-4 pb-[calc(var(--dock-h)+6rem)] sm:px-6 sm:pt-6 md:pb-24">
                <ConfirmModal
                    modalConfig={modalConfig}
                    setModalConfig={setModalConfig}
                    executeCloseShift={actions.executeCloseShift}
                    goToAttendance={() => setForemanStep('ATTENDANCE')}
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
                                    onClick={() => navigate('/control-panel')}
                                >
                                    <SlidersHorizontal size={16} aria-hidden="true" />
                                    Панель керування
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
                            <Button
                                variant="ghost"
                                size="icon"
                                aria-label={logoutLabel}
                                onClick={onLogout}
                            >
                                <LogOut size={20} aria-hidden="true" />
                            </Button>
                        </>
                    }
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
                        />
                    </div>
                )}

                {/* Under the thumb below `md`, an ordinary row above it — and
                    ONE element either way. Two copies would be two tablists,
                    and a screen reader would read this panel as having eight
                    sections. */}
                {visible.length > 0 && (
                    <div className="fixed inset-x-0 bottom-0 z-30 flex h-[calc(var(--dock-h)+env(safe-area-inset-bottom))] items-center border-t border-line bg-surface px-3 pb-[env(safe-area-inset-bottom)] sm:px-6 md:static md:h-auto md:border-0 md:bg-transparent md:px-0 md:pb-0">
                        <Tabs
                            tabs={visible.map((tab) => ({
                                id: tab.id,
                                label: tabLabel(tab.icon, tab.word),
                            }))}
                            active={activeTab}
                            onChange={(id) => setForemanStep(id as ForemanStep)}
                            size="lg"
                            fill
                            label="Розділи панелі"
                            className="w-full"
                        />
                    </div>
                )}

                <div className="animate-rise">
                    {shows('ATTENDANCE') && (
                        <TabPanel id="ATTENDANCE" active={activeTab}>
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
                            />
                        </TabPanel>
                    )}
                    {shows('WORK_LOGS') && (
                        <TabPanel id="WORK_LOGS" active={activeTab}>
                            <WorkLogsTab />
                        </TabPanel>
                    )}
                    {shows('PRINT') && (
                        <TabPanel id="PRINT" active={activeTab}>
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
                        <TabPanel id="TABLES" active={activeTab}>
                            <TablesTab />
                        </TabPanel>
                    )}
                    {shows('WAREHOUSE') && (
                        <TabPanel id="WAREHOUSE" active={activeTab}>
                            <ForemanWarehouseTab />
                        </TabPanel>
                    )}
                    {shows('STAFF') && (
                        <TabPanel id="STAFF" active={activeTab}>
                            {/* False for a foreman, and true when the owner happens to
                        be standing at the tablet — the right decides, not the
                        screen. */}
                            <RegisterWorkerPanel
                                canSetEmployment={permissions.includes('export_salary')}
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
                    className={`fixed inset-x-0 bottom-[calc(var(--dock-h)+env(safe-area-inset-bottom))] z-20 border-t border-line bg-surface md:bottom-0 md:pb-[env(safe-area-inset-bottom)] ${shiftChrome}`}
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
