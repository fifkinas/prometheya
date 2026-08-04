import { useState } from 'react';
import { createPortal } from 'react-dom';
import { useNavigate } from 'react-router-dom';
import type { WorkerInfo } from '@/types';
import { useForemanDashboard } from '@/TabletApp/components/useForemanDashboard';
import { useForemanStore } from '@/store/useForemanStore';
import AttendanceTab from '@/TabletApp/components/tabs/AttendanceTab';
import WorkLogsTab from '@/TabletApp/components/tabs/WorkLogsTab';
import ConfirmModal from '@/TabletApp/components/modals/ConfirmModal';

const ABSENCE_REASONS = [
    { id: 'sick', label: 'Лікарняний', textClass: 'text-blue-400', borderClass: 'border-blue-500/30', bgClass: 'bg-blue-500/10' },
    { id: 'vacation', label: 'Відпустка', textClass: 'text-emerald-500', borderClass: 'border-emerald-500/30', bgClass: 'bg-emerald-500/10' },
    { id: 'personal', label: 'За свій рахунок', textClass: 'text-yellow-500', borderClass: 'border-yellow-500/30', bgClass: 'bg-yellow-500/10' },
    { id: 'truancy', label: 'Прогул', textClass: 'text-red-500', borderClass: 'border-red-500/30', bgClass: 'bg-red-500/10' },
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
            <div className="w-full max-w-[1024px] p-4 sm:p-6 flex flex-col gap-5 animate-fade-in box-border">
                <ConfirmModal modalConfig={modalConfig} setModalConfig={setModalConfig} executeCloseShift={actions.executeCloseShift} />

                {absenceModalOpen && selectedWorkerForAbsence && createPortal(
                    <div className="fixed inset-0 bg-black/85 backdrop-blur-sm z-[999999] flex justify-center items-center p-4" onClick={() => setAbsenceModalOpen(false)}>
                        <div className="bg-[#1c1c1e] border border-[#2c2c2e] w-full max-w-[340px] p-6 rounded-[24px] shadow-2xl" onClick={e => e.stopPropagation()}>
                            <h2 className="text-white mb-1 text-lg font-bold tracking-wide text-center">Причина відсутності</h2>
                            <p className="text-[#8e8e93] mb-5 text-sm text-center truncate">{selectedWorkerForAbsence.full_name}</p>
                            <div className="flex flex-col gap-2.5">
                                {ABSENCE_REASONS.map((r) => (
                                    <button
                                        key={r.id}
                                        onClick={() => handleAbsenceReasonSelect(r.id)}
                                        className={`p-3.5 rounded-xl border ${r.bgClass} ${r.textClass} ${r.borderClass} font-semibold text-sm tracking-wide transition-transform active:scale-95`}
                                    >
                                        {r.label}
                                    </button>
                                ))}
                            </div>
                            <button
                                onClick={() => setAbsenceModalOpen(false)}
                                className="mt-3 w-full bg-transparent text-[#0a84ff] py-3 text-sm font-semibold tracking-wide hover:opacity-80 transition-opacity cursor-pointer"
                            >
                                СКАСУВАТИ
                            </button>
                        </div>
                    </div>, document.body
                )}

                {/* Big Tech Header */}
                <div className="flex flex-col sm:flex-row justify-between items-start sm:items-center gap-4 mb-2 pl-2">
                    <div className="flex flex-col gap-0.5">
                        <h1 className="text-2xl sm:text-3xl m-0 text-white font-black tracking-tight">Панель бригадира</h1>
                        <span className="text-[#8e8e93] text-sm font-medium">Керування зміною та виробітком</span>
                    </div>
                    <div className="flex w-full sm:w-auto gap-2">
                        <button className="flex-1 sm:flex-none px-5 py-2.5 bg-[#1c1c1e] border border-[#2c2c2e] text-[#eab308] text-sm font-bold rounded-xl hover:bg-[#2c2c2e] transition-colors active:scale-95" onClick={() => navigate('/director')}>
                            АДМІН
                        </button>
                        <button className="flex-1 sm:flex-none px-5 py-2.5 bg-red-500/10 border border-red-500/20 text-red-500 text-sm font-bold rounded-xl hover:bg-red-500/20 transition-colors active:scale-95" onClick={onLogout}>
                            ВИЙТИ
                        </button>
                    </div>
                </div>

                {/* Voluminous Main Action Button */}
                <button
                    className={`w-full h-[56px] text-[16px] font-black tracking-widest rounded-2xl transition-all duration-200 active:scale-[0.98] flex items-center justify-center
                        ${state.shiftStatus === 'closed'
                        ? 'bg-gradient-to-b from-[#3f3f46] to-[#27272a] text-red-500 border border-red-500/30 shadow-[0_4px_12px_rgba(239,68,68,0.15)]'
                        : 'bg-gradient-to-b from-[#10b981] to-[#059669] text-white border border-[#047857] shadow-[0_8px_20px_rgba(16,185,129,0.3)] hover:shadow-[0_8px_25px_rgba(16,185,129,0.4)] hover:brightness-110'}`}
                    onClick={() => setModalConfig({ show: true, type: state.shiftStatus === 'closed' ? 'overwrite' : 'initial' })}
                >
                    {state.shiftStatus === 'closed' ? 'ПЕРЕЗАПИСАТИ ЗМІНУ' : '💾 ЗБЕРЕГТИ ЗМІНУ'}
                </button>

                {/* Segmented Control */}
                <div className="flex bg-[#1c1c1e] rounded-2xl p-1 border border-[#2c2c2e] shadow-inner mt-2">
                    <button
                        onClick={() => setForemanStep('ATTENDANCE')}
                        className={`flex-1 py-2.5 text-[14px] font-bold tracking-wide rounded-xl transition-all duration-200 
                            ${foremanStep === 'ATTENDANCE' ? 'bg-[#2c2c2e] text-white shadow-sm border border-[#3a3a3c]' : 'bg-transparent text-[#8e8e93] hover:text-white border border-transparent'}`}
                    >
                        📋 ЯВКА
                    </button>
                    <button
                        onClick={() => setForemanStep('WORK_LOGS')}
                        className={`flex-1 py-2.5 text-[14px] font-bold tracking-wide rounded-xl transition-all duration-200 
                            ${foremanStep === 'WORK_LOGS' ? 'bg-[#2c2c2e] text-white shadow-sm border border-[#3a3a3c]' : 'bg-transparent text-[#8e8e93] hover:text-white border border-transparent'}`}
                    >
                        ⚙️ ВИРОБІТОК
                    </button>
                </div>

                {/* Tab Content */}
                <div className="flex-grow flex flex-col w-full mt-2">
                    {foremanStep === 'ATTENDANCE' && <AttendanceTab attendance={state.attendance} filteredWorkers={computed.filteredWorkers} availableSpecs={computed.availableSpecs} toggleAttendance={actions.toggleAttendance} handleHoursChange={actions.handleHoursChange} handleHoursBlur={actions.handleHoursBlur} handleMinutesChange={actions.handleMinutesChange} deleteWorker={actions.deleteWorker} onRequireAbsenceReason={(worker: any) => { setSelectedWorkerForAbsence(worker); setAbsenceModalOpen(true); }} />}
                    {foremanStep === 'WORK_LOGS' && <WorkLogsTab />}
                </div>
            </div>
        </div>
    );
}