import { useState, useCallback } from 'react';
import { createPortal } from 'react-dom';
import type { WorkerInfo, OrderInfo } from '@/types';
import { useForemanDashboard } from '@/TabletApp/components/useForemanDashboard';

import AttendanceTab from '@/TabletApp/components/tabs/AttendanceTab';
import WorkLogsTab from '@/TabletApp/components/tabs/WorkLogsTab';
import ConfirmModal from '@/TabletApp/components/modals/ConfirmModal';

import { foremanApi } from '@/api/foreman.api';

// 🔥 ОПТИМІЗАЦІЯ 1: Виносимо статику за межі компонента, щоб не перестворювати масиви при кожному рендері
const BATTERY_TYPES = [
    "PRO-6S3P-21700-EVE50E-01",
    "PRO-3S9P-21700-EVE50E-01",
    "PRO-5S1P-21700-50S-01",
    "PRO-8S2P-21700-50S-01",
    "PRO-6S2P-21700-50S-01",
    "PRO-6S2P-21700-P42A-01"
];

const ABSENCE_REASONS = [
    { id: 'sick', label: '🏥 Лікарняний', color: '#60a5fa', border: '#3b82f6', bg: 'rgba(59, 130, 246, 0.1)' },
    { id: 'vacation', label: '🌴 Відпустка', color: '#10b981', border: '#10b981', bg: 'rgba(16, 185, 129, 0.1)' },
    { id: 'personal', label: '🏠 За свій рахунок', color: '#eab308', border: '#eab308', bg: 'rgba(234, 179, 8, 0.1)' },
    { id: 'truancy', label: '🚫 Прогул (Без причини)', color: '#ef4444', border: '#ef4444', bg: 'rgba(239, 68, 68, 0.1)' },
];

interface ForemanDashboardProps {
    foremanCode: string;
    workersList: WorkerInfo[];
    activeOrders: OrderInfo[];
    onLogout: () => void;
}

export default function ForemanDashboard({ foremanCode, workersList, activeOrders, onLogout }: ForemanDashboardProps) {
    const { state, actions, computed } = useForemanDashboard({ workersList, activeOrders, foremanCode });

    // Стейти модалки
    const [absenceModalOpen, setAbsenceModalOpen] = useState(false);
    const [selectedWorkerForAbsence, setSelectedWorkerForAbsence] = useState<WorkerInfo | null>(null);
    const [isSubmitting, setIsSubmitting] = useState(false); // 🔥 ОПТИМІЗАЦІЯ 2: Захист від спаму кліками

    // 🔥 НОВИЙ СТЕЙТ: Глобальна батарея зміни
    const [globalBattery, setGlobalBattery] = useState<string>('');

    const getStatusStyles = useCallback((type: string) => {
        switch (type) {
            case 'error': return { bg: 'rgba(239, 68, 68, 0.1)', border: '1px solid rgba(239, 68, 68, 0.3)', color: '#ef4444' };
            case 'success': return { bg: 'rgba(16, 185, 129, 0.1)', border: '1px solid rgba(16, 185, 129, 0.3)', color: '#10b981' };
            default: return { bg: 'rgba(245, 158, 11, 0.1)', border: '1px solid rgba(245, 158, 11, 0.3)', color: '#f59e0b' };
        }
    }, []);

    const statusStyle = getStatusStyles(state.statusMsg?.type || '');

    // Ідеальний Optimistic UI з блокуванням кнопки під час запиту
    const handleAbsenceReasonSelect = async (reason: string) => {
        if (!selectedWorkerForAbsence || isSubmitting) return;

        setIsSubmitting(true);
        try {
            const shiftRes = await foremanApi.getCurrentShift();
            const currentShiftId = shiftRes.shift_id || shiftRes.data?.shift_id;

            if (!currentShiftId) throw new Error("Зміну не знайдено");

            await foremanApi.updateAttendance(currentShiftId, selectedWorkerForAbsence.id, false, 0, reason);

            setAbsenceModalOpen(false);
            actions.toggleAttendance(selectedWorkerForAbsence.id);
            setSelectedWorkerForAbsence(null);
        } catch {
            alert("Помилка збереження. Перевірте з'єднання.");
        } finally {
            setIsSubmitting(false);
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

                {/* МОДАЛКА ВІДСУТНОСТІ */}
                {absenceModalOpen && selectedWorkerForAbsence && createPortal(
                    <div className="print-modal-overlay" onClick={() => !isSubmitting && setAbsenceModalOpen(false)}>
                        <div
                            className="print-modal-content"
                            onClick={e => e.stopPropagation()}
                            style={{ border: '2px solid #ef4444', maxWidth: '400px' }}
                        >
                            <div style={{ fontSize: '3.5rem', marginBottom: '10px' }}>❓</div>
                            <h2 style={{ color: '#ef4444', margin: '0 0 10px 0', textTransform: 'uppercase', fontSize: '1.5rem' }}>
                                Чому відсутній?
                            </h2>
                            <p style={{ color: '#a1a1aa', marginBottom: '25px', fontSize: '1.1rem', lineHeight: '1.4' }}>
                                Вкажіть причину для <b>{selectedWorkerForAbsence.full_name}</b>. Без цієї інформації бухгалтерія не прийме звіт!
                            </p>

                            <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
                                {/* 🔥 ОПТИМІЗАЦІЯ 3: Рендер кнопок через map */}
                                {ABSENCE_REASONS.map((reason) => (
                                    <button
                                        key={reason.id}
                                        disabled={isSubmitting}
                                        style={{
                                            background: reason.bg, color: reason.color, border: `1px solid ${reason.border}`,
                                            padding: '16px', borderRadius: '14px', fontSize: '1.1rem', fontWeight: '900',
                                            cursor: isSubmitting ? 'not-allowed' : 'pointer', textTransform: 'uppercase',
                                            opacity: isSubmitting ? 0.6 : 1
                                        }}
                                        onClick={() => handleAbsenceReasonSelect(reason.id)}
                                    >
                                        {isSubmitting ? 'Збереження...' : reason.label}
                                    </button>
                                ))}
                            </div>

                            <button
                                disabled={isSubmitting}
                                style={{ marginTop: '20px', width: '100%', background: 'transparent', color: '#71717a', border: 'none', padding: '16px', fontSize: '1.1rem', fontWeight: '900', cursor: isSubmitting ? 'not-allowed' : 'pointer' }}
                                onClick={() => setAbsenceModalOpen(false)}
                            >
                                СКАСУВАТИ
                            </button>
                        </div>
                    </div>,
                    document.body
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

                {/* НАВІГАЦІЙНІ ВКЛАДКИ */}
                <div style={{ display: 'flex', background: '#18181b', borderRadius: '16px', padding: '6px', marginBottom: '15px', border: '1px solid #27272a' }}>
                    <button onClick={() => actions.setForemanStep('ATTENDANCE')} style={{ flex: 1, padding: '12px 0', fontSize: '1.1rem', fontWeight: '900', borderRadius: '12px', border: 'none', cursor: 'pointer', transition: 'all 0.3s', background: state.foremanStep === 'ATTENDANCE' ? '#eab308' : 'transparent', color: state.foremanStep === 'ATTENDANCE' ? '#000' : '#a1a1aa' }}>📋 Явка та години</button>
                    <button onClick={() => actions.setForemanStep('WORK_LOGS')} style={{ flex: 1, padding: '12px 0', fontSize: '1.1rem', fontWeight: '900', borderRadius: '12px', border: 'none', cursor: 'pointer', transition: 'all 0.3s', background: state.foremanStep === 'WORK_LOGS' ? '#eab308' : 'transparent', color: state.foremanStep === 'WORK_LOGS' ? '#000' : '#a1a1aa' }}>⚙️ Виробіток</button>
                </div>

                {/* 🔥 ГЛОБАЛЬНА БАТАРЕЯ ЗМІНИ */}
                {state.foremanStep === 'WORK_LOGS' && (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '8px', marginBottom: '25px', animation: 'fadeUp 0.3s ease-out' }}>
                        <span style={{ color: '#a1a1aa', fontWeight: 'bold', fontSize: '0.9rem', textTransform: 'uppercase', paddingLeft: '5px' }}>
                            🔋 Поточна збірка (Батарея зміни):
                        </span>
                        <select
                            value={globalBattery}
                            onChange={(e) => setGlobalBattery(e.target.value)}
                            style={{
                                width: '100%', padding: '16px 20px', borderRadius: '14px', border: `1px solid ${globalBattery ? '#10b981' : '#3f3f46'}`,
                                background: '#18181b', color: globalBattery ? '#10b981' : '#fff', fontSize: '1.1rem',
                                fontWeight: '900', outline: 'none', appearance: 'none', cursor: 'pointer',
                                boxShadow: globalBattery ? '0 0 15px rgba(16, 185, 129, 0.1)' : 'none', transition: 'all 0.2s'
                            }}
                        >
                            <option value="">-- Без поточної батареї --</option>
                            {BATTERY_TYPES.map(battery => (
                                <option key={battery} value={battery}>{battery}</option>
                            ))}
                        </select>
                    </div>
                )}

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
                    {state.foremanStep === 'WORK_LOGS' && (
                        <WorkLogsTab
                            state={state}
                            actions={actions}
                            globalBattery={globalBattery}
                        />
                    )}
                </div>

                <button className="btn-secondary" style={{ marginTop: '20px', width: '100%', padding: '15px', borderRadius: '16px', background: '#27272a', color: '#fff', border: 'none', fontSize: '1.1rem', fontWeight: 'bold' }} onClick={onLogout}>
                    ← ВИЙТИ З ПАНЕЛІ
                </button>
            </div>
        </div>
    );
}