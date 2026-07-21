import { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import ForemanDashboard from '@/TabletApp/components/ForemanDashboard';

export default function ForemanDashboardDirect() {
    const navigate = useNavigate();
    const [foremanCode, setForemanCode] = useState<string | null>(null);

    useEffect(() => {
        fetch('/api/v1/foreman/check-session', { credentials: 'include' })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'success' && (data.role === 'sub_admin' || data.role === 'super_admin')) {
                    setForemanCode(data.worker_id);
                } else {
                    // Якщо немає Telegram-прив'язки, даємо пряме посилання на бота
                    if (data.detail && data.detail.includes("Telegram")) {
                        const openBot = window.confirm(
                            "⛔ У доступі відмовлено: Ваш профіль не прив'язаний до Telegram.\n\nБажаєте відкрити Telegram-бота для швидкої прив'язки?"
                        );
                        if (openBot) {
                            window.location.href = "https://t.me/prometeya_auth_Bot";
                            return;
                        }
                    } else {
                        alert('⛔ У доступі відмовлено: Недостатньо прав.');
                    }
                    navigate('/');
                }
            })
            .catch(() => {
                alert("Помилка з'єднання з сервером.");
                navigate('/');
            });
    }, [navigate]);

    if (!foremanCode) return <div className="screen"><h1 className="screen-title">Перевірка доступу...</h1></div>;

    return (
        <ForemanDashboard
            foremanCode={foremanCode}
            workersList={[]}
            activeOrders={[]}
            onLogout={() => navigate(-1)}
        />
    );
}