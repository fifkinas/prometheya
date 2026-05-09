interface DashboardProps {
    workerName: string;
    workerNumber: string;
    stats: any;
    onPrintClick: () => void;
}

export function Dashboard({ workerName, workerNumber, stats, onPrintClick }: DashboardProps) {
    return (
        <div className="dashboard-view">
            <div className="dashboard-header">
                <p className="welcome-subtext">Особистий кабінет</p>
                <h1 className="worker-name">{workerName}</h1>
                <div className="code-badge">ID: {workerNumber}</div>
            </div>

            <div className="stats-container">
                <div className="stat-card main-stat">
                    <span className="stat-label">Сьогодні надруковано</span>
                    <div className="stat-value-row">
                        <span className="stat-number">{stats?.today || '-'}</span>
                        {stats?.trends?.vs_last_active != null && (
                            <span className={`trend-badge ${stats.trends.vs_last_active > 0 ? 'positive' : 'negative'}`}>
                {stats.trends.vs_last_active > 0 ? '↑' : '↓'} {Math.abs(stats.trends.vs_last_active)}%
              </span>
                        )}
                    </div>
                </div>

                <div className="stats-row">
                    <div className="stat-card">
                        <span className="stat-label">Вчора</span>
                        <span className="stat-number small">{stats?.last_active || '-'}</span>
                    </div>

                    <div className="stat-card">
                        <span className="stat-label">Середнє (тиждень)</span>
                        <div className="stat-value-row">
                            <span className="stat-number small">{stats?.week_avg || '-'}</span>
                            {stats?.trends?.vs_week_avg != null && (
                                <span className={`trend-badge ${stats.trends.vs_week_avg > 0 ? 'positive' : 'negative'}`}>
                  {stats.trends.vs_week_avg > 0 ? '↑' : '↓'} {Math.abs(stats.trends.vs_week_avg)}%
                </span>
                            )}
                        </div>
                    </div>
                </div>
            </div>

            <button className="print-now-btn" onClick={onPrintClick}>
                РОЗДРУКУВАТИ ЗАРАЗ
            </button>
        </div>
    );
}