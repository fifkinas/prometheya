import { useState, useEffect } from 'react';

interface WorkerStats {
    unique_code: string;
    full_name: string;
    today_total: number;
}

interface AdminDashboardProps {
    workerName: string;
    workerNumber: string; // <-- ДОБАВИЛИ: Код для авторизации
    role: string;         // <-- ДОБАВИЛИ: Чтобы отличать sub_admin от super_admin
    onPrintClick: (targetCode?: string) => void;
}

export function AdminDashboard({ workerName, workerNumber, role, onPrintClick }: AdminDashboardProps) {
    const [leaderboard, setLeaderboard] = useState<WorkerStats[]>([]);
    const [search, setSearch] = useState('');
    const [isLoading, setIsLoading] = useState(true);

    useEffect(() => {
        // ИСПРАВЛЕНО: Строго передаем твой код в заголовке, как того требует security.py!
        fetch('/api/v1/admin/leaderboard', {
            headers: { 'admin-code': workerNumber }
        })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'success') setLeaderboard(data.data);
            })
            .catch(err => console.error("Помилка завантаження:", err))
            .finally(() => setIsLoading(false));
    }, [workerNumber]);

    const filtered = leaderboard.filter(w => {
        const safeSearch = search.trim().toLowerCase();

        if (!safeSearch) return true;

        const safeName = String(w.full_name || '').toLowerCase();
        const safeCode = String(w.unique_code || '').toLowerCase();

        return safeName.includes(safeSearch) || safeCode.includes(safeSearch);
    });

    return (
        <div className="dashboard-view admin-mode">
            <div className="dashboard-header">
                <p className="welcome-subtext">Панель керування</p>
                <h1 className="worker-name">{workerName}</h1>

                {/* ИСПРАВЛЕНО: У sub_admin выводится его личный код! */}
                <div className="code-badge admin-badge">
                    {role === 'sub_admin' ? `SUB ADMIN (ID: ${workerNumber})` : 'SUPER ADMIN'}
                </div>
            </div>

            <div className="admin-controls">
                <input
                    className="mobile-input search-input"
                    placeholder="Пошук (ім'я або ID)..."
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                />
            </div>

            <div className="leaderboard-container">
                <div className="table-header">
                    <span>Співробітник</span>
                    <span>Сьогодні</span>
                </div>

                {isLoading ? (
                    <div className="loading-text">Завантаження даних...</div>
                ) : filtered.length > 0 ? (
                    filtered.map(w => (
                        <div
                            className="worker-row"
                            key={w.unique_code}
                            onClick={() => onPrintClick(w.unique_code)}
                        >
                            <div className="worker-info">
                                <span className="w-name">{w.full_name}</span>
                                <span className="w-code">ID: {w.unique_code}</span>
                            </div>
                            <span className="w-total">{w.today_total} шт.</span>
                        </div>
                    ))
                ) : (
                    <div className="loading-text">Співробітників не знайдено</div>
                )}
            </div>

            <button className="print-now-btn admin-btn" onClick={() => onPrintClick()}>
                ДРУКУВАТИ ДЛЯ СЕБЕ
            </button>
        </div>
    );
}