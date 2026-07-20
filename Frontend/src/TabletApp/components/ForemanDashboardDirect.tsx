import { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import ForemanDashboard from '@/TabletApp/components/ForemanDashboard';

export default function ForemanDashboardDirect() {
    const navigate = useNavigate();
    const [foremanCode, setForemanCode] = useState<string | null>(null);

    useEffect(() => {
        // Оскільки на телефоні ми вже авторизовані, просто перевіряємо сесію
        fetch('/api/v1/foreman/check-session', { credentials: 'include' })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'success' && (data.role === 'sub_admin' || data.role === 'super_admin')) {
                    setForemanCode(data.worker_id);
                } else {
                    // Якщо доступу немає - кидаємо назад
                    navigate('/');
                }
            })
            .catch(() => navigate('/'));
    }, [navigate]);

    if (!foremanCode) return <div className="screen"><h1 className="screen-title">Перевірка доступу...</h1></div>;

    // Відмальовуємо твій готовий дашборд, передаючи порожні списки (він сам їх завантажить з API)
    return (
        <ForemanDashboard
            foremanCode={foremanCode}
            workersList={[]}
            activeOrders={[]}
            onLogout={() => navigate(-1)} // Повертає назад у мобільний профіль
        />
    );
}