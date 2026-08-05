import { useState } from 'react';
import { createPortal } from 'react-dom';
import { useNavigate } from 'react-router-dom';
import type { WorkerInfo } from '@/types';
import { useForemanDashboard } from '@/TabletApp/components/useForemanDashboard';
import { useForemanStore } from '@/store/useForemanStore';
import { Button } from '@/components/ui/Button';
import AttendanceTab from '@/TabletApp/components/tabs/AttendanceTab';
import WorkLogsTab from '@/TabletApp/components/tabs/WorkLogsTab';
import ConfirmModal from '@/TabletApp/components/modals/ConfirmModal';

const ABSENCE_REASONS = [
    { id: 'sick', label: 'Лікарняний', textClass: 'text-[#60a5fa]', borderClass: 'border-[#60a5fa]/50', bgClass: 'bg-[#60a5fa]/10 hover:bg-[#60a5fa]/20' },
    { id: 'vacation', label: 'Відпустка', textClass: 'text-[#10b981]', borderClass: 'border-[#10b981]/50', bgClass: 'bg-[#10b981]/10 hover:bg-[#10b981]/20' },
    { id: 'personal', label: 'За свій рахунок', textClass: 'text-[#eab308]', borderClass: 'border-[#eab308]/50', bgClass: 'bg-[#eab308]/10 hover:bg-[#eab308]/20' },
    { id: 'truancy', label: 'Прогул', textClass: 'text-[#ef4444]', borderClass: 'border-[#ef4444]/50', bgClass: 'bg-[#ef4444]/10 hover:bg-[#ef4444]/20' },
];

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
                <ConfirmModal modalConfig={modalConfig} setModalConfig={setModalConfig} executeCloseShift={actions.executeCloseShift} />

                {absenceModalOpen && selectedWorkerForAbsence && createPortal(
                    <div className="fixed inset-0 bg-black/50 backdrop-blur-sm z-[999999] flex flex-col justify-end items-center p-4 pb-8" onClick={() => setAbsenceModalOpen(false)}>
                        <div className="w-full max-w-[400px] animate-fade-in-up" onClick={e => e.stopPropagation()}>

                            {/* Основной блок с причинами (Apple Action Sheet style) */}
                            <div className="bg-[#1c1c1e]/85 backdrop-blur-2xl rounded-[14px] overflow-hidden mb-2">
                                <div className="px-4 py-3 border-b border-white/10 text-center">
                                    <h2 className="text-[#8e8e93] text-[13px] font-semibold tracking-tight">
                                        {selectedWorkerForAbsence.full_name}
                                    </h2>
                                    <p className="text-[#8e8e93] text-xs mt-0.5">Оберіть причину відсутності</p>
                                </div>

                                <div className="flex flex-col">
                                    {ABSENCE_REASONS.map((r) => (
                                        <button
                                            key={r.id}
                                            onClick={() => handleAbsenceReasonSelect(r.id)}
                                            className={`w-full py-4 text-[20px] font-normal bg-transparent border-b border-white/10 last:border-0 hover:bg-white/10 active:bg-white/20 transition-colors ${r.textClass}`}
                                        >
                                            {r.label}
                                        </button>
                                    ))}
                                </div>
                            </div>

                            {/* Изолированная кнопка отмены с правильным зазором (mb-2 выше) */}
                            <button
                                onClick={() => setAbsenceModalOpen(false)}
                                className="w-full py-4 bg-[#1c1c1e]/90 backdrop-blur-2xl rounded-[14px] text-[#0a84ff] text-[20px] font-semibold transition-colors active:bg-[#2c2c2e]"
                            >
                                Скасувати
                            </button>
                        </div>
                    </div>, document.body
                )}

                <div className="flex flex-col sm:flex-row justify-between items-start sm:items-center gap-4 mb-2 pl-2">
                    <h1 className="text-3xl sm:text-4xl m-0 text-white font-black tracking-tight">Панель бригадира</h1>
                    <div className="flex w-full sm:w-auto gap-3">
                        <Button
                            variant="outline"
                            size="md"
                            className="flex-1 sm:flex-none text-[#eab308] border-[#eab308]/30 hover:border-[#eab308] bg-[#1c1c1e]"
                            onClick={() => navigate('/director')}
                        >
                            АДМІН
                        </Button>
                        <Button
                            variant="danger"
                            size="md"
                            className="flex-1 sm:flex-none !bg-red-500/10 !text-red-500 border border-red-500/20 hover:!bg-red-500/20"
                            onClick={onLogout}
                        >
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

                <div className="flex bg-[#1c1c1e] rounded-2xl p-1.5 border border-[#2c2c2e] shadow-inner mt-2">
                    <Button
                        variant={foremanStep === 'ATTENDANCE' ? 'secondary' : 'ghost'}
                        onClick={() => setForemanStep('ATTENDANCE')}
                        className={`flex-1 !h-12 text-[16px] font-black tracking-widest transition-all duration-200 ${foremanStep === 'ATTENDANCE' ? 'shadow-md border border-[#3a3a3c]' : 'text-[#8e8e93]'}`}
                    >
                        📋 ЯВКА
                    </Button>
                    <Button
                        variant={foremanStep === 'WORK_LOGS' ? 'secondary' : 'ghost'}
                        onClick={() => setForemanStep('WORK_LOGS')}
                        className={`flex-1 !h-12 text-[16px] font-black tracking-widest transition-all duration-200 ${foremanStep === 'WORK_LOGS' ? 'shadow-md border border-[#3a3a3c]' : 'text-[#8e8e93]'}`}
                    >
                        ⚙️ ВИРОБІТОК
                    </Button>
                </div>

                <div className="flex-grow flex flex-col w-full mt-2">
                    {foremanStep === 'ATTENDANCE' && <AttendanceTab attendance={state.attendance} filteredWorkers={computed.filteredWorkers} availableSpecs={computed.availableSpecs} toggleAttendance={actions.toggleAttendance} handleHoursChange={actions.handleHoursChange} handleHoursBlur={actions.handleHoursBlur} handleMinutesChange={actions.handleMinutesChange} deleteWorker={actions.deleteWorker} onRequireAbsenceReason={(worker: any) => { setSelectedWorkerForAbsence(worker); setAbsenceModalOpen(true); }} />}
                    {foremanStep === 'WORK_LOGS' && <WorkLogsTab />}
                </div>
            </div>
        </div>
    );
}