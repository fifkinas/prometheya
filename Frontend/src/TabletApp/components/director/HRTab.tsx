import { useMemo } from 'react';
import { shortenName, REASON_LABELS } from './director.utils';

interface HRTabProps {
    data: any;
}

export default function HRTab({ data }: HRTabProps) {
    const { liveAttendance, workers } = data;

    // Фільтруємо тих, хто сьогодні відсутній
    const absentees = useMemo(() => {
        const result: any[] = [];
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
        return result;
    }, [liveAttendance, workers]);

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
    const getReasonStyles = (reason: string) => {
        switch(reason) {
            case 'sick': return { color: '#60a5fa', bg: 'rgba(96, 165, 250, 0.1)', border: 'rgba(96, 165, 250, 0.3)' }; // Синій
            case 'vacation': return { color: '#10b981', bg: 'rgba(16, 185, 129, 0.1)', border: 'rgba(16, 185, 129, 0.3)' }; // Зелений
            case 'personal': return { color: '#eab308', bg: 'rgba(234, 179, 8, 0.1)', border: 'rgba(234, 179, 8, 0.3)' }; // Жовтий
            case 'truancy': return { color: '#ef4444', bg: 'rgba(239, 68, 68, 0.1)', border: 'rgba(239, 68, 68, 0.3)' }; // Червоний
            default: return { color: '#a1a1aa', bg: 'rgba(161, 161, 170, 0.1)', border: 'rgba(161, 161, 170, 0.3)' }; // Сірий
        }
    };

    return (
        <div style={{ animation: 'fadeIn 0.3s ease', display: 'flex', flexDirection: 'column', gap: '25px' }}>

            {/* 📊 СТАТИСТИКА */}
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: '15px' }}>
                <div style={{ background: '#18181b', border: '1px solid #27272a', borderRadius: '16px', padding: '20px', display: 'flex', flexDirection: 'column', alignItems: 'center', boxShadow: '0 5px 15px rgba(0,0,0,0.2)' }}>
                    <span style={{ color: '#71717a', fontSize: '0.85rem', fontWeight: '900', textTransform: 'uppercase', letterSpacing: '1px', marginBottom: '10px' }}>Всього</span>
                    <span style={{ fontSize: '3rem', fontWeight: '900', color: '#fff', lineHeight: 1 }}>{stats.total}</span>
                </div>
                <div style={{ background: 'rgba(96, 165, 250, 0.05)', border: '1px solid rgba(96, 165, 250, 0.2)', borderRadius: '16px', padding: '20px', display: 'flex', flexDirection: 'column', alignItems: 'center', boxShadow: '0 5px 15px rgba(0,0,0,0.1)' }}>
                    <span style={{ color: '#60a5fa', fontSize: '0.85rem', fontWeight: '900', textTransform: 'uppercase', letterSpacing: '1px', marginBottom: '10px' }}>Лікарняні</span>
                    <span style={{ fontSize: '3rem', fontWeight: '900', color: '#60a5fa', lineHeight: 1 }}>{stats.sick}</span>
                </div>
                <div style={{ background: 'rgba(16, 185, 129, 0.05)', border: '1px solid rgba(16, 185, 129, 0.2)', borderRadius: '16px', padding: '20px', display: 'flex', flexDirection: 'column', alignItems: 'center', boxShadow: '0 5px 15px rgba(0,0,0,0.1)' }}>
                    <span style={{ color: '#10b981', fontSize: '0.85rem', fontWeight: '900', textTransform: 'uppercase', letterSpacing: '1px', marginBottom: '10px' }}>Відпустки</span>
                    <span style={{ fontSize: '3rem', fontWeight: '900', color: '#10b981', lineHeight: 1 }}>{stats.vacation}</span>
                </div>
                <div style={{ background: 'rgba(234, 179, 8, 0.05)', border: '1px solid rgba(234, 179, 8, 0.2)', borderRadius: '16px', padding: '20px', display: 'flex', flexDirection: 'column', alignItems: 'center', boxShadow: '0 5px 15px rgba(0,0,0,0.1)' }}>
                    <span style={{ color: '#eab308', fontSize: '0.85rem', fontWeight: '900', textTransform: 'uppercase', letterSpacing: '1px', marginBottom: '10px' }}>Свій рахунок</span>
                    <span style={{ fontSize: '3rem', fontWeight: '900', color: '#eab308', lineHeight: 1 }}>{stats.personal}</span>
                </div>
                <div style={{ background: 'rgba(239, 68, 68, 0.05)', border: '1px solid rgba(239, 68, 68, 0.2)', borderRadius: '16px', padding: '20px', display: 'flex', flexDirection: 'column', alignItems: 'center', boxShadow: '0 5px 15px rgba(0,0,0,0.1)' }}>
                    <span style={{ color: '#ef4444', fontSize: '0.85rem', fontWeight: '900', textTransform: 'uppercase', letterSpacing: '1px', marginBottom: '10px' }}>Прогули</span>
                    <span style={{ fontSize: '3rem', fontWeight: '900', color: '#ef4444', lineHeight: 1 }}>{stats.truancy}</span>
                </div>
            </div>

            {/* 📋 СПИСОК ВІДСУТНІХ */}
            <div className="panel" style={{ padding: '30px' }}>
                <h2 className="panel-title" style={{ fontSize: '1.4rem', borderBottom: '1px solid #27272a', paddingBottom: '15px', marginBottom: '25px' }}>📅 Календар відсутностей (Сьогодні)</h2>

                {absentees.length === 0 ? (
                    <div style={{ textAlign: 'center', padding: '40px', border: '2px dashed #27272a', borderRadius: '20px' }}>
                        <span style={{ fontSize: '4rem', display: 'block', marginBottom: '15px' }}>👍</span>
                        <p style={{ color: '#a1a1aa', fontSize: '1.2rem', fontWeight: 'bold' }}>Сьогодні всі на зміні!</p>
                    </div>
                ) : (
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(300px, 1fr))', gap: '20px' }}>
                        {absentees.map((person) => {
                            const styles = getReasonStyles(person.reason);
                            return (
                                <div key={person.id} style={{ background: '#121214', borderRadius: '20px', padding: '20px', border: `1px solid #27272a`, display: 'flex', flexDirection: 'column', gap: '15px', transition: '0.2s' }}>
                                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}>
                                        <div>
                                            <h3 style={{ margin: 0, color: '#fff', fontSize: '1.2rem', fontWeight: '900' }}>{shortenName(person.name)}</h3>
                                            <p style={{ margin: '6px 0 0 0', color: '#71717a', fontSize: '0.85rem', fontWeight: 'bold', textTransform: 'uppercase' }}>Відмітив: {shortenName(person.foreman)}</p>
                                        </div>
                                        <span style={{ background: styles.bg, color: styles.color, padding: '8px 12px', borderRadius: '10px', fontSize: '0.8rem', fontWeight: '900', textTransform: 'uppercase', border: `1px solid ${styles.border}` }}>
                                            {REASON_LABELS[person.reason] || 'Відсутній'}
                                        </span>
                                    </div>
                                    <div style={{ color: '#a1a1aa', fontSize: '0.9rem', fontWeight: 'bold' }}>{person.role}</div>
                                </div>
                            )
                        })}
                    </div>
                )}
            </div>
        </div>
    );
}