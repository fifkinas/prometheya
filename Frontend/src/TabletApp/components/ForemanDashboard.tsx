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
    { id: 'sick', label: 'Лікарняний', textClass: 'text-blue-400', borderClass: 'border-blue-500/30', bgClass: 'bg-blue-500/10' },
    { id: 'vacation', label: 'Відпустка', textClass: 'text-emerald-500', borderClass: 'border-emerald-500/30', bgClass: 'bg-emerald-500/10' },
    { id: 'personal', label: 'За свій рахунок', textClass: 'text-yellow-500', borderClass: 'border-yellow-500/30', bgClass: 'bg-yellow-500/10' },
    { id: 'truancy', label: 'Прогул (Без пов.)', textClass: 'text-red-500', borderClass: 'border-red-500/30', bgClass: 'bg-red-500/10' },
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
                    <div className="fixed inset-0 bg-black/85 backdrop-blur-sm z-[999999] flex justify-center items-center p-5" onClick={() => setAbsenceModalOpen(false)}>
                        <div className="bg-[#1c1c1e] border border-[#2c2c2e] w-full max-w-[380px] p-6 sm:p-8 rounded-[24px] shadow-2xl" onClick={e => e.stopPropagation()}>
                            <h2 className="text-white mb-2 text-xl font-semibold tracking-wide text-center">Оберіть причину</h2>
                            <p className="text-[#8e8e93] mb-6 text-sm text-center">{selectedWorkerForAbsence.full_name}</p>
                            <div className="flex flex-col gap-3">
                                {ABSENCE_REASONS.map((r) => (
                                    <button
                                        key={r.id}
                                        onClick={() => handleAbsenceReasonSelect(r.id)}
                                        className={`p-4 rounded-xl border ${r.bgClass} ${r.textClass} ${r.borderClass} font-semibold text-sm tracking-wide transition-transform active:scale-95`}
                                    >
                                        {r.label}
                                    </button>
                                ))}
                            </div>
                            <button
                                onClick={() => setAbsenceModalOpen(false)}
                                className="mt-4 w-full bg-transparent text-[#0a84ff] py-4 text-sm font-semibold tracking-wide hover:opacity-80 transition-opacity cursor-pointer"
                            >
                                СКАСУВАТИ
                            </button>
                        </div>
                    </div>, document.body
                )}

                {/* Header */}
                <div className="flex flex-col sm:flex-row justify-between items-start sm:items-center gap-4 bg-[#1c1c1e] p-5 rounded-2xl border border-[#2c2c2e]">
                    <h1 className="text-xl sm:text-2xl m-0 text-white font-semibold tracking-wide">Панель бригадира</h1>
                    <div className="flex w-full sm:w-auto gap-3">
                        <Button variant="outline" size="sm" className="flex-1 sm:flex-none border-[#3a3a3c] text-[#eab308] bg-[#2c2c2e] hover:bg-[#3a3a3c] rounded-xl" onClick={() => navigate('/director')}>
                            Адмін
                        </Button>
                        <Button variant="ghost" size="sm" className="flex-1 sm:flex-none text-[#ef4444] bg-[#2c2c2e] hover:bg-red-500/20 rounded-xl" onClick={onLogout}>
                            Вийти
                        </Button>
                    </div>
                </div>

                {/* Main Action Button */}
                <button
                    className={`w-full py-4 text-lg font-semibold tracking-wide rounded-2xl transition-all shadow-sm active:scale-[0.98]
                        ${state.shiftStatus === 'closed'
                        ? 'bg-red-500/10 text-red-500 border border-red-500/30'
                        : 'bg-[#10b981] text-black border border-[#10b981] shadow-[0_4px_14px_0_rgba(16,185,129,0.39)] hover:bg-[#059669]'}`}
                    onClick={() => setModalConfig({ show: true, type: state.shiftStatus === 'closed' ? 'overwrite' : 'initial' })}
                >
                    {state.shiftStatus === 'closed' ? 'ПЕРЕЗАПИСАТИ ЗМІНУ' : '💾 ЗБЕРЕГТИ ЗМІНУ'}
                </button>

                {/* Segmented Control (Apple Style) */}
                <div className="flex bg-[#1c1c1e] rounded-[14px] p-1 border border-[#2c2c2e] shadow-inner">
                    <button
                        onClick={() => setForemanStep('ATTENDANCE')}
                        className={`flex-1 py-2.5 text-[15px] font-semibold tracking-wide rounded-[10px] transition-all duration-200 
                            ${foremanStep === 'ATTENDANCE' ? 'bg-[#2c2c2e] text-white shadow-sm' : 'bg-transparent text-[#8e8e93] hover:text-white'}`}
                    >
                        📋 ЯВКА
                    </button>
                    <button
                        onClick={() => setForemanStep('WORK_LOGS')}
                        className={`flex-1 py-2.5 text-[15px] font-semibold tracking-wide rounded-[10px] transition-all duration-200 
                            ${foremanStep === 'WORK_LOGS' ? 'bg-[#2c2c2e] text-white shadow-sm' : 'bg-transparent text-[#8e8e93] hover:text-white'}`}
                    >
                        ⚙️ ВИРОБІТОК
                    </button>
                </div>

                {/* Tab Content */}
                <div className="flex-grow flex flex-col w-full">
                    {foremanStep === 'ATTENDANCE' && <AttendanceTab attendance={state.attendance} filteredWorkers={computed.filteredWorkers} availableSpecs={computed.availableSpecs} toggleAttendance={actions.toggleAttendance} handleHoursChange={actions.handleHoursChange} handleHoursBlur={actions.handleHoursBlur} handleMinutesChange={actions.handleMinutesChange} deleteWorker={actions.deleteWorker} onRequireAbsenceReason={(worker: any) => { setSelectedWorkerForAbsence(worker); setAbsenceModalOpen(true); }} />}
                    {foremanStep === 'WORK_LOGS' && <WorkLogsTab />}
                </div>
            </div>
        </div>
    );
}