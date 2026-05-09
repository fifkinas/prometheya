import { useState, useEffect } from 'react';

interface AdminDashboardProps {
    workerName: string;
    onPrintClick: () => void;
}

export function AdminDashboard({ workerName, onPrintClick }: AdminDashboardProps) {
    const [leaderboard, setLeaderboard] = useState<any[]>([]);
    const [search, setSearch] = useState('');

    useEffect(() => {
        fetch('/api/v1/admin/leaderboard', { headers: { 'admin-code': '021' } }) // Твой код
            .then(res => res.json())
            .then(data => { if (data.status === 'success') setLeaderboard(data.data); });
    }, []);

    const filtered = leaderboard.filter(w =>
        w.full_name.toLowerCase().includes(search.toLowerCase()) || w.unique_code.includes(search)
    );

    return (
        <div className="dashboard-view admin-mode">
            <div className="dashboard-header">
                <p className="welcome-subtext">Панель керування</p>
                <h1 className="worker-name">{workerName}</h1>
                <div className="admin-badge">SUPER ADMIN</div>
            </div>

            <div className="admin-controls">
                <input
                    className="mobile-input search-input"
                    placeholder="Пошук співробітника..."
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                />
            </div>

            <div className="leaderboard-container">
                <div className="table-header">
                    <span>Співробітник</span>
                    <span>Сьогодні</span>
                </div>
                {filtered.map(w => (
                    <div className="worker-row" key={w.unique_code}>
                        <div className="worker-info">
                            <span className="w-name">{w.full_name}</span>
                            <span className="w-code">ID: {w.unique_code}</span>
                        </div>
                        <span className="w-total">{w.today_total}</span>
                    </div>
                ))}
            </div>

            <button className="print-now-btn admin-btn" onClick={onPrintClick}>
                НОВА ПЕЧАТЬ
            </button>
        </div>
    );
}