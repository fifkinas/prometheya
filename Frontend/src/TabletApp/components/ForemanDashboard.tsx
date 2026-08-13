import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Save, SlidersHorizontal } from 'lucide-react';
import type { WorkerInfo } from '@/types';
import { Button } from '@/components/ui';
import { useForemanDashboard } from '@/TabletApp/components/useForemanDashboard';
import { useForemanStore, type ForemanStep } from '@/store/useForemanStore';

// Tab and modal imports
import AttendanceTab from '@/TabletApp/components/tabs/AttendanceTab';
import WorkLogsTab from '@/TabletApp/components/tabs/WorkLogsTab';
import ConfirmModal from '@/TabletApp/components/modals/ConfirmModal';
import AbsenceModal from '@/TabletApp/components/modals/AbsenceModal';
import PrintPanel from '@/features/staff/PrintPanel';
import RegisterWorkerPanel from '@/features/staff/RegisterWorkerPanel';

const TABS: { id: ForemanStep; label: string }[] = [
    { id: 'ATTENDANCE', label: 'Явка' },
    { id: 'WORK_LOGS', label: 'Виробіток' },
    { id: 'PRINT', label: 'Друк' },
    { id: 'STAFF', label: 'Штат' },
];

export default function ForemanDashboard({
    foremanCode,
    permissions,
    onLogout,
}: {
    foremanCode: string;
    permissions: string[];
    onLogout: () => void;
}) {
    const navigate = useNavigate();
    const { state, actions, computed } = useForemanDashboard({ foremanCode });
    const { foremanStep, setForemanStep, modalConfig, setModalConfig } = useForemanStore();

    const [absenceModalOpen, setAbsenceModalOpen] = useState(false);
    const [selectedWorkerForAbsence, setSelectedWorkerForAbsence] = useState<WorkerInfo | null>(
        null,
    );

    const handleAbsenceReasonSelect = (reason: string) => {
        if (!selectedWorkerForAbsence) return;
        setAbsenceModalOpen(false);
        actions.setAbsenceReasonLocally(selectedWorkerForAbsence.id, reason);
        setSelectedWorkerForAbsence(null);
    };

    return (
        <div className="flex justify-center w-full min-h-screen bg-canvas font-sans overflow-x-hidden pb-12 sm:pb-24">
            {/* Container width and inner padding reduced for compactness */}
            <div className="w-full max-w-[900px] px-3 sm:px-6 pt-4 sm:pt-6 flex flex-col gap-4 animate-fade-in box-border">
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

                {/* Dashboard header (Apple-style minimalism) */}
                <div className="flex justify-between items-center mb-1">
                    <h1 className="text-xl sm:text-2xl m-0 text-ink font-semibold tracking-tight">
                        Панель бригадира
                    </h1>
                    <div className="flex gap-2">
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
                        <button
                            onClick={onLogout}
                            className="px-3.5 py-1.5 bg-danger/15 text-danger border border-danger/30 rounded-full text-xs font-semibold transition-colors hover:bg-danger/25 cursor-pointer"
                        >
                            Вийти
                        </button>
                    </div>
                </div>

                {/* Accent save button */}
                <button
                    className={`inline-flex w-full items-center justify-center gap-2 h-[52px] rounded-md text-base font-semibold transition-transform active:scale-95 border-none cursor-pointer shadow-sm ${state.shiftStatus === 'closed' ? 'bg-danger-solid text-white hover:opacity-90' : 'bg-success text-on-accent hover:opacity-90'}`}
                    onClick={() =>
                        setModalConfig({
                            show: true,
                            type: state.shiftStatus === 'closed' ? 'overwrite' : 'initial',
                        })
                    }
                >
                    {state.shiftStatus === 'closed' ? (
                        'Перезаписати зміну'
                    ) : (
                        <>
                            <Save size={16} aria-hidden="true" />
                            Зберегти зміну
                        </>
                    )}
                </button>

                {/* Tab switcher (iOS segmented control) */}
                <div
                    role="tablist"
                    aria-label="Розділи панелі"
                    className="flex bg-surface rounded-md p-1 border border-line shadow-inner mt-1"
                >
                    {TABS.map((tab) => (
                        <button
                            key={tab.id}
                            role="tab"
                            id={`foreman-tab-${tab.id}`}
                            aria-selected={foremanStep === tab.id}
                            aria-controls={`foreman-panel-${tab.id}`}
                            onClick={() => setForemanStep(tab.id)}
                            className={`flex-1 h-[40px] text-sm font-semibold rounded-md transition-colors duration-100 border-none cursor-pointer ${foremanStep === tab.id ? 'bg-surface-raised text-ink shadow-sm' : 'bg-transparent text-ink-muted hover:text-ink'}`}
                        >
                            {tab.label}
                        </button>
                    ))}
                </div>

                <div
                    id={`foreman-panel-${foremanStep}`}
                    role="tabpanel"
                    aria-labelledby={`foreman-tab-${foremanStep}`}
                    className="flex-grow flex flex-col w-full mt-2"
                >
                    {foremanStep === 'ATTENDANCE' && (
                        <AttendanceTab
                            attendance={state.attendance}
                            filteredWorkers={computed.filteredWorkers}
                            availableSpecs={computed.availableSpecs}
                            toggleAttendance={actions.toggleAttendance}
                            handleHoursChange={actions.handleHoursChange}
                            handleHoursBlur={actions.handleHoursBlur}
                            handleMinutesChange={actions.handleMinutesChange}
                            deleteWorker={actions.deleteWorker}
                            onRequireAbsenceReason={(worker: WorkerInfo) => {
                                setSelectedWorkerForAbsence(worker);
                                setAbsenceModalOpen(true);
                            }}
                        />
                    )}
                    {foremanStep === 'WORK_LOGS' && <WorkLogsTab />}
                    {foremanStep === 'PRINT' && <PrintPanel foremanCode={foremanCode} />}
                    {foremanStep === 'STAFF' && <RegisterWorkerPanel />}
                </div>
            </div>
        </div>
    );
}
