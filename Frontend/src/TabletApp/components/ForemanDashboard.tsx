import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import type { WorkerInfo } from '@/types';
import { useForemanDashboard } from '@/TabletApp/components/useForemanDashboard';
import { useForemanStore } from '@/store/useForemanStore';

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
            {/* Уменьшили ширину контейнера и внутренние отступы для компактности */}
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

                {/* Шапка дашборда (Минимализм Apple) */}
                <div className="flex justify-between items-center mb-1">
                    <h1 className="text-[22px] sm:text-2xl m-0 text-white/90 font-semibold tracking-tight">
                        Панель бригадира
                    </h1>
                    <div className="flex gap-2">
                        <button
                            onClick={() => navigate('/director')}
                            className="px-3.5 py-1.5 bg-[#eab308]/15 text-[#eab308] border border-[#eab308]/30 rounded-full text-[11px] font-bold uppercase tracking-wider transition-colors hover:bg-[#eab308]/25 cursor-pointer"
                        >
                            Адмін
                        </button>
                        <button
                            onClick={onLogout}
                            className="px-3.5 py-1.5 bg-[#ff3b30]/15 text-[#ff3b30] border border-[#ff3b30]/30 rounded-full text-[11px] font-bold uppercase tracking-wider transition-colors hover:bg-[#ff3b30]/25 cursor-pointer"
                        >
                            Вийти
                        </button>
                    </div>
                </div>

                {/* Акцентная кнопка сохранения */}
                <button
                    className={`w-full h-[52px] rounded-[16px] text-[14px] font-bold uppercase tracking-wider transition-transform active:scale-95 border-none cursor-pointer shadow-sm ${state.shiftStatus === 'closed' ? 'bg-[#ff3b30] text-white' : 'bg-[#34c759] text-black hover:bg-[#28a745]'}`}
                    onClick={() => setModalConfig({ show: true, type: state.shiftStatus === 'closed' ? 'overwrite' : 'initial' })}
                >
                    {state.shiftStatus === 'closed' ? 'Перезаписати зміну' : '💾 Зберегти зміну'}
                </button>

                {/* Переключатель вкладок (iOS Segmented Control) */}
                <div className="flex bg-[#1c1c1e] rounded-[16px] p-1 border border-white/5 shadow-inner mt-1">
                    <button
                        onClick={() => setForemanStep('ATTENDANCE')}
                        className={`flex-1 h-[40px] text-[13px] font-semibold rounded-[12px] transition-all border-none cursor-pointer ${foremanStep === 'ATTENDANCE' ? 'bg-[#2c2c2e] text-white shadow-sm' : 'bg-transparent text-[#8e8e93] hover:text-[#a1a1aa]'}`}
                    >
                        📋 Явка
                    </button>
                    <button
                        onClick={() => setForemanStep('WORK_LOGS')}
                        className={`flex-1 h-[40px] text-[13px] font-semibold rounded-[12px] transition-all border-none cursor-pointer ${foremanStep === 'WORK_LOGS' ? 'bg-[#2c2c2e] text-white shadow-sm' : 'bg-transparent text-[#8e8e93] hover:text-[#a1a1aa]'}`}
                    >
                        ⚙️ Виробіток
                    </button>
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