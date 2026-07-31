import { useMemo, useState } from 'react';
import { shortenName, getRoleLabel } from './director.utils';

interface HRTabProps {
    data: any;
}

export default function HRTab({ data }: HRTabProps) {
    const { liveAttendance, workers } = data;
    const [searchQuery, setSearchQuery] = useState('');

    // Фільтруємо тих, хто сьогодні відсутній
    const absentees = useMemo(() => {
        let result: any[] = [];
        liveAttendance.forEach((record: any) => {
            if (!record.marks || record.marks.length === 0) return;
            const latestMark = record.marks[0];

            if (!latestMark.is_present) {
                const workerObj = workers.find((w: any) => w.full_name === record.worker_name);
                result.push({
                    id: workerObj?.id || Math.random(),
                    name: record.worker_name,
                    role: workerObj?.specialization || 'Різноробочий',
                    reason: latestMark.absence_reason || 'truancy',
                    foreman: latestMark.foreman
                });
            }
        });

        if (searchQuery) {
            result = result.filter(r => r.name.toLowerCase().includes(searchQuery.toLowerCase()));
        }

        return result;
    }, [liveAttendance, workers, searchQuery]);

    // Рахуємо статистику
    const stats = useMemo(() => {
        return {
            sick: absentees.filter(a => a.reason === 'sick').length,
            vacation: absentees.filter(a => a.reason === 'vacation').length,
            personal: absentees.filter(a => a.reason === 'personal').length,
            truancy: absentees.filter(a => a.reason === 'truancy').length,
            total: absentees.length
        };
    }, [absentees]);

    // Кольорова палітра під загальний темний стиль додатку
    const getReasonBadge = (reason: string) => {
        switch (reason) {
            case 'sick': return <span className="badge" style={{background: 'rgba(96, 165, 250, 0.15)', color: '#60a5fa', border: '1px solid #60a5fa'}}>Лікарняний</span>;
            case 'vacation': return <span className="badge success">Відпустка</span>;
            case 'personal': return <span className="badge warning">Відгул</span>;
            case 'truancy': return <span className="badge error">Прогул</span>;
            default: return <span className="badge error">Невідомо</span>;
        }
    };

    return (
        <div style={{ animation: 'fadeIn 0.3s ease', display: 'flex', flexDirection: 'column', gap: '20px', minWidth: 0 }}>

            {/* 📊 СТАТИСТИКА */}
            <div className="metrics-grid">
                <div className="metric-card" style={{ flexDirection: 'column', alignItems: 'center' }}>
                    <span className="metric-title">Всього</span>
                    <h2 className="metric-value">{stats.total}</h2>
                </div>
                <div className="metric-card" style={{ flexDirection: 'column', alignItems: 'center' }}>
                    <span className="metric-title" style={{color: '#60a5fa'}}>Лікарняні</span>
                    <h2 className="metric-value" style={{color: '#60a5fa'}}>{stats.sick}</h2>
                </div>
                <div className="metric-card" style={{ flexDirection: 'column', alignItems: 'center' }}>
                    <span className="metric-title" style={{color: '#10b981'}}>Відпустки</span>
                    <h2 className="metric-value" style={{color: '#10b981'}}>{stats.vacation}</h2>
                </div>
                <div className="metric-card" style={{ flexDirection: 'column', alignItems: 'center' }}>
                    <span className="metric-title" style={{color: '#eab308'}}>Свій рахунок</span>
                    <h2 className="metric-value" style={{color: '#eab308'}}>{stats.personal}</h2>
                </div>
                <div className="metric-card" style={{ flexDirection: 'column', alignItems: 'center' }}>
                    <span className="metric-title" style={{color: '#ef4444'}}>Прогули</span>
                    <h2 className="metric-value" style={{color: '#ef4444'}}>{stats.truancy}</h2>
                </div>
            </div>

            {/* 📋 СПИСОК ВІДСУТНІХ (Використовує глобальні стилі workers-grid) */}
            <div className="panel" style={{ minWidth: 0 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '20px', flexWrap: 'wrap', gap: '15px' }}>
                    <h2 className="panel-title" style={{ margin: 0, border: 'none', padding: 0 }}>📅 Календар відсутностей (Сьогодні)</h2>
                    <input
                        type="text"
                        placeholder="🔍 Пошук..."
                        className="modal-input"
                        style={{ width: '100%', maxWidth: '300px' }}
                        value={searchQuery}
                        onChange={e => setSearchQuery(e.target.value)}
                    />
                </div>

                <div className="workers-grid">
                    {absentees.length === 0 ? (
                        <div style={{ color: '#71717a', textAlign: 'center', width: '100%', padding: '20px', gridColumn: '1 / -1' }}>
                            Сьогодні відсутніх немає. Усі на заводі! 🎉
                        </div>
                    ) : (
                        absentees.map((person) => (
                            <div key={person.id} className="worker-card" style={{ cursor: 'default' }}>
                                <div className="w-header">
                                    <div className="w-name">{person.name}</div>
                                    <div style={{ flexShrink: 0 }}>{getReasonBadge(person.reason)}</div>
                                </div>
                                <div className="w-bottom">
                                    <div className="w-spec-wrapper">
                                        <span className="w-spec">{getRoleLabel(person.role)}</span>
                                        <span className="w-marker">Відмітив: <span style={{color: '#fff'}}>{shortenName(person.foreman)}</span></span>
                                    </div>
                                </div>
                            </div>
                        ))
                    )}
                </div>
            </div>
        </div>
    );
}