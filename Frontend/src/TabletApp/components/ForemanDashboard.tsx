import type { WorkerInfo, OrderInfo } from '@/types';
import { useForemanDashboard } from '@/TabletApp/components/useForemanDashboard';

import AttendanceTab from '@/TabletApp/components/tabs/AttendanceTab';
import WorkLogsTab from '@/TabletApp/components/tabs/WorkLogsTab';
import ConfirmModal from '@/TabletApp/components/modals/ConfirmModal';

interface ForemanDashboardProps {
    foremanCode: string;
    workersList: WorkerInfo[];
    activeOrders: OrderInfo[];
    onLogout: () => void;
}

export default function ForemanDashboard({ workersList, activeOrders, onLogout }: ForemanDashboardProps) {
    const { state, actions, computed } = useForemanDashboard({ workersList, activeOrders });

    // 🔥 Clean Code: Винесли визначення кольорів у зручну функцію, щоб не було "каші" в HTML
    const getStatusStyles = (type: string) => {
        switch(type) {
            case 'error': return { bg: 'rgba(239, 68, 68, 0.1)', border: 'rgba(239, 68, 68, 0.3)', color: '#ef4444' };
            case 'success': return { bg: 'rgba(16, 185, 129, 0.1)', border: 'rgba(16, 185, 129, 0.3)', color: '#10b981' };
            default: return { bg: 'rgba(245, 158, 11, 0.1)', border: 'rgba(245, 158, 11, 0.3)', color: '#f59e0b' }; // warning
        }
    };

    const statusStyle = getStatusStyles(state.statusMsg.type);

    return (
        <div className="screen fade-in-up" style={{ maxWidth: '1000px', width: '100%', padding: '20px', position: 'relative', boxSizing: 'border-box' }}>

            <ConfirmModal
                modalConfig={state.modalConfig}
                setModalConfig={actions.setModalConfig}
                executeCloseShift={actions.executeCloseShift}
            />

            {/* 🔥 Адаптивний хедер (кнопки не налізають на текст) */}
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '15px', justifyContent: 'space-between', alignItems: 'center', width: '100%', marginBottom: '25px' }}>
                <h1 className="screen-title" style={{ fontSize: 'clamp(1.8rem, 5vw, 2.5rem)', margin: 0, textAlign: 'left', lineHeight: '1.1' }}>
                    Панель бригадира
                </h1>
                <button
                    className="btn-primary"
                    style={{ margin: 0, padding: '15px 20px', width: 'auto', flexGrow: 1, fontSize: '1.2rem', background: state.shiftStatus === 'closed' ? 'linear-gradient(135deg, #f59e0b 0%, #d97706 100%)' : 'var(--accent-main)', color: '#000' }}
                    onClick={() => actions.setModalConfig({ show: true, type: state.shiftStatus === 'closed' ? 'overwrite' : 'initial' })}
                >
                    {state.shiftStatus === 'closed' ? '🔄 ПЕРЕЗАПИСАТИ ЗМІНУ' : '💾 ЗБЕРЕГТИ ЗМІНУ'}
                </button>
            </div>

            {/* Виведення статусів */}
            {state.statusMsg.text && (
                <div style={{ width: '100%', padding: '15px', borderRadius: '15px', marginBottom: '20px', textAlign: 'center', fontSize: '1.2rem', fontWeight: 'bold', border: `1px solid ${statusStyle.border}`, backgroundColor: statusStyle.bg, color: statusStyle.color }}>
                    {state.statusMsg.text}
                </div>
            )}

            {/* 🔥 Адаптивні вкладки */}
            <div className="role-grid battery-grid" style={{ marginBottom: '20px', gap: '10px', display: 'flex', flexWrap: 'wrap' }}>
                <button className={`role-square ${state.foremanStep === 'ATTENDANCE' ? 'role-solder' : 'inactive-square'}`} onClick={() => actions.setForemanStep('ATTENDANCE')} style={{ height: 'auto', minHeight: '60px', padding: '10px', fontSize: '1.2rem', borderRadius: '15px', flex: '1 1 45%' }}>📋 Явка та години</button>
                <button className={`role-square ${state.foremanStep === 'WORK_LOGS' ? 'role-welder' : 'inactive-square'}`} onClick={() => actions.setForemanStep('WORK_LOGS')} style={{ height: 'auto', minHeight: '60px', padding: '10px', fontSize: '1.2rem', borderRadius: '15px', flex: '1 1 45%' }}>⚙️ Виробіток</button>
            </div>

            {state.foremanStep === 'ATTENDANCE' && <AttendanceTab state={state} actions={actions} computed={computed} />}
            {state.foremanStep === 'WORK_LOGS' && <WorkLogsTab state={state} actions={actions} />}

            <button className="btn-secondary" style={{ marginTop: '30px', width: '100%', maxWidth: '100%' }} onClick={onLogout}>← Вийти з панелі бригадира</button>
        </div>
    );
}