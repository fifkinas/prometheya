import { useState, useEffect } from 'react';

interface WorkerStats {
    unique_code: string;
    full_name: string;
    today_total: number;
}

interface AdminDashboardProps {
    workerName: string;
    workerNumber: string;
    role: string;
    onPrintClick: (targetCode?: string) => void;
}

export function AdminDashboard({ workerName, workerNumber, role, onPrintClick }: AdminDashboardProps) {
    const [leaderboard, setLeaderboard] = useState<WorkerStats[]>([]);
    const [search, setSearch] = useState('');
    const [isLoading, setIsLoading] = useState(true);
    const [reportDate, setReportDate] = useState<string>(new Date().toISOString().split('T')[0]);
    const [isDownloading, setIsDownloading] = useState<boolean>(false);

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

    const downloadExcelReport = async () => {
        setIsDownloading(true);
        try {
            const res = await fetch(`/api/v1/admin/export/daily_shift?target_date=${reportDate}`, {
                headers: { 'admin-code': workerNumber }
            });

            if (res.status === 403) {
                alert('У вас немає прав для завантаження фінансових звітів!');
                setIsDownloading(false);
                return;
            }

            if (!res.ok) {
                alert('Закритих змін за обрану дату не знайдено!');
                setIsDownloading(false);
                return;
            }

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

    // 🔥 SENIOR-ПІДХІД ДО ЛОГАУТУ (Безпечне видалення куки через сервер)
    const handleLogout = async () => {
        const confirmLogout = window.confirm("Ви впевнені, що хочете вийти з профілю?");
        if (!confirmLogout) return;

        try {
            await fetch('/api/v1/auth/logout', {
                method: 'POST',
                credentials: 'include'
            });
        } catch (e) {
            console.error("Помилка при виході:", e);
        } finally {
            // Жорстке перезавантаження сторінки для очищення стейту React
            window.location.href = '/';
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

            {/* ПОШУК І СПИСОК ПРАЦІВНИКІВ ЗВЕРХУ */}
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

            {/* КНОПКА ДРУКУ ДЛЯ СЕБЕ */}
            <button
                className="print-now-btn admin-btn"
                style={{ position: 'relative', transform: 'none', bottom: 'auto', left: 'auto', width: '100%', marginBottom: '30px' }}
                onClick={() => onPrintClick()}
            >
                ДРУКУВАТИ ДЛЯ СЕБЕ
            </button>

            {/* 🔥 АНАЛІТИКА ЛИШЕ ДЛЯ СУПЕРАДМІНА В ЧОРНО-ЖОВТОМУ СТИЛІ */}
            {role === 'super_admin' && (
                <div style={{ background: '#18181b', padding: '30px 20px', borderRadius: '24px', border: '2px solid #eab308', width: '100%', boxSizing: 'border-box', boxShadow: '0 15px 30px rgba(234, 179, 8, 0.1)', marginBottom: '30px' }}>
                    <h2 style={{ fontSize: '1.4rem', color: '#eab308', marginBottom: '10px', marginTop: 0, textTransform: 'uppercase', fontWeight: '900', letterSpacing: '1px', textAlign: 'center' }}>
                        📊 Глобальна Аналітика
                    </h2>
                    <p style={{ color: '#a1a1aa', fontSize: '1rem', marginBottom: '25px', textAlign: 'center' }}>
                        Вивантаження зведеного звіту у форматі Excel.
                    </p>
                    <div style={{ display: 'flex', gap: '15px', flexDirection: 'column' }}>
                        <input
                            type="date"
                            value={reportDate}
                            onChange={(e) => setReportDate(e.target.value)}
                            style={{ width: '100%', padding: '18px', borderRadius: '12px', border: '1px solid #3f3f46', background: '#09090b', color: '#fff', fontSize: '1.2rem', outline: 'none', boxSizing: 'border-box', textAlign: 'center' }}
                        />
                        <button
                            onClick={downloadExcelReport}
                            disabled={isDownloading}
                            style={{ width: '100%', padding: '20px', borderRadius: '12px', background: isDownloading ? '#3f3f46' : '#eab308', color: isDownloading ? '#a1a1aa' : '#000', border: 'none', fontSize: '1.2rem', fontWeight: '900', cursor: isDownloading ? 'not-allowed' : 'pointer', transition: 'all 0.2s', textTransform: 'uppercase' }}
                        >
                            {isDownloading ? '⏳ ФОРМУВАННЯ...' : 'ЗАВАНТАЖИТИ EXCEL'}
                        </button>
                    </div>
                </div>
            )}

            {/* 🔥 КНОПКА "ВИЙТИ З ПРОФІЛЮ" В САМОМУ НИЗУ */}
            <button
                onClick={handleLogout}
                style={{
                    width: '100%',
                    padding: '16px',
                    borderRadius: '16px',
                    background: 'transparent',
                    color: '#ef4444',
                    border: '2px solid #ef4444',
                    fontSize: '1.2rem',
                    fontWeight: '900',
                    cursor: 'pointer',
                    transition: 'all 0.2s',
                    textTransform: 'uppercase',
                    letterSpacing: '1px',
                    marginBottom: '20px'
                }}
                onMouseOver={(e) => {
                    e.currentTarget.style.background = 'rgba(239, 68, 68, 0.1)';
                }}
                onMouseOut={(e) => {
                    e.currentTarget.style.background = 'transparent';
                }}
            >
                🚪 Вийти з профілю
            </button>
        </div>
    );
}