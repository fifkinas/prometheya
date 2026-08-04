import { useState } from 'react';
import { createPortal } from 'react-dom';
import { useNavigate } from 'react-router-dom';
import type { WorkerInfo } from '@/types';
import { useForemanDashboard } from '@/TabletApp/components/useForemanDashboard';
import { useUpdateAttendanceMutation } from '@/features/foreman/api/foremanMutations';
import { useForemanStore } from '@/store/useForemanStore';
import { Button } from '@/components/ui/Button';
import AttendanceTab from '@/TabletApp/components/tabs/AttendanceTab';
import WorkLogsTab from '@/TabletApp/components/tabs/WorkLogsTab';
import ConfirmModal from '@/TabletApp/components/modals/ConfirmModal';

const ABSENCE_REASONS = [
    { id: 'sick', label: '🏥 Лікарняний', textClass: 'text-blue-400', borderClass: 'border-blue-500', bgClass: 'bg-blue-500/10' },
    { id: 'vacation', label: '🌴 Відпустка', textClass: 'text-emerald-500', borderClass: 'border-emerald-500', bgClass: 'bg-emerald-500/10' },
    { id: 'personal', label: 'Відгул', textClass: 'text-yellow-500', borderClass: 'border-yellow-500', bgClass: 'bg-yellow-500/10' },
    { id: 'truancy', label: '🚫 Прогул (Без причини)', textClass: 'text-red-500', borderClass: 'border-red-500', bgClass: 'bg-red-500/10' },
];

export default function ForemanDashboard({ foremanCode, onLogout }: { foremanCode: string, onLogout: () => void }) {
    const navigate = useNavigate();
    const { state, actions, computed } = useForemanDashboard({ foremanCode });

    const { foremanStep, setForemanStep, modalConfig, setModalConfig } = useForemanStore();
    const updateAttendanceMut = useUpdateAttendanceMutation();

    const [absenceModalOpen, setAbsenceModalOpen] = useState(false);
    const [selectedWorkerForAbsence, setSelectedWorkerForAbsence] = useState<WorkerInfo | null>(null);

    const handleAbsenceReasonSelect = (reason: string) => {
        if (!selectedWorkerForAbsence) return;

        setAbsenceModalOpen(false);
        actions.setAbsenceReasonLocally(selectedWorkerForAbsence.id, reason);
        setSelectedWorkerForAbsence(null);
    };

    return (
        <div className="flex justify-center w-full min-h-screen bg-[#000000] font-sans overflow-x-hidden pb-24">
            {/* 🔥 ЗБІЛЬШЕНО КОНТЕЙНЕР І ДОДАНО GAP-8 ДЛЯ ІДЕАЛЬНИХ ВІДСТУПІВ */}
            <div className="w-full max-w-[960px] p-6 flex flex-col gap-8 animate-fade-in box-border">

                <ConfirmModal modalConfig={modalConfig} setModalConfig={setModalConfig} executeCloseShift={actions.executeCloseShift} />

                {absenceModalOpen && selectedWorkerForAbsence && createPortal(
                    <div className="fixed inset-0 bg-black/85 backdrop-blur-sm z-[999999] flex justify-center items-center p-5" onClick={() => !updateAttendanceMut.isPending && setAbsenceModalOpen(false)}>
                        <div className="bg-[#1c1c1e] border border-[#2c2c2e] w-full max-w-[380px] p-8 rounded-[32px] shadow-2xl" onClick={e => e.stopPropagation()}>
                            <h2 className="text-white mb-2 text-2xl font-black uppercase tracking-widest text-center">Причина відсутності</h2>
                            <p className="text-[#a1a1aa] mb-8 text-[18px] font-bold text-center">{selectedWorkerForAbsence.full_name}</p>

                            <div className="flex flex-col gap-4">
                                {ABSENCE_REASONS.map((r) => (
                                    <button
                                        key={r.id}
                                        disabled={updateAttendanceMut.isPending}
                                        onClick={() => handleAbsenceReasonSelect(r.id)}
                                        className={`p-5 rounded-[20px] border ${r.bgClass} ${r.textClass} ${r.borderClass} font-black text-[17px] uppercase tracking-wider transition-transform active:scale-95 disabled:opacity-50`}
                                    >
                                        {updateAttendanceMut.isPending ? '⏳ Збереження...' : r.label}
                                    </button>
                                ))}
                            </div>
                            <button
                                disabled={updateAttendanceMut.isPending}
                                onClick={() => setAbsenceModalOpen(false)}
                                className="mt-6 w-full bg-transparent text-[#71717a] py-4 text-[17px] font-bold uppercase tracking-wider hover:text-white transition-colors cursor-pointer"
                            >
                                СКАСУВАТИ
                            </button>
                        </div>
                    </div>, document.body
                )}

                {/* ШАПКА */}
                <div className="flex justify-between items-center flex-wrap gap-5 bg-[#1c1c1e] p-6 rounded-[32px] border border-[#2c2c2e]">
                    <h1 className="text-3xl m-0 text-white uppercase font-black tracking-widest">Бригадир</h1>
                    <div className="flex gap-3">
                        <Button variant="outline" size="lg" className="border-[#3a3a3c] text-[#eab308] bg-[#1c1c1e] hover:bg-[#2c2c2e] rounded-[20px]" onClick={() => navigate('/director')}>
                            👑 Командний Центр
                        </Button>
                        <Button variant="ghost" size="lg" className="text-[#71717a] hover:text-white bg-[#1c1c1e] hover:bg-[#2c2c2e] rounded-[20px]" onClick={onLogout}>
                            Вийти
                        </Button>
                    </div>
                </div>

                {/* ВЕЛИЧЕЗНА КНОПКА */}
                <Button
                    variant={state.shiftStatus === 'closed' ? 'danger' : 'success'}
                    size="xl"
                    className="h-[88px] text-[24px] rounded-[32px] shadow-[0_15px_40px_rgba(16,185,129,0.25)] tracking-widest"
                    onClick={() => setModalConfig({ show: true, type: state.shiftStatus === 'closed' ? 'overwrite' : 'initial' })}
                >
                    {state.shiftStatus === 'closed' ? '🔄 Перезаписати зміну' : '💾 Зберегти зміну'}
                </Button>

                {/* ТОВСТІ ТАБИ */}
                <div className="flex bg-[#1c1c1e] rounded-[36px] p-3 border border-[#2c2c2e] shadow-inner gap-3">
                    <button
                        onClick={() => setForemanStep('ATTENDANCE')}
                        className={`flex-1 py-5 text-[18px] font-black uppercase tracking-widest rounded-[28px] cursor-pointer transition-all duration-300 ${foremanStep === 'ATTENDANCE' ? 'bg-[#eab308] text-black shadow-[0_8px_20px_rgba(234,179,8,0.25)] scale-[1.02]' : 'bg-transparent text-[#71717a] hover:text-white border-none'}`}
                    >
                        📋 Явка
                    </button>
                    <button
                        onClick={() => setForemanStep('WORK_LOGS')}
                        className={`flex-1 py-5 text-[18px] font-black uppercase tracking-widest rounded-[28px] cursor-pointer transition-all duration-300 ${foremanStep === 'WORK_LOGS' ? 'bg-[#eab308] text-black shadow-[0_8px_20px_rgba(234,179,8,0.25)] scale-[1.02]' : 'bg-transparent text-[#71717a] hover:text-white border-none'}`}
                    >
                        ⚙️ Виробіток
                    </button>
                </div>

                {/* КОНТЕНТ */}
                <div className="flex-grow flex flex-col w-full">
                    {foremanStep === 'ATTENDANCE' && <AttendanceTab attendance={state.attendance} filteredWorkers={computed.filteredWorkers} availableSpecs={computed.availableSpecs} toggleAttendance={actions.toggleAttendance} handleHoursChange={actions.handleHoursChange} handleHoursBlur={actions.handleHoursBlur} handleMinutesChange={actions.handleMinutesChange} deleteWorker={actions.deleteWorker} onRequireAbsenceReason={(worker: any) => { setSelectedWorkerForAbsence(worker); setAbsenceModalOpen(true); }} />}
                    {foremanStep === 'WORK_LOGS' && <WorkLogsTab />}
                </div>
            </div>
        </div>
    );
}