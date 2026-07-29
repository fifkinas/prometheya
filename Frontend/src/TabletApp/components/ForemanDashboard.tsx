import { useState, useCallback } from 'react';
import type { WorkerInfo, OrderInfo } from '@/types';
import { useForemanDashboard } from '@/TabletApp/components/useForemanDashboard';

import AttendanceTab from '@/TabletApp/components/tabs/AttendanceTab';
import WorkLogsTab from '@/TabletApp/components/tabs/WorkLogsTab';
import ConfirmModal from '@/TabletApp/components/modals/ConfirmModal';

import { foremanApi } from '@/api/foreman.api';

interface ForemanDashboardProps {
    foremanCode: string;
    workersList: WorkerInfo[];
    activeOrders: OrderInfo[];
    onLogout: () => void;
}

export default function ForemanDashboard({ foremanCode, workersList, activeOrders, onLogout }: ForemanDashboardProps) {
    const { state, actions, computed } = useForemanDashboard({ workersList, activeOrders, foremanCode });

    const [absenceModalOpen, setAbsenceModalOpen] = useState(false);
    const [selectedWorkerForAbsence, setSelectedWorkerForAbsence] = useState<WorkerInfo | null>(null);

    const getStatusStyles = useCallback((type: string) => {
        switch(type) {
            case 'error': return { bg: 'rgba(239, 68, 68, 0.1)', border: '1px solid rgba(239, 68, 68, 0.3)', color: '#ef4444' };
            case 'success': return { bg: 'rgba(16, 185, 129, 0.1)', border: '1px solid rgba(16, 185, 129, 0.3)', color: '#10b981' };
            default: return { bg: 'rgba(245, 158, 11, 0.1)', border: '1px solid rgba(245, 158, 11, 0.3)', color: '#f59e0b' };
        }
    }, []);

    const statusStyle = getStatusStyles(state.statusMsg?.type || '');

    // 🔥 ІДЕАЛЬНИЙ OPTIMISTIC UI: Отримуємо shiftId, відправляємо причину і оновлюємо UI
    const handleAbsenceReasonSelect = async (reason: string) => {
        if (!selectedWorkerForAbsence) return;

        try {
            // 1. Отримуємо актуальний shiftId
            const shiftRes = await foremanApi.getCurrentShift();
            const currentShiftId = shiftRes.shift_id || shiftRes.data?.shift_id;

            if (!currentShiftId) throw new Error("Зміну не знайдено");

            // 2. Відправляємо відмітку "Відсутній" з причиною
            await foremanApi.updateAttendance(currentShiftId, selectedWorkerForAbsence.id, false, 0, reason);

            // 3. Закриваємо модалку
            setAbsenceModalOpen(false);
            setSelectedWorkerForAbsence(null);

            // 4. Оновлюємо UI через твій існуючий action, щоб зникла галочка "Присутній"
            actions.toggleAttendance(selectedWorkerForAbsence.id);
        } catch (error) {
            alert("Помилка збереження. Перевірте з'єднання.");
        }
    };

    return (
        <div style={{ display: 'flex', justifyContent: 'center', width: '100%', minHeight: '100vh', backgroundColor: '#09090b' }}>
            <div className="screen fade-in-up" style={{ margin: '0 auto', maxWidth: '1000px', width: '100%', padding: '20px', display: 'flex', flexDirection: 'column', boxSizing: 'border-box' }}>

                <ConfirmModal
                    modalConfig={state.modalConfig}
                    setModalConfig={actions.setModalConfig}
                    executeCloseShift={actions.executeCloseShift}
                />

                {/* 🔥 МОДАЛКА ПРИЧИНИ ВІДСУТНОСТІ */}
                {absenceModalOpen && selectedWorkerForAbsence && (
                    <div className="print-modal-overlay" onClick={() => setAbsenceModalOpen(false)}>
                        <div className="print-modal-content" onClick={e => e.stopPropagation()} style={{ border: '2px solid #ef4444', maxWidth: '450px' }}>
                            <div style={{ fontSize: '3.5rem', marginBottom: '10px' }}>❓</div>
                            <h2 className="modal-title" style={{ color: '#ef4444' }}>Чому відсутній?</h2>
                            <p style={{ color: '#a1a1aa', marginBottom: '25px', fontSize: '1.1rem', lineHeight: '1.4' }}>
                                Вкажіть причину для <b>{selectedWorkerForAbsence.full_name}</b>. Без цієї інформації бухгалтерія не прийме звіт!
                            </p>

                            <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
                                <button className="btn-secondary" style={{ background: 'rgba(59, 130, 246, 0.1)', color: '#60a5fa', border: '1px solid #3b82f6', padding: '15px' }} onClick={() => handleAbsenceReasonSelect('sick')}>🏥 Лікарняний</button>
                                <button className="btn-secondary" style={{ background: 'rgba(16, 185, 129, 0.1)', color: '#10b981', border: '1px solid #10b981', padding: '15px' }} onClick={() => handleAbsenceReasonSelect('vacation')}>🌴 Відпустка</button>
                                <button className="btn-secondary" style={{ background: 'rgba(234, 179, 8, 0.1)', color: '#eab308', border: '1px solid #eab308', padding: '15px' }} onClick={() => handleAbsenceReasonSelect('personal')}>🏠 За свій рахунок</button>
                                <button className="btn-secondary" style={{ background: 'rgba(239, 68, 68, 0.1)', color: '#ef4444', border: '1px solid #ef4444', padding: '15px' }} onClick={() => handleAbsenceReasonSelect('truancy')}>🚫 Прогул (Без причини)</button>
                            </div>

                            <button className="cancel-btn" style={{ marginTop: '20px', width: '100%' }} onClick={() => setAbsenceModalOpen(false)}>
                                Скасувати
                            </button>
                        </div>
                    </div>
                )}

                <h1 className="screen-title" style={{ fontSize: 'clamp(1.8rem, 5vw, 2.5rem)', margin: '0 0 15px 0', textAlign: 'center', lineHeight: '1.1' }}>
                    ПАНЕЛЬ БРИГАДИРА
                </h1>

                <button
                    style={{
                        margin: '0 0 20px 0', padding: '15px 20px', width: '100%', fontSize: '1.2rem', fontWeight: '900', letterSpacing: '1px', textTransform: 'uppercase', borderRadius: '16px', border: 'none', cursor: 'pointer', transition: 'all 0.2s',
                        background: state.shiftStatus === 'closed' ? '#ef4444' : '#10b981',
                        color: '#fff',
                        boxShadow: state.shiftStatus === 'closed' ? '0 8px 20px rgba(239, 68, 68, 0.3)' : '0 8px 20px rgba(16, 185, 129, 0.3)'
                    }}
                    onClick={() => actions.setModalConfig({ show: true, type: state.shiftStatus === 'closed' ? 'overwrite' : 'initial' })}
                >
                    {state.shiftStatus === 'closed' ? '🔄 ПЕРЕЗАПИСАТИ ЗМІНУ' : '💾 ЗБЕРЕГТИ ЗМІНУ'}
                </button>

                {state.statusMsg?.text && (
                    <div style={{ width: '100%', padding: '15px', borderRadius: '15px', marginBottom: '20px', textAlign: 'center', fontSize: '1.2rem', fontWeight: 'bold', border: statusStyle.border, backgroundColor: statusStyle.bg, color: statusStyle.color }}>
                        {state.statusMsg.text}
                    </div>
                )}

                <div style={{ display: 'flex', background: '#18181b', borderRadius: '16px', padding: '6px', marginBottom: '25px', border: '1px solid #27272a' }}>
                    <button onClick={() => actions.setForemanStep('ATTENDANCE')} style={{ flex: 1, padding: '12px 0', fontSize: '1.1rem', fontWeight: '900', borderRadius: '12px', border: 'none', cursor: 'pointer', transition: 'all 0.3s', background: state.foremanStep === 'ATTENDANCE' ? '#eab308' : 'transparent', color: state.foremanStep === 'ATTENDANCE' ? '#000' : '#a1a1aa' }}>📋 Явка та години</button>
                    <button onClick={() => actions.setForemanStep('WORK_LOGS')} style={{ flex: 1, padding: '12px 0', fontSize: '1.1rem', fontWeight: '900', borderRadius: '12px', border: 'none', cursor: 'pointer', transition: 'all 0.3s', background: state.foremanStep === 'WORK_LOGS' ? '#eab308' : 'transparent', color: state.foremanStep === 'WORK_LOGS' ? '#000' : '#a1a1aa' }}>⚙️ Виробіток</button>
                </div>

                <div style={{ flexGrow: 1, display: 'flex', flexDirection: 'column' }}>
                    {state.foremanStep === 'ATTENDANCE' && (
                        <AttendanceTab
                            state={state}
                            actions={actions}
                            computed={computed}
                            onRequireAbsenceReason={(worker: WorkerInfo) => {
                                setSelectedWorkerForAbsence(worker);
                                setAbsenceModalOpen(true);
                            }}
                        />
                    )}
                    {state.foremanStep === 'WORK_LOGS' && <WorkLogsTab state={state} actions={actions} />}
                </div>

                <button className="btn-secondary" style={{ marginTop: '20px', width: '100%', padding: '15px', borderRadius: '16px', background: '#27272a', color: '#fff', border: 'none', fontSize: '1.1rem', fontWeight: 'bold' }} onClick={onLogout}>
                    ← ВИЙТИ З ПАНЕЛІ
                </button>
            </div>
        </div>
    );
}