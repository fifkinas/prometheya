import { useState } from 'react';
import { createPortal } from 'react-dom';
import { useNavigate } from 'react-router-dom';
import type { WorkerInfo } from '@/types';
import { useForemanDashboard } from '@/TabletApp/components/useForemanDashboard';
import AttendanceTab from '@/TabletApp/components/tabs/AttendanceTab';
import WorkLogsTab from '@/TabletApp/components/tabs/WorkLogsTab';
import ConfirmModal from '@/TabletApp/components/modals/ConfirmModal';

const ABSENCE_REASONS = [
    { id: 'sick', label: '🏥 Лікарняний', color: '#60a5fa', border: '#3b82f6', bg: 'rgba(59, 130, 246, 0.1)' },
    { id: 'vacation', label: '🌴 Відпустка', color: '#10b981', border: '#10b981', bg: 'rgba(16, 185, 129, 0.1)' },
    { id: 'personal', label: 'Відгул', color: '#eab308', border: '#eab308', bg: 'rgba(234, 179, 8, 0.1)' },
    { id: 'truancy', label: '🚫 Прогул (Без причини)', color: '#ef4444', border: '#ef4444', bg: 'rgba(239, 68, 68, 0.1)' },
];

export default function ForemanDashboard({ foremanCode, workersList, activeOrders, onLogout }: any) {
    const navigate = useNavigate();
    const { state, actions, computed } = useForemanDashboard({ workersList, activeOrders, foremanCode });
    const [absenceModalOpen, setAbsenceModalOpen] = useState(false);
    const [selectedWorkerForAbsence, setSelectedWorkerForAbsence] = useState<WorkerInfo | null>(null);
    const [isSubmitting, setIsSubmitting] = useState(false);

    const handleAbsenceReasonSelect = async (reason: string) => {
        if (!selectedWorkerForAbsence || isSubmitting) return;
        setIsSubmitting(true);
        try {
            // 🔥 ФІКС 1: Беремо ID зміни прямо зі стейту
            const currentShiftId = state.currentShiftId;
            if (!currentShiftId) throw new Error("Зміну не знайдено в системі. Спробуйте перезавантажити сторінку.");

            // 🔥 ФІКС 2: Прямий fetch з обов'язковою передачею admin-code
            const res = await fetch(`/api/v1/foreman/shift/${currentShiftId}/attendance/${selectedWorkerForAbsence.id}`, {
                method: 'PUT',
                headers: {
                    'Content-Type': 'application/json',
                    'admin-code': foremanCode || ''
                },
                credentials: 'include',
                body: JSON.stringify({
                    is_present: false,
                    hours: 0,
                    minutes: 0,
                    absence_reason: reason
                })
            });

            // 🔥 ПРОЗОРА ОБРОБКА ПОМИЛОК
            if (!res.ok) {
                const errData = await res.json().catch(() => ({}));
                let errorText = `HTTP ${res.status}`;

                // Якщо FastAPI повертає список помилок валідації (422 Unprocessable Entity)
                if (errData.detail && Array.isArray(errData.detail)) {
                    errorText = errData.detail.map((d: any) => `${d.loc?.join('->')}: ${d.msg}`).join(' | ');
                }
                // Якщо це звичайна текстова помилка
                else if (errData.detail) {
                    errorText = errData.detail;
                }

                throw new Error(errorText);
            }

            setAbsenceModalOpen(false);
            actions.setAbsenceReasonLocally(selectedWorkerForAbsence.id, reason);
            setSelectedWorkerForAbsence(null);
        } catch (error: any) {
            // Тепер ми побачимо ТОЧНУ причину, чому запит не пройшов
            alert(`❌ Помилка збереження: ${error.message}`);
        } finally {
            setIsSubmitting(false);
        }
    };

    return (
        <div style={{ display: 'flex', justifyContent: 'center', width: '100vw', maxWidth: '100%', overflowX: 'hidden', minHeight: '100vh', backgroundColor: '#000', fontFamily: 'system-ui, sans-serif' }}>
            <div className="fade-in-up" style={{ margin: '0 auto', maxWidth: '700px', width: '100%', padding: '20px', display: 'flex', flexDirection: 'column', boxSizing: 'border-box', overflowX: 'hidden' }}>
                <ConfirmModal modalConfig={state.modalConfig} setModalConfig={actions.setModalConfig} executeCloseShift={actions.executeCloseShift} />

                {absenceModalOpen && selectedWorkerForAbsence && createPortal(
                    <div className="print-modal-overlay" onClick={() => !isSubmitting && setAbsenceModalOpen(false)}>
                        <div className="print-modal-content" onClick={e => e.stopPropagation()} style={{ border: '1px solid #ef4444', maxWidth: '340px', padding: '25px', borderRadius: '16px' }}>
                            <h2 style={{ color: '#ef4444', margin: '0 0 5px 0', textTransform: 'uppercase', fontSize: '1.2rem' }}>Чому відсутній?</h2>
                            <p style={{ color: '#a1a1aa', marginBottom: '20px', fontSize: '0.95rem' }}>{selectedWorkerForAbsence.full_name}</p>
                            <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
                                {ABSENCE_REASONS.map((r) => (
                                    <button key={r.id} disabled={isSubmitting} onClick={() => handleAbsenceReasonSelect(r.id)} style={{ background: r.bg, color: r.color, border: `1px solid ${r.border}`, padding: '14px', borderRadius: '8px', fontSize: '1rem', fontWeight: 'bold', cursor: isSubmitting ? 'not-allowed' : 'pointer' }}>{isSubmitting ? '⏳ Збереження...' : r.label}</button>
                                ))}
                            </div>
                            <button disabled={isSubmitting} onClick={() => setAbsenceModalOpen(false)} style={{ marginTop: '15px', width: '100%', background: 'transparent', color: '#71717a', border: 'none', padding: '10px', fontSize: '1rem', fontWeight: 'bold', cursor: 'pointer' }}>СКАСУВАТИ</button>
                        </div>
                    </div>, document.body
                )}

                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '25px', flexWrap: 'wrap', gap: '10px' }}>
                    <h1 style={{ fontSize: '1.3rem', margin: 0, color: '#fff', textTransform: 'uppercase', fontWeight: '900', letterSpacing: '1px' }}>Бригадир</h1>
                    <div style={{ display: 'flex', gap: '10px' }}>
                        <button onClick={() => navigate('/director')} style={{ background: '#121214', color: '#eab308', border: '1px solid #27272a', padding: '8px 14px', borderRadius: '8px', fontWeight: 'bold', cursor: 'pointer', fontSize: '0.85rem' }}>👑 Командний Центр</button>
                        <button onClick={onLogout} style={{ background: 'transparent', color: '#71717a', border: 'none', padding: '8px 10px', fontWeight: 'bold', cursor: 'pointer', fontSize: '0.85rem' }}>Вийти</button>
                    </div>
                </div>

                <button style={{ margin: '0 0 20px 0', padding: '16px', width: '100%', fontSize: '1rem', fontWeight: '900', textTransform: 'uppercase', borderRadius: '12px', border: 'none', cursor: 'pointer', background: state.shiftStatus === 'closed' ? '#ef4444' : '#10b981', color: '#fff' }} onClick={() => actions.setModalConfig({ show: true, type: state.shiftStatus === 'closed' ? 'overwrite' : 'initial' })}>
                    {state.shiftStatus === 'closed' ? '🔄 Перезаписати зміну' : '💾 Зберегти зміну'}
                </button>

                <div style={{ display: 'flex', background: '#121214', borderRadius: '12px', padding: '4px', marginBottom: '20px', border: '1px solid #27272a' }}>
                    <button onClick={() => actions.setForemanStep('ATTENDANCE')} style={{ flex: 1, padding: '12px 0', fontSize: '0.95rem', fontWeight: 'bold', borderRadius: '8px', border: 'none', cursor: 'pointer', background: state.foremanStep === 'ATTENDANCE' ? '#eab308' : 'transparent', color: state.foremanStep === 'ATTENDANCE' ? '#000' : '#a1a1aa' }}>📋 Явка</button>
                    <button onClick={() => actions.setForemanStep('WORK_LOGS')} style={{ flex: 1, padding: '12px 0', fontSize: '0.95rem', fontWeight: 'bold', borderRadius: '8px', border: 'none', cursor: 'pointer', background: state.foremanStep === 'WORK_LOGS' ? '#eab308' : 'transparent', color: state.foremanStep === 'WORK_LOGS' ? '#000' : '#a1a1aa' }}>⚙️ Виробіток</button>
                </div>

                <div style={{ flexGrow: 1, display: 'flex', flexDirection: 'column' }}>
                    {state.foremanStep === 'ATTENDANCE' && <AttendanceTab state={state} actions={actions} computed={computed} onRequireAbsenceReason={(worker: any) => { setSelectedWorkerForAbsence(worker); setAbsenceModalOpen(true); }} />}
                    {state.foremanStep === 'WORK_LOGS' && <WorkLogsTab state={state} actions={actions} />}
                </div>
            </div>
        </div>
    );
}