import { useState, useEffect } from 'react';

interface WorkerStats {
    unique_code: string;
    full_name: string;
    today_total: number;
}

interface AdminDashboardProps {
    workerName: string;
    workerNumber: string; // Код для авторизации на бэкенде
    role: string;         // Для отображения бэйджа
    onPrintClick: (targetCode?: string) => void;
}

export function AdminDashboard({ workerName, workerNumber, role, onPrintClick }: AdminDashboardProps) {
    // --- Состояния Лидерборда ---
    const [leaderboard, setLeaderboard] = useState<WorkerStats[]>([]);
    const [search, setSearch] = useState('');
    const [isLoading, setIsLoading] = useState(true);

    // --- Состояния Экспорта (НОВОЕ) ---
    const [reportDate, setReportDate] = useState<string>(new Date().toISOString().split('T')[0]);
    const [isDownloading, setIsDownloading] = useState<boolean>(false);

    // Загрузка лидерборда
    useEffect(() => {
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

    // Функция скачивания отчета
    const downloadExcelReport = async () => {
        setIsDownloading(true);
        try {
            // ВАЖНО: Передаем admin-code, чтобы пройти RequirePermission(DOWNLOAD_EXCEL)
            const res = await fetch(`/api/v1/admin/export/daily_shift?target_date=${reportDate}`, {
                headers: { 'admin-code': workerNumber }
            });

            if (res.status === 403) {
                alert('У вас немає прав для завантаження фінансових звітів!');
                setIsDownloading(false);
                return;
            }

            if (!res.ok) {
                alert('Змін за обрану дату не знайдено!');
                setIsDownloading(false);
                return;
            }

            // Магия загрузки бинарного файла в React
            const blob = await res.blob();
            const url = window.URL.createObjectURL(blob);

            const link = document.createElement('a');
            link.href = url;
            link.download = `Звіт_виробництва_${reportDate}.xlsx`;
            document.body.appendChild(link);
            link.click();
            link.remove();

            window.URL.revokeObjectURL(url);
        } catch (error) {
            console.error("Помилка завантаження звіту:", error);
            alert("Помилка з'єднання з сервером");
        } finally {
            setIsDownloading(false);
        }
    };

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

                <div className="code-badge admin-badge">
                    {role === 'sub_admin' ? `SUB ADMIN (ID: ${workerNumber})` : 'SUPER ADMIN'}
                </div>
            </div>

            {/* --- НОВЫЙ БЛОК: АНАЛИТИКА И ЭКСПОРТ --- */}
            <div style={{ background: '#18181b', padding: '20px', borderRadius: '15px', marginBottom: '20px', border: '1px solid #27272a' }}>
                <h2 style={{ fontSize: '1.2rem', color: '#fff', marginBottom: '15px', marginTop: 0 }}>📊 Аналітика зміни (Excel)</h2>
                <div style={{ display: 'flex', gap: '10px' }}>
                    <input
                        type="date"
                        value={reportDate}
                        onChange={(e) => setReportDate(e.target.value)}
                        style={{ flex: 1, padding: '12px', borderRadius: '10px', border: '1px solid #3f3f46', background: '#27272a', color: '#fff', fontSize: '1rem', outline: 'none' }}
                    />
                    <button
                        onClick={downloadExcelReport}
                        disabled={isDownloading}
                        style={{ padding: '0 20px', borderRadius: '10px', background: isDownloading ? '#3f3f46' : '#10b981', color: '#fff', border: 'none', fontSize: '1rem', fontWeight: 'bold', cursor: isDownloading ? 'not-allowed' : 'pointer', transition: 'all 0.2s' }}
                    >
                        {isDownloading ? '⏳...' : 'ЗАВАНТАЖИТИ'}
                    </button>
                </div>
            </div>
            {/* --------------------------------------- */}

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