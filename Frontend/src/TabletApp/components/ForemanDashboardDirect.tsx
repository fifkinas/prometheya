import { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import ForemanDashboard from '@/TabletApp/components/ForemanDashboard';

export default function ForemanDashboardDirect() {
    const navigate = useNavigate();
    const [foremanCode, setForemanCode] = useState<string | null>(null);

    useEffect(() => {
        fetch(`/api/v1/foreman/check-session?t=${Date.now()}`, { credentials: 'include', cache: 'no-store' })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'success' && (data.role === 'sub_admin' || data.role === 'super_admin')) {
                    setForemanCode(data.worker_id);
                } else {
                    if (data.detail && data.detail.includes("Telegram")) {
                        const openBot = window.confirm(
                            "🔒 Безпека: Прив'яжіть Telegram.\n\nЩоб увійти в Панель Керівника, необхідно підключити Telegram-бота для двофакторної автентифікації та сповіщень. Перейдіть до бота та натисніть /start"
                        );
                        if (openBot) {
                            window.location.href = "https://t.me/prometeya_auth_Bot";
                            return;
                        }
                    } else {
                        // 🔥 Тепер показуємо справжню причину з бекенду (наприклад: "Недійсний токен")
                        alert(`У доступі відмовлено: ${data.detail || 'Недостатньо прав.'}`);
                    }
                    navigate('/');
                }
            })
            .catch(() => {
                alert("Помилка зв'язку з сервером.");
                navigate('/');
            });
    }, [navigate]);

    if (!foremanCode) return <div className="screen"><h1 className="screen-title">Завантаження...</h1></div>;

    return (
        <ForemanDashboard
            foremanCode={foremanCode}
            workersList={[]}
            activeOrders={[]}
            onLogout={() => navigate(-1)}
        />
    );
}