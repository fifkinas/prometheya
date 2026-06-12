import { useState } from 'react';

interface ForemanDashboardProps {
    workersList: any[];
    activeOrders: any[];
    onLogout: () => void;
}

export default function ForemanDashboard({ workersList, activeOrders, onLogout }: ForemanDashboardProps) {
    const [foremanStep, setForemanStep] = useState<'ATTENDANCE' | 'WORK_LOGS'>('ATTENDANCE');

    return (
        <div className="screen" style={{ maxWidth: '900px' }}>
            <h1 className="screen-title" style={{ fontSize: '2.5rem', marginBottom: '20px' }}>
                Панель керування зміною
            </h1>

            {/* Переключатель вкладок */}
            <div className="role-grid battery-grid" style={{ marginBottom: '30px' }}>
                <button
                    className={`role-square ${foremanStep === 'ATTENDANCE' ? 'role-solder' : 'inactive-square'}`}
                    onClick={() => setForemanStep('ATTENDANCE')}
                    style={{ height: '80px', fontSize: '1.5rem', borderRadius: '20px' }}
                >
                    1. Явка співробітників
                </button>
                <button
                    className={`role-square ${foremanStep === 'WORK_LOGS' ? 'role-welder' : 'inactive-square'}`}
                    onClick={() => setForemanStep('WORK_LOGS')}
                    style={{ height: '80px', fontSize: '1.5rem', borderRadius: '20px' }}
                >
                    2. Виробіток за день
                </button>
            </div>

            {/* Контентная часть */}
            <div style={{ width: '100%', minHeight: '300px', background: '#18181b', borderRadius: '20px', border: '1px solid #27272a', display: 'flex', alignItems: 'center', justifyContent: 'center', marginBottom: '30px' }}>
                <span style={{ color: '#71717a', fontSize: '1.5rem' }}>
                    {foremanStep === 'ATTENDANCE'
                        ? `Тут буде список з ${workersList.length} робітників з тумблерами присутності`
                        : `Тут буде форма додавання логів для ${activeOrders.length} активних замовлень`}
                </span>
            </div>

            <button className="btn-secondary" onClick={onLogout}>
                Завершити роботу (Вихід)
            </button>
        </div>
    );
}