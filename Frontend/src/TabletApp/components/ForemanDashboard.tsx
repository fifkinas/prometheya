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

    const getStatusStyles = (type: string) => {
        switch(type) {
            case 'error': return { bg: 'rgba(239, 68, 68, 0.1)', border: 'rgba(239, 68, 68, 0.3)', color: '#ef4444' };
            case 'success': return { bg: 'rgba(16, 185, 129, 0.1)', border: 'rgba(16, 185, 129, 0.3)', color: '#10b981' };
            default: return { bg: 'rgba(245, 158, 11, 0.1)', border: 'rgba(245, 158, 11, 0.3)', color: '#f59e0b' };
        }
    };

    const statusStyle = getStatusStyles(state.statusMsg.type);

    return (
        // 🔥 ФІКС ЦЕНТРУВАННЯ: Обгортка, що розтягується на весь екран і центрує вміст
        <div style={{ display: 'flex', justifyContent: 'center', width: '100%', minHeight: '100vh', backgroundColor: '#09090b' }}>
            <div className="screen fade-in-up" style={{ margin: '0 auto', maxWidth: '1000px', width: '100%', padding: '20px', display: 'flex', flexDirection: 'column', boxSizing: 'border-box' }}>

                <ConfirmModal modalConfig={state.modalConfig} setModalConfig={actions.setModalConfig} executeCloseShift={actions.executeCloseShift} />

                <h1 className="screen-title" style={{ fontSize: 'clamp(1.8rem, 5vw, 2.5rem)', margin: '0 0 15px 0', textAlign: 'center', lineHeight: '1.1' }}>
                    ПАНЕЛЬ БРИГАДИРА
                </h1>

                {/* 🔥 КНОПКА ЗБЕРЕЖЕННЯ */}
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

                {state.statusMsg.text && (
                    <div style={{ width: '100%', padding: '15px', borderRadius: '15px', marginBottom: '20px', textAlign: 'center', fontSize: '1.2rem', fontWeight: 'bold', border: `1px solid ${statusStyle.border}`, backgroundColor: statusStyle.bg, color: statusStyle.color }}>
                        {state.statusMsg.text}
                    </div>
                )}

                {/* 🔥 ВКЛАДКИ */}
                <div style={{ display: 'flex', background: '#18181b', borderRadius: '16px', padding: '6px', marginBottom: '25px', border: '1px solid #27272a' }}>
                    <button
                        onClick={() => actions.setForemanStep('ATTENDANCE')}
                        style={{ flex: 1, padding: '12px 0', fontSize: '1.1rem', fontWeight: '900', borderRadius: '12px', border: 'none', cursor: 'pointer', transition: 'all 0.3s', background: state.foremanStep === 'ATTENDANCE' ? '#eab308' : 'transparent', color: state.foremanStep === 'ATTENDANCE' ? '#000' : '#a1a1aa' }}
                    >
                        📋 Явка та години
                    </button>
                    <button
                        onClick={() => actions.setForemanStep('WORK_LOGS')}
                        style={{ flex: 1, padding: '12px 0', fontSize: '1.1rem', fontWeight: '900', borderRadius: '12px', border: 'none', cursor: 'pointer', transition: 'all 0.3s', background: state.foremanStep === 'WORK_LOGS' ? '#eab308' : 'transparent', color: state.foremanStep === 'WORK_LOGS' ? '#000' : '#a1a1aa' }}
                    >
                        ⚙️ Виробіток
                    </button>
                </div>

                <div style={{ flexGrow: 1, display: 'flex', flexDirection: 'column' }}>
                    {state.foremanStep === 'ATTENDANCE' && <AttendanceTab state={state} actions={actions} computed={computed} />}
                    {state.foremanStep === 'WORK_LOGS' && <WorkLogsTab state={state} actions={actions} />}
                </div>

                <button className="btn-secondary" style={{ marginTop: '20px', width: '100%', padding: '15px', borderRadius: '16px', background: '#27272a', color: '#fff', border: 'none', fontSize: '1.1rem', fontWeight: 'bold' }} onClick={onLogout}>
                    ← ВИЙТИ З ПАНЕЛІ
                </button>
            </div>
        </div>
    );
}