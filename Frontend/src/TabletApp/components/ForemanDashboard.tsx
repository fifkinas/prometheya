import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import type { WorkerInfo } from '@/types';
import { useForemanDashboard } from '@/TabletApp/components/useForemanDashboard';
import { useForemanStore } from '@/store/useForemanStore';
import { Button } from '@/components/ui/Button';

// Импорты вкладок и модалок
import AttendanceTab from '@/TabletApp/components/tabs/AttendanceTab';
import WorkLogsTab from '@/TabletApp/components/tabs/WorkLogsTab';
import ConfirmModal from '@/TabletApp/components/modals/ConfirmModal';
import AbsenceModal from '@/TabletApp/components/modals/AbsenceModal';

export default function ForemanDashboard({ foremanCode, onLogout }: { foremanCode: string, onLogout: () => void }) {
    const navigate = useNavigate();
    const { state, actions, computed } = useForemanDashboard({ foremanCode });
    const { foremanStep, setForemanStep, modalConfig, setModalConfig } = useForemanStore();

    const [absenceModalOpen, setAbsenceModalOpen] = useState(false);
    const [selectedWorkerForAbsence, setSelectedWorkerForAbsence] = useState<WorkerInfo | null>(null);

    const handleAbsenceReasonSelect = (reason: string) => {
        if (!selectedWorkerForAbsence) return;
        setAbsenceModalOpen(false);
        actions.setAbsenceReasonLocally(selectedWorkerForAbsence.id, reason);
        setSelectedWorkerForAbsence(null);
    };

    return (
        <div className="flex justify-center w-full min-h-screen bg-black font-sans overflow-x-hidden pb-12 sm:pb-24">
            <div className="w-full max-w-[1024px] p-4 sm:p-6 flex flex-col gap-6 animate-fade-in box-border">

                {/* 🧩 Чистые компоненты модалок вместо лапши кода */}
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

                {/* Шапка дашборда */}
                <div className="flex flex-col sm:flex-row justify-between items-start sm:items-center gap-4 mb-2 pl-2">
                    <h1 className="text-3xl sm:text-4xl m-0 text-white font-black tracking-tight">Панель бригадира</h1>
                    <div className="flex w-full sm:w-auto gap-3">
                        <Button variant="outline" size="md" className="flex-1 sm:flex-none text-[#eab308] border-[#eab308]/30 hover:border-[#eab308] bg-[#1c1c1e]" onClick={() => navigate('/director')}>
                            АДМІН
                        </Button>
                        <Button variant="danger" size="md" className="flex-1 sm:flex-none !bg-red-500/10 !text-red-500 border border-red-500/20 hover:!bg-red-500/20" onClick={onLogout}>
                            ВИЙТИ
                        </Button>
                    </div>
                </div>

                <Button
                    variant={state.shiftStatus === 'closed' ? 'danger' : 'success'}
                    size="xl"
                    className="w-full tracking-widest font-black !h-[64px]"
                    onClick={() => setModalConfig({ show: true, type: state.shiftStatus === 'closed' ? 'overwrite' : 'initial' })}
                >
                    {state.shiftStatus === 'closed' ? 'ПЕРЕЗАПИСАТИ ЗМІНУ' : '💾 ЗБЕРЕГТИ ЗМІНУ'}
                </Button>

                {/* Переключатель вкладок */}
                <div className="flex bg-[#1c1c1e] rounded-2xl p-1.5 border border-[#2c2c2e] shadow-inner mt-2">
                    <Button variant={foremanStep === 'ATTENDANCE' ? 'secondary' : 'ghost'} onClick={() => setForemanStep('ATTENDANCE')} className={`flex-1 !h-12 text-[16px] font-black tracking-widest transition-all duration-200 ${foremanStep === 'ATTENDANCE' ? 'shadow-md border border-[#3a3a3c]' : 'text-[#8e8e93]'}`}>
                        📋 ЯВКА
                    </Button>
                    <Button variant={foremanStep === 'WORK_LOGS' ? 'secondary' : 'ghost'} onClick={() => setForemanStep('WORK_LOGS')} className={`flex-1 !h-12 text-[16px] font-black tracking-widest transition-all duration-200 ${foremanStep === 'WORK_LOGS' ? 'shadow-md border border-[#3a3a3c]' : 'text-[#8e8e93]'}`}>
                        ⚙️ ВИРОБІТОК
                    </Button>
                </div>

                <div className="flex-grow flex flex-col w-full mt-2">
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
                            onRequireAbsenceReason={(worker: any) => {
                                setSelectedWorkerForAbsence(worker);
                                setAbsenceModalOpen(true);
                            }}
                        />
                    )}
                    {foremanStep === 'WORK_LOGS' && <WorkLogsTab />}
                </div>
            </div>
        </div>
    );
}