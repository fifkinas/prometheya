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

    return (
        <div className="screen fade-in-up" style={{ maxWidth: '1000px', width: '100%', padding: '20px', position: 'relative' }}>

            <ConfirmModal
                modalConfig={state.modalConfig}
                setModalConfig={actions.setModalConfig}
                executeCloseShift={actions.executeCloseShift}
            />

            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', width: '100%', marginBottom: '30px' }}>
                <h1 className="screen-title" style={{ fontSize: '2.5rem', margin: 0 }}>Панель бригадира</h1>
                <button
                    className="btn-primary"
                    style={{ margin: 0, padding: '15px 30px', width: 'auto', fontSize: '1.4rem', background: state.shiftStatus === 'closed' ? 'linear-gradient(135deg, #f59e0b 0%, #d97706 100%)' : '' }}
                    onClick={() => actions.setModalConfig({ show: true, type: state.shiftStatus === 'closed' ? 'overwrite' : 'initial' })}
                >
                    {state.shiftStatus === 'closed' ? '🔄 ПЕРЕЗАПИСАТИ ЗМІНУ' : '💾 ЗБЕРЕГТИ ЗМІНУ'}
                </button>
            </div>

            {state.statusMsg.text && (
                <div style={{ width: '100%', padding: '15px', borderRadius: '15px', marginBottom: '20px', textAlign: 'center', fontSize: '1.4rem', fontWeight: 'bold', border: '1px solid', backgroundColor: state.statusMsg.type === 'error' ? 'rgba(239, 68, 68, 0.1)' : state.statusMsg.type === 'success' ? 'rgba(16, 185, 129, 0.1)' : 'rgba(245, 158, 11, 0.1)', borderColor: state.statusMsg.type === 'error' ? 'rgba(239, 68, 68, 0.3)' : state.statusMsg.type === 'success' ? 'rgba(16, 185, 129, 0.3)' : 'rgba(245, 158, 11, 0.3)', color: state.statusMsg.type === 'error' ? '#ef4444' : state.statusMsg.type === 'success' ? '#10b981' : '#f59e0b' }}>
                    {state.statusMsg.text}
                </div>
            )}

            <div className="role-grid battery-grid" style={{ marginBottom: '20px', gap: '15px' }}>
                <button className={`role-square ${state.foremanStep === 'ATTENDANCE' ? 'role-solder' : 'inactive-square'}`} onClick={() => actions.setForemanStep('ATTENDANCE')} style={{ height: '70px', fontSize: '1.5rem', borderRadius: '15px' }}>📋 Явка та години</button>
                <button className={`role-square ${state.foremanStep === 'WORK_LOGS' ? 'role-welder' : 'inactive-square'}`} onClick={() => actions.setForemanStep('WORK_LOGS')} style={{ height: '70px', fontSize: '1.5rem', borderRadius: '15px' }}>⚙️ Виробіток за день</button>
            </div>

            {state.foremanStep === 'ATTENDANCE' && <AttendanceTab state={state} actions={actions} computed={computed} />}
            {state.foremanStep === 'WORK_LOGS' && <WorkLogsTab state={state} actions={actions} />}

            <button className="btn-secondary" style={{ marginTop: '30px', width: '100%', maxWidth: '100%' }} onClick={onLogout}>← Вийти з панелі бригадира</button>
        </div>
    );
}