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
    { id: 'personal', label: '🏃‍♂️ Відгул', textClass: 'text-yellow-500', borderClass: 'border-yellow-500', bgClass: 'bg-yellow-500/10' },
    { id: 'truancy', label: '🚫 Прогул (Без причини)', textClass: 'text-red-500', borderClass: 'border-red-500', bgClass: 'bg-red-500/10' },
];

export default function ForemanDashboard({ foremanCode, onLogout }: any) {
    const navigate = useNavigate();
    const { state, actions, computed } = useForemanDashboard({ foremanCode });
    const { foremanStep, setForemanStep, modalConfig, setModalConfig } = useForemanStore();

    // 🔥 Використовуємо мутацію замість сирого fetch
    const updateAttendanceMut = useUpdateAttendanceMutation();

    const [absenceModalOpen, setAbsenceModalOpen] = useState(false);
    const [selectedWorkerForAbsence, setSelectedWorkerForAbsence] = useState<WorkerInfo | null>(null);

    const handleAbsenceReasonSelect = (reason: string) => {
        if (!selectedWorkerForAbsence || updateAttendanceMut.isPending) return;

        const currentShiftId = state.currentShiftId;
        if (!currentShiftId) {
            alert("Зміну не знайдено в системі. Спробуйте перезавантажити сторінку.");
            return;
        }

        updateAttendanceMut.mutate({
            shiftId: currentShiftId,
            workerId: selectedWorkerForAbsence.id,
            isPresent: false,
            hours: 0,
            absenceReason: reason
        }, {
            onSuccess: () => {
                setAbsenceModalOpen(false);
                actions.setAbsenceReasonLocally(selectedWorkerForAbsence.id, reason);
                setSelectedWorkerForAbsence(null);
            },
            onError: (error: any) => {
                alert(`❌ Помилка збереження: ${error.message}`);
            }
        });
    };

    return (
        <div className="flex justify-center w-full min-h-screen bg-black font-sans overflow-x-hidden">
            <div className="w-full max-w-[700px] p-5 flex flex-col animate-fade-in box-border">
                <ConfirmModal modalConfig={modalConfig} setModalConfig={setModalConfig} executeCloseShift={actions.executeCloseShift} />

                {/* Модалка причини відсутності */}
                {absenceModalOpen && selectedWorkerForAbsence && createPortal(
                    <div
                        className="fixed inset-0 bg-black/85 backdrop-blur-sm z-[999999] flex justify-center items-center p-5"
                        onClick={() => !updateAttendanceMut.isPending && setAbsenceModalOpen(false)}
                    >
                        <div className="bg-[#121214] border border-red-500 w-full max-w-[340px] p-6 rounded-2xl shadow-xl" onClick={e => e.stopPropagation()}>
                            <h2 className="text-red-500 mb-1 text-lg font-black uppercase tracking-wider">Чому відсутній?</h2>
                            <p className="text-[#a1a1aa] mb-5 text-base font-bold">{selectedWorkerForAbsence.full_name}</p>

                            <div className="flex flex-col gap-3">
                                {ABSENCE_REASONS.map((r) => (
                                    <button
                                        key={r.id}
                                        disabled={updateAttendanceMut.isPending}
                                        onClick={() => handleAbsenceReasonSelect(r.id)}
                                        className={`p-3 rounded-xl border ${r.bgClass} ${r.textClass} ${r.borderClass} font-bold text-base transition-transform active:scale-95 disabled:opacity-50`}
                                    >
                                        {updateAttendanceMut.isPending ? '⏳ Збереження...' : r.label}
                                    </button>
                                ))}
                            </div>
                            <button
                                disabled={updateAttendanceMut.isPending}
                                onClick={() => setAbsenceModalOpen(false)}
                                className="mt-4 w-full bg-transparent text-[#71717a] py-3 text-base font-bold uppercase tracking-wider hover:text-white transition-colors cursor-pointer"
                            >
                                СКАСУВАТИ
                            </button>
                        </div>
                    </div>, document.body
                )}

                {/* Шапка */}
                <div className="flex justify-between items-center mb-6 flex-wrap gap-3">
                    <h1 className="text-xl m-0 text-white uppercase font-black tracking-widest">Бригадир</h1>
                    <div className="flex gap-2">
                        <Button variant="outline" size="sm" className="border-[#27272a] text-[#eab308] bg-[#121214] hover:bg-[#18181b]" onClick={() => navigate('/director')}>
                            👑 Командний Центр
                        </Button>
                        <Button variant="ghost" size="sm" className="text-[#71717a]" onClick={onLogout}>
                            Вийти
                        </Button>
                    </div>
                </div>

                <Button
                    variant={state.shiftStatus === 'closed' ? 'danger' : 'success'}
                    size="lg"
                    className="mb-5 rounded-xl h-[56px]"
                    onClick={() => setModalConfig({ show: true, type: state.shiftStatus === 'closed' ? 'overwrite' : 'initial' })}
                >
                    {state.shiftStatus === 'closed' ? '🔄 Перезаписати зміну' : '💾 Зберегти зміну'}
                </Button>

                {/* Перемикач вкладок */}
                <div className="flex bg-[#121214] rounded-xl p-1 mb-5 border border-[#27272a]">
                    <button
                        onClick={() => setForemanStep('ATTENDANCE')}
                        className={`flex-1 py-3 text-[0.95rem] font-bold rounded-lg cursor-pointer transition-colors ${foremanStep === 'ATTENDANCE' ? 'bg-[#eab308] text-black shadow-md' : 'bg-transparent text-[#a1a1aa] hover:text-white border-none'}`}
                    >
                        📋 Явка
                    </button>
                    <button
                        onClick={() => setForemanStep('WORK_LOGS')}
                        className={`flex-1 py-3 text-[0.95rem] font-bold rounded-lg cursor-pointer transition-colors ${foremanStep === 'WORK_LOGS' ? 'bg-[#eab308] text-black shadow-md' : 'bg-transparent text-[#a1a1aa] hover:text-white border-none'}`}
                    >
                        ⚙️ Виробіток
                    </button>
                </div>

                {/* Контент вкладок */}
                <div className="flex-grow flex flex-col">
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
                            onRequireAbsenceReason={(worker: any) => { setSelectedWorkerForAbsence(worker); setAbsenceModalOpen(true); }}
                        />
                    )}
                    {foremanStep === 'WORK_LOGS' && <WorkLogsTab />}
                </div>
            </div>
        </div>
    );
}