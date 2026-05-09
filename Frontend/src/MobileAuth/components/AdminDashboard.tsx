import { useState, useEffect } from 'react';

interface WorkerStats {
    unique_code: string;
    full_name: string;
    today_total: number;
}

interface AdminDashboardProps {
    workerName: string;
    // Теперь функция печати умеет принимать код рабочего (необязательный параметр)
    onPrintClick: (targetCode?: string) => void;
}

export function AdminDashboard({ workerName, onPrintClick }: AdminDashboardProps) {
    const [leaderboard, setLeaderboard] = useState<WorkerStats[]>([]);
    const [search, setSearch] = useState('');
    const [isLoading, setIsLoading] = useState(true);

    useEffect(() => {
        // Убрали хардкод '021'. Теперь бэкенд сам узнает тебя по куки-файлу!
        fetch('/api/v1/admin/leaderboard', { credentials: 'include' })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'success') setLeaderboard(data.data);
            })
            .catch(err => console.error("Помилка завантаження:", err))
            .finally(() => setIsLoading(false));
    }, []);

    const filtered = leaderboard.filter(w => {
        // Если значения нет, превращаем его в пустую строку, чтобы .includes не падал
        const safeName = w.full_name ? w.full_name.toLowerCase() : "";
        const safeCode = w.unique_code ? String(w.unique_code).toLowerCase() : "";
        const safeSearch = search.toLowerCase();

        return safeName.includes(safeSearch) || safeCode.includes(safeSearch);
    });

    return (
        <div className="dashboard-view admin-mode">
            <div className="dashboard-header">
                <p className="welcome-subtext">Панель керування</p>
                <h1 className="worker-name">{workerName}</h1>
                <div className="code-badge admin-badge">SUPER ADMIN</div>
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
                            // МАГИЯ: Клик по строке передает код рабочего в модалку!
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

            {/* Кнопка печати для самого себя (без передачи targetCode) */}
            <button className="print-now-btn admin-btn" onClick={() => onPrintClick()}>
                ДРУКУВАТИ ДЛЯ СЕБЕ
            </button>
        </div>
    );
}