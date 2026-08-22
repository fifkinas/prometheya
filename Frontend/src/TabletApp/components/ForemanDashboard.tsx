import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
    ClipboardCheck,
    Hammer,
    LogOut,
    Printer,
    RotateCcw,
    Save,
    SlidersHorizontal,
    Users,
} from 'lucide-react';
import type { WorkerInfo } from '@/types';
import { Button, TabPanel, Tabs, useConfirm, useToast } from '@/components/ui';
import PageHeader from '@/components/layout/PageHeader';
import { useForemanDashboard } from '@/TabletApp/components/useForemanDashboard';
import { useReopenShiftMutation } from '@/features/foreman/api/foremanMutations';
import { useForemanStore, type ForemanStep } from '@/store/useForemanStore';

// Tab and modal imports
import AttendanceTab from '@/TabletApp/components/tabs/AttendanceTab';
import WorkLogsTab from '@/TabletApp/components/tabs/WorkLogsTab';
import ConfirmModal from '@/TabletApp/components/modals/ConfirmModal';
import AbsenceModal from '@/TabletApp/components/modals/AbsenceModal';
import PrintPanel from '@/features/staff/PrintPanel';
import RegisterWorkerPanel from '@/features/staff/RegisterWorkerPanel';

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
    onLogout,
    logoutLabel = 'Вийти',
}: {
    foremanCode: string;
    permissions: string[];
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

    const [absenceModalOpen, setAbsenceModalOpen] = useState(false);
    const [selectedWorkerForAbsence, setSelectedWorkerForAbsence] = useState<WorkerInfo | null>(
        null,
    );

    // An exported shift is already inside a report on Google Drive. Its own
    // foreman may still pull it back (owner decision) — that is the only way to
    // fix a mistake noticed after the evening export — but he has to be told
    // plainly what it costs, because the day then needs a fresh file.
    const isExported = state.shiftStatus === 'exported';
    const isSubmitted = state.shiftStatus === 'closed' || isExported;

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
                />

                <AbsenceModal
                    isOpen={absenceModalOpen}
                    worker={selectedWorkerForAbsence}
                    onClose={() => setAbsenceModalOpen(false)}
                    onSelect={handleAbsenceReasonSelect}
                />

                <PageHeader
                    title="Панель бригадира"
                    actions={
                        <>
                            {/* Non-elite foremen see no button at all — the panel
                                must not tease a 403. */}
                            {permissions.includes('access_control_panel') && (
                                <Button
                                    variant="ghost"
                                    size="sm"
                                    onClick={() => navigate('/control-panel')}
                                >
                                    <SlidersHorizontal size={16} aria-hidden="true" />
                                    Панель керування
                                </Button>
                            )}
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

                <Tabs
                    tabs={TABS}
                    active={foremanStep}
                    onChange={(id) => setForemanStep(id as ForemanStep)}
                />

                <TabPanel id="ATTENDANCE" active={foremanStep}>
                    {/* The foreman is excluded from his own roster on purpose:
                        presence is written by the act of submitting the shift. */}
                    <p className="mb-2 text-xs text-ink-muted">
                        Вашу явку буде зараховано автоматично після здачі звіту.
                    </p>
                    <AttendanceTab
                        attendance={state.attendance}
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
                    <PrintPanel foremanCode={foremanCode} permissions={permissions} />
                </TabPanel>
                <TabPanel id="STAFF" active={foremanStep}>
                    <RegisterWorkerPanel />
                </TabPanel>
            </div>

            {/* Sticky action bar — state + action as one unit, in thumb reach. */}
            <div className="fixed inset-x-0 bottom-0 z-20 border-t border-line bg-surface pb-[env(safe-area-inset-bottom)]">
                {/* h-auto with a floor, not a fixed h-16: a closed shift puts three
                    items in this bar, and on a 360px phone they used to overflow it
                    sideways with no way to reach the last one. */}
                <div className="mx-auto flex min-h-16 w-full max-w-[900px] lg:max-w-[1200px] flex-wrap items-center justify-between gap-2 px-3 py-2 sm:gap-3 sm:px-6">
                    {/* The label only restates what the button already says, so on a
                        phone the button wins the room. */}
                    <span className="hidden items-center gap-1.5 text-sm font-semibold text-ink-muted sm:flex">
                        <span
                            aria-hidden="true"
                            className={`h-1.5 w-1.5 rounded-full ${isSubmitted ? 'bg-success' : 'bg-accent'}`}
                        />
                        {isExported
                            ? 'Зміна: вивантажена'
                            : state.shiftStatus === 'closed'
                              ? 'Зміна: закрита'
                              : 'Зміна: чернетка'}
                    </span>
                    {/* ml-auto keeps the actions on the right once the label above
                        is gone — justify-between alone would slide them left. */}
                    <span className="ml-auto flex flex-wrap items-center justify-end gap-2">
                        {isSubmitted && (
                            <Button
                                variant="ghost"
                                size="sm"
                                onClick={handleReopenShift}
                                isLoading={reopenShiftMut.isPending}
                            >
                                <RotateCcw size={16} aria-hidden="true" />
                                {isExported ? 'Відкликати звіт' : 'Відкликати звіти'}
                            </Button>
                        )}
                        <Button
                            variant={isSubmitted ? 'danger' : 'primary'}
                            size="sm"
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
                                    type: isSubmitted ? 'overwrite' : 'initial',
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
