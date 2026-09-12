import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
    ClipboardCheck,
    Hammer,
    LogOut,
    Printer,
    Save,
    SlidersHorizontal,
    UserRound,
    Users,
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
import ConfirmModal from '@/TabletApp/components/modals/ConfirmModal';
import AbsenceModal from '@/TabletApp/components/modals/AbsenceModal';
import TraineePromotionModal from '@/TabletApp/components/modals/TraineePromotionModal';
import PrintPanel from '@/features/staff/PrintPanel';
import type { PrintFor } from '@/features/staff/printTargets';
import RegisterWorkerPanel from '@/features/staff/RegisterWorkerPanel';
import { ShiftStatusBar } from '@/TabletApp/components/ShiftStatusBar';

const TABS = [
    {
        id: 'ATTENDANCE',
        label: (
            <>
                <ClipboardCheck size={16} aria-hidden="true" />
                Явка
            </>
        ),
    },
    {
        id: 'WORK_LOGS',
        label: (
            <>
                <Hammer size={16} aria-hidden="true" />
                Виробіток
            </>
        ),
    },
    {
        id: 'PRINT',
        label: (
            <>
                <Printer size={16} aria-hidden="true" />
                Друк
            </>
        ),
    },
    {
        id: 'STAFF',
        label: (
            <>
                <Users size={16} aria-hidden="true" />
                Штат
            </>
        ),
    },
];

export default function ForemanDashboard({
    foremanCode,
    permissions,
    printFor = 'nobody',
    mayEndTrial = false,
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
     * Whether this session may answer «Не пройшов стажування» («К-N16b»).
     * Straight from check-session for the same reason as `printFor`: the rule
     * is a rank, the client knows only a permission list.
     */
    mayEndTrial?: boolean;
    onLogout: () => void;
    /**
     * What that button actually does on this screen. A director who opened the
     * foreman panel from the control panel is only stepping back into it — the
     * button said «Вийти» and signed nobody out of anything.
     */
    logoutLabel?: string;
}) {
    const navigate = useNavigate();
    const { state, actions, computed } = useForemanDashboard({ foremanCode });
    const { foremanStep, setForemanStep, modalConfig, setModalConfig } = useForemanStore();
    const confirm = useConfirm();
    const toast = useToast();
    const reopenShiftMut = useReopenShiftMutation();
    // Trial periods that ended overnight. Gated on the right rather than on
    // the screen: a director who opened this panel from the control panel is
    // standing at the same tablet and may answer the same question.
    const traineePromotions = useTraineePromotionsQuery(permissions.includes('submit_reports'));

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

    const handleReopenShift = async () => {
        if (!state.currentShiftId) return;
        const ok = await confirm({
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
            toast.success('Звіти відкликано — зміна знову у чернетці');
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
        <div className="flex min-h-screen w-full justify-center overflow-x-hidden bg-canvas font-sans">
            {/* 900 was a tablet-shaped cap applied to every screen. The attendance
                tab lays out a 240px filter rail beside the roster from `lg` up, and
                the two of them were sharing a column narrower than a laptop. */}
            <div className="box-border flex w-full max-w-[900px] lg:max-w-[1200px] flex-col gap-4 px-3 pt-4 sm:px-6 sm:pt-6 animate-rise pb-24">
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

                {/* Over everything, and closed only by an answer. The plant has
                    been paying a trainee rate to somebody who stopped being a
                    trainee since the sixth day, and a dialog this one can wave
                    away is a dialog that is waved away every morning. */}
                {(traineePromotions.data?.length ?? 0) > 0 && (
                    <TraineePromotionModal
                        promotions={traineePromotions.data ?? []}
                        mayEndTrial={mayEndTrial}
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
                <ShiftStatusBar
                    status={state.shiftStatus}
                    submittedAt={state.submittedAt}
                    onRecall={handleReopenShift}
                    recallPending={reopenShiftMut.isPending}
                />

                <Tabs
                    tabs={TABS}
                    active={foremanStep}
                    onChange={(id) => setForemanStep(id as ForemanStep)}
                    size="lg"
                />

                <TabPanel id="ATTENDANCE" active={foremanStep}>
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
                        othersComments={computed.othersComments}
                        toggleAttendance={actions.toggleAttendance}
                        handleHoursChange={actions.handleHoursChange}
                        handleHoursBlur={actions.handleHoursBlur}
                        handleMinutesChange={actions.handleMinutesChange}
                        deleteWorker={actions.deleteWorker}
                        onRequireAbsenceReason={(worker: WorkerInfo) => {
                            setSelectedWorkerForAbsence(worker);
                            setAbsenceModalOpen(true);
                        }}
                        onSaveComment={actions.saveComment}
                    />
                </TabPanel>
                <TabPanel id="WORK_LOGS" active={foremanStep}>
                    <WorkLogsTab />
                </TabPanel>
                <TabPanel id="PRINT" active={foremanStep}>
                    <PrintPanel
                        foremanCode={foremanCode}
                        permissions={permissions}
                        printFor={printFor}
                    />
                </TabPanel>
                <TabPanel id="STAFF" active={foremanStep}>
                    {/* False for a foreman, and true when the owner happens to
                        be standing at the tablet — the right decides, not the
                        screen. */}
                    <RegisterWorkerPanel canSetEmployment={permissions.includes('export_salary')} />
                </TabPanel>
            </div>

            {/* Sticky action bar — state + action as one unit, in thumb reach. */}
            <div className="fixed inset-x-0 bottom-0 z-20 border-t border-line bg-surface pb-[env(safe-area-inset-bottom)]">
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
        </div>
    );
}
