import { useState, useEffect, useCallback, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import { directorApi } from '@/api/director.api';
import type { ShiftLiveStatus, DirectorAnalytics, LiveAttendanceRow } from '@/api/director.api';
import { usePersistentState } from '@/hooks/usePersistentState';
import './DirectorDashboard.scss';

const ROLE_PRIORITY: Record<string, number> = {
    'Директор': 1, 'Керівник': 2, 'Керівник зміни': 3, 'Бригадир': 4,
    'Груп лідер': 5, 'Продукт інженер': 6, 'Індастріал інженер': 7,
    'Старший пайщик': 8, 'Старший сварщик': 9, 'Пайщик': 10,
    'Сварщик': 11, 'Оператор позиції комплектування': 12, 'Препаратор': 13,
    'Фідер': 14, 'Упаковщик': 15, 'Різноробочий': 16, 'Стажер': 17, 'Студент': 18
};

const SPECIALIZATIONS = [
    { value: '', label: '-- Без спеціальності --' },
    { value: 'handyman', label: 'Різноробочий' },
    { value: 'solderer', label: 'Пайщик' },
    { value: 'welder', label: 'Сварщик' },
    { value: 'packer', label: 'Упаковщик' },
    { value: 'preparator', label: 'Препаратор' },
    { value: 'feeder', label: 'Фідер' },
    { value: 'assembler', label: 'Оператор позиції комплектування' },
    { value: 'student', label: 'Студент' },
    { value: 'trainee', label: 'Стажер' },
    { value: 'director', label: 'Директор' },
    { value: 'sub_admin', label: 'Бригадир' }
];

const StatusBadge = ({ status }: { status: string }) => {
    switch (status) {
        case 'closed':
        case 'exported': return <span className="badge success">✅ Здано</span>;
        case 'draft': return <span className="badge warning">✍️ Чернетка</span>;
        default: return <span className="badge neutral">⏳ Не починав</span>;
    }
};

export default function DirectorDashboard() {
    const navigate = useNavigate();
    const [adminCode, setAdminCode] = useState<string | null>(null);
    const [isCheckingAuth, setIsCheckingAuth] = useState(true);

    const [liveShifts, setLiveShifts] = useState<ShiftLiveStatus[]>([]);
    const [analytics, setAnalytics] = useState<DirectorAnalytics | null>(null);
    const [liveAttendance, setLiveAttendance] = useState<LiveAttendanceRow[]>([]);

    // 🔥 Стейт для Управления Персоналом
    const [workers, setWorkers] = useState<any[]>([]);

    const [isLoading, setIsLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);

    const [attDate, setAttDate] = useState<string>(new Date().toISOString().split('T')[0]);
    const [searchQuery, setSearchQuery] = useState('');
    const [selectedSpec, setSelectedSpec] = useState<string>('');

    const [showSalaryModal, setShowSalaryModal] = useState(false);
    const [salaryStart, setSalaryStart] = useState<string>('');
    const [salaryEnd, setSalaryEnd] = useState<string>('');
    const [isDownloading, setIsDownloading] = useState(false);

    const [rateHigh, setRateHigh] = usePersistentState<number>('director_rate_high', 180);
    const [rateLow, setRateLow] = usePersistentState<number>('director_rate_low', 150);
    const [editRates, setEditRates] = useState(false);
    const [tempRateHigh, setTempRateHigh] = useState(rateHigh);
    const [tempRateLow, setTempRateLow] = useState(rateLow);

    useEffect(() => {
        fetch(`/api/v1/auth/check?t=${Date.now()}`, { credentials: 'include', cache: 'no-store' })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'success' && data.role === 'super_admin') {
                    setAdminCode(data.worker_id);
                } else {
                    alert('⛔ У доступі відмовлено. Тільки для Директора.');
                    navigate('/');
                }
            })
            .catch(() => navigate('/'))
            .finally(() => setIsCheckingAuth(false));
    }, [navigate]);

    const loadData = useCallback(async () => {
        if (!adminCode) return;
        try {
            const [shiftsRes, analyticsRes, attRes, workersRes] = await Promise.all([
                directorApi.getLiveShifts(adminCode),
                directorApi.getAnalytics(adminCode),
                fetch(`/api/v1/director/shifts/live-attendance?date=${attDate}`, { headers: { 'admin-code': adminCode } }).then(r => r.json()),
                fetch(`/api/v1/admin/leaderboard`, { headers: { 'admin-code': adminCode } }).then(r => r.json())
            ]);

            if (shiftsRes.status === 'success') setLiveShifts(shiftsRes.data);
            if (analyticsRes.status === 'success') setAnalytics(analyticsRes);
            if (attRes.status === 'success') setLiveAttendance(attRes.data);
            if (workersRes.status === 'success') setWorkers(workersRes.data);
            setError(null);
        } catch (e) {
            setError("Втрачено зв'язок із сервером.");
        } finally {
            setIsLoading(false);
        }
    }, [adminCode, attDate]);

    useEffect(() => {
        if (adminCode) {
            setIsLoading(true);
            loadData();
            const interval = setInterval(loadData, 15000);
            return () => clearInterval(interval);
        }
    }, [adminCode, loadData]);

    const handleLogout = async () => {
        if (window.confirm("🚪 Вийти з профілю Директора?")) {
            await fetch('/api/v1/auth/logout', { method: 'POST', credentials: 'include' });
            window.location.href = '/';
        }
    };

    const downloadSalaryReport = async () => {
        if (!salaryStart || !salaryEnd) return alert("Оберіть початкову та кінцеву дати!");
        setIsDownloading(true);
        try {
            const res = await fetch(`/api/v1/director/export/salary?start_date=${salaryStart}&end_date=${salaryEnd}&rate_high=${rateHigh}&rate_low=${rateLow}`, {
                headers: { 'admin-code': adminCode! }
            });
            if (!res.ok) throw new Error("Немає закритих змін за цей період");

            const blob = await res.blob();
            const url = window.URL.createObjectURL(blob);
            const link = document.createElement('a');
            link.href = url;
            link.download = `Зарплати_${salaryStart}_до_${salaryEnd}.xlsx`;
            document.body.appendChild(link);
            link.click();
            link.remove();
            setShowSalaryModal(false);
        } catch (e: any) {
            alert(e.message);
        } finally {
            setIsDownloading(false);
        }
    };

    const saveRates = () => {
        setRateHigh(tempRateHigh);
        setRateLow(tempRateLow);
        setEditRates(false);
    };

    // 🔥 Видалення Працівника
    const handleDeleteWorker = async (id: number, name: string) => {
        if (!window.confirm(`⚠️ ВИ ВПЕВНЕНІ? Ви назавжди видалите працівника ${name} та ВСІ його звіти!`)) return;
        try {
            const res = await fetch(`/api/v1/admin/worker/${id}`, { method: 'DELETE', headers: { 'admin-code': adminCode! } });
            if (res.ok) {
                setWorkers(prev => prev.filter(w => w.id !== id));
                alert('Працівника видалено!');
            } else alert('Помилка видалення!');
        } catch (e) { alert('Помилка сервера'); }
    };

    // 🔥 Зміна Спеціальності
    const handleSpecChange = async (id: number, newSpec: string) => {
        setWorkers(prev => prev.map(w => w.id === id ? { ...w, specialization: newSpec } : w));
        try {
            await fetch(`/api/v1/admin/worker/${id}/specialization`, {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json', 'admin-code': adminCode! },
                body: JSON.stringify({ specialization: newSpec, hourly_rate: 0, rate_solder: 0, rate_weld: 0, rate_assemble: 0 })
            });
        } catch (e) { console.error(e); }
    };

    const filteredAttendance = useMemo(() => {
        const filtered = liveAttendance.filter(w => {
            const matchName = w.worker_name.toLowerCase().includes(searchQuery.toLowerCase());
            const matchSpec = selectedSpec === '' || w.specialization === selectedSpec;
            return matchName && matchSpec;
        });
        return filtered.sort((a, b) => {
            const priorityA = ROLE_PRIORITY[a.specialization] || 99;
            const priorityB = ROLE_PRIORITY[b.specialization] || 99;
            if (priorityA !== priorityB) return priorityA - priorityB;
            return a.worker_name.localeCompare(b.worker_name);
        });
    }, [liveAttendance, searchQuery, selectedSpec]);

    const presentCounts = useMemo(() => {
        const counts: Record<string, number> = {};
        liveAttendance.forEach(w => {
            if (w.marks.some(m => m.is_present)) counts[w.specialization] = (counts[w.specialization] || 0) + 1;
        });
        return Object.entries(counts).sort(([specA], [specB]) => (ROLE_PRIORITY[specA] || 99) - (ROLE_PRIORITY[specB] || 99));
    }, [liveAttendance]);

    const uniqueSpecs = useMemo(() => Array.from(new Set(liveAttendance.map(w => w.specialization))), [liveAttendance]);

    if (isCheckingAuth || isLoading) return <div className="full-screen-loader"><div className="loader-spinner">⏳</div></div>;

    return (
        <div className="director-container">
            {showSalaryModal && (
                <div style={{ position: 'fixed', top: 0, left: 0, width: '100%', height: '100%', background: 'rgba(0,0,0,0.85)', backdropFilter: 'blur(5px)', zIndex: 9999, display: 'flex', justifyContent: 'center', alignItems: 'center' }}>
                    <div className="print-modal-content" style={{ background: '#18181b', padding: '30px', borderRadius: '20px', border: '2px solid #10b981', width: '90%', maxWidth: '400px', textAlign: 'center' }}>
                        <div style={{ fontSize: '3rem', marginBottom: '10px' }}>💰</div>
                        <h2 style={{ color: '#fff', marginTop: 0, textTransform: 'uppercase' }}>Розрахунок ЗП</h2>
                        <p style={{ color: '#a1a1aa', marginBottom: '25px', fontSize: '0.9rem' }}>Використовуються поточні глобальні ставки ({rateHigh}₴ / {rateLow}₴)</p>

                        <div style={{ display: 'flex', flexDirection: 'column', gap: '15px', marginBottom: '25px' }}>
                            <div style={{ textAlign: 'left' }}>
                                <label style={{ color: '#a1a1aa', fontSize: '0.9rem', fontWeight: 'bold' }}>ПОЧАТКОВА ДАТА:</label>
                                <input type="date" className="kiosk-input" style={{ width: '100%', fontSize: '1.2rem', padding: '12px' }} value={salaryStart} onChange={e => setSalaryStart(e.target.value)} />
                            </div>
                            <div style={{ textAlign: 'left' }}>
                                <label style={{ color: '#a1a1aa', fontSize: '0.9rem', fontWeight: 'bold' }}>КІНЦЕВА ДАТА:</label>
                                <input type="date" className="kiosk-input" style={{ width: '100%', fontSize: '1.2rem', padding: '12px' }} value={salaryEnd} onChange={e => setSalaryEnd(e.target.value)} />
                            </div>
                        </div>
                        <button onClick={downloadSalaryReport} disabled={isDownloading} className="print-confirm-btn" style={{ background: '#10b981', color: '#fff' }}>
                            {isDownloading ? 'ФОРМУВАННЯ...' : 'ЗАВАНТАЖИТИ EXCEL'}
                        </button>
                        <button onClick={() => setShowSalaryModal(false)} className="cancel-btn">Скасувати</button>
                    </div>
                </div>
            )}

            <header className="director-header">
                <div className="title-block">
                    <h1>КОМАНДНИЙ ЦЕНТР ДИРЕКТОРА</h1>
                </div>
                <div style={{ display: 'flex', gap: '15px', flexWrap: 'wrap' }}>
                    <button className="nav-btn" style={{ background: 'linear-gradient(135deg, #10b981 0%, #059669 100%)', color: '#fff', border: 'none', boxShadow: '0 5px 15px rgba(16,185,129,0.3)' }} onClick={() => setShowSalaryModal(true)}>
                        💰 Калькулятор ЗП
                    </button>
                    <button className="nav-btn" onClick={handleLogout}>🚪 Вийти з профілю</button>
                </div>
            </header>

            {error && <div style={{ color: '#ef4444', textAlign: 'center', marginBottom: '20px' }}>⚠️ {error}</div>}

            <section className="metrics-grid">
                <div className="metric-card"><span className="metric-title">Надруковано сьогодні</span><h2 className="metric-value today">{analytics?.global_trends.today || 0} <span>шт.</span></h2></div>
                <div className="metric-card"><span className="metric-title">За останні 3 дні</span><h2 className="metric-value days3">{analytics?.global_trends.last_3_days || 0} <span>шт.</span></h2></div>
                <div className="metric-card"><span className="metric-title">За тиждень (7 днів)</span><h2 className="metric-value days7">{analytics?.global_trends.last_7_days || 0} <span>шт.</span></h2></div>
            </section>

            <section className="content-grid">
                <div className="panel">
                    <h2 className="panel-title"><span>📋</span> Статуси бригадирів</h2>
                    <div className="shift-list">
                        {liveShifts.map((shift) => (
                            <div key={shift.foreman_id} className="list-item">
                                <div className="item-info">
                                    <div className="name">{shift.foreman_name}</div>
                                    <div className="subtext">{shift.submitted_at !== '-' ? `Здано о ${shift.submitted_at}` : 'Не здано'}</div>
                                </div>
                                <div className="item-actions">
                                    <StatusBadge status={shift.status} />
                                    {shift.shift_id && <button className="action-btn" onClick={() => navigate(`/read-only-shift/${shift.shift_id}`)}>👁️ Перегляд</button>}
                                </div>
                            </div>
                        ))}
                    </div>
                </div>

                <div className="panel">
                    <h2 className="panel-title"><span>🖨️</span> Матриця друку (Сьогодні)</h2>
                    <div className="matrix-list">
                        {analytics?.print_matrix && analytics.print_matrix.length > 0 ? analytics.print_matrix.map((item, idx) => (
                            <div key={idx} className="matrix-card">
                                <div className="matrix-header"><span className="author">👤 {item.author}</span><span className="total">{item.total_by_author} шт.</span></div>
                                <div className="matrix-details">
                                    {item.printed_for.map((t, i) => <div key={i} className="target-row"><span>↳ для {t.target}</span><span className="amount">{t.amount} шт.</span></div>)}
                                </div>
                            </div>
                        )) : <div style={{ textAlign: 'center', color: '#71717a' }}>Пусто</div>}
                    </div>
                </div>

                <div className="panel" style={{ gridColumn: '1 / -1' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '25px', flexWrap: 'wrap', gap: '15px', borderBottom: '2px solid #27272a', paddingBottom: '20px' }}>
                        <h2 className="panel-title" style={{ margin: 0, border: 'none', padding: 0 }}><span>👥</span> Явка та Розбіжності</h2>

                        <div style={{ display: 'flex', gap: '15px', flexWrap: 'wrap', alignItems: 'center' }}>
                            <div style={{ display: 'flex', flexDirection: 'column' }}>
                                <span style={{ fontSize: '0.8rem', color: '#a1a1aa', fontWeight: 'bold' }}>ДАТА:</span>
                                <input type="date" value={attDate} onChange={e => setAttDate(e.target.value)} className="kiosk-input" style={{ fontSize: '1rem', padding: '10px 15px', width: 'auto', background: '#27272a', color: '#fff', border: '1px solid #3f3f46' }} />
                            </div>

                            <div style={{ display: 'flex', flexDirection: 'column' }}>
                                <span style={{ fontSize: '0.8rem', color: '#a1a1aa', fontWeight: 'bold' }}>ГРУПА:</span>
                                <select value={selectedSpec} onChange={e => setSelectedSpec(e.target.value)} className="kiosk-input" style={{ fontSize: '1rem', padding: '10px 15px', width: 'auto', background: '#27272a', color: '#fff', border: '1px solid #3f3f46' }}>
                                    <option value="">Всі спеціальності</option>
                                    {uniqueSpecs.map(s => <option key={s} value={s}>{s}</option>)}
                                </select>
                            </div>

                            <div style={{ display: 'flex', flexDirection: 'column' }}>
                                <span style={{ fontSize: '0.8rem', color: '#a1a1aa', fontWeight: 'bold' }}>ПОШУК:</span>
                                <input type="text" placeholder="Ім'я..." value={searchQuery} onChange={e => setSearchQuery(e.target.value)} className="kiosk-input" style={{ fontSize: '1rem', padding: '10px 15px', width: '200px', background: '#27272a', color: '#fff', border: '1px solid #3f3f46' }} />
                            </div>
                        </div>
                    </div>

                    {filteredAttendance.length === 0 ? (
                        <div style={{ textAlign: 'center', color: '#71717a', padding: '40px', fontSize: '1.2rem' }}>Дані за {attDate} відсутні.</div>
                    ) : (
                        <>
                            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(350px, 1fr))', gap: '20px', marginBottom: '30px' }}>
                                {filteredAttendance.map((worker, idx) => (
                                    <div key={idx} style={{ background: '#09090b', border: `1px solid ${worker.has_conflict ? '#ef4444' : '#27272a'}`, borderRadius: '16px', padding: '20px', boxShadow: worker.has_conflict ? '0 0 15px rgba(239, 68, 68, 0.15)' : 'none' }}>
                                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: '15px' }}>
                                            <div>
                                                <div style={{ fontSize: '1.2rem', fontWeight: '900', color: '#fff' }}>{worker.worker_name}</div>
                                                <div style={{ color: '#eab308', fontSize: '0.9rem', fontWeight: 'bold', marginTop: '4px' }}>{worker.specialization}</div>
                                            </div>
                                            {worker.has_conflict && <span className="badge" style={{ background: '#ef4444', color: '#fff', fontSize: '0.8rem' }}>⚠️ КОНФЛІКТ</span>}
                                        </div>
                                        <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                                            {worker.marks.map((mark, mIdx) => (
                                                <div key={mIdx} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', background: '#18181b', padding: '12px 15px', borderRadius: '12px', borderLeft: `4px solid ${mark.is_present ? '#10b981' : '#ef4444'}` }}>
                                                    <div><span style={{ color: '#a1a1aa', fontSize: '0.85rem' }}>Бригадир:</span><br/><span style={{ color: '#fff', fontWeight: '600' }}>{mark.foreman}</span></div>
                                                    <div style={{ textAlign: 'right', fontWeight: '900', fontSize: '1.1rem', color: mark.is_present ? '#10b981' : '#ef4444' }}>
                                                        {mark.is_present ? `Є (${mark.hours}г ${mark.minutes}хв)` : 'ВІДСУТНІЙ'}
                                                    </div>
                                                </div>
                                            ))}
                                        </div>
                                    </div>
                                ))}
                            </div>

                            <div style={{ background: '#18181b', padding: '25px', borderRadius: '16px', border: '1px solid #3f3f46' }}>
                                <h3 style={{ margin: '0 0 15px 0', color: '#fff', textTransform: 'uppercase', fontSize: '1.2rem' }}>📊 Підсумок за {attDate} (Присутні):</h3>
                                <div style={{ display: 'flex', flexWrap: 'wrap', gap: '15px' }}>
                                    {presentCounts.map(([spec, count]) => (
                                        <div key={spec} style={{ background: '#09090b', padding: '10px 20px', borderRadius: '12px', border: '1px solid #27272a', display: 'flex', gap: '10px', alignItems: 'center' }}>
                                            <span style={{ color: '#a1a1aa', fontWeight: 'bold' }}>{spec}:</span>
                                            <span style={{ color: '#10b981', fontSize: '1.3rem', fontWeight: '900' }}>{count}</span>
                                        </div>
                                    ))}
                                    {presentCounts.length === 0 && <span style={{ color: '#71717a' }}>Жодного працівника не відмічено.</span>}
                                </div>
                            </div>
                        </>
                    )}
                </div>

                {/* 🔥 НОВИЙ БЛОК: ГЛОБАЛЬНІ СТАВКИ */}
                <div className="panel" style={{ gridColumn: '1 / -1', background: 'linear-gradient(to right, #18181b, #09090b)' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '20px' }}>
                        <h2 className="panel-title" style={{ margin: 0, border: 'none', padding: 0 }}><span>💳</span> Глобальні Ставки (ЗП)</h2>
                        {!editRates ? (
                            <button className="action-btn" style={{ background: '#3f3f46' }} onClick={() => setEditRates(true)}>✏️ Редагувати</button>
                        ) : (
                            <div style={{ display: 'flex', gap: '10px' }}>
                                <button className="action-btn" style={{ background: '#10b981' }} onClick={saveRates}>✅ Зберегти</button>
                                <button className="action-btn" style={{ background: '#ef4444' }} onClick={() => { setEditRates(false); setTempRateHigh(rateHigh); setTempRateLow(rateLow); }}>❌ Скасувати</button>
                            </div>
                        )}
                    </div>

                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))', gap: '20px' }}>
                        {/* Картка Пайщик/Сварщик */}
                        <div style={{ background: '#18181b', padding: '20px', borderRadius: '16px', border: '1px solid #eab308' }}>
                            <div style={{ color: '#eab308', fontWeight: 'bold', textTransform: 'uppercase', marginBottom: '15px' }}>Пайщики та Сварщики</div>
                            <div style={{ display: 'flex', alignItems: 'center', gap: '10px', marginBottom: '15px' }}>
                                <span style={{ fontSize: '2rem', fontWeight: '900' }}>
                                    {editRates ? <input type="number" className="kiosk-input" style={{ width: '100px', fontSize: '2rem', padding: '5px' }} value={tempRateHigh} onChange={e => setTempRateHigh(Number(e.target.value))} /> : rateHigh}
                                </span>
                                <span style={{ color: '#a1a1aa' }}>грн / год</span>
                            </div>
                            <div style={{ display: 'flex', flexDirection: 'column', gap: '5px', fontSize: '0.9rem', color: '#a1a1aa' }}>
                                <div>За 1 день (9 год): <span style={{ color: '#fff', fontWeight: 'bold' }}>{rateHigh * 9} ₴</span></div>
                                <div>За тиждень (5 дн): <span style={{ color: '#fff', fontWeight: 'bold' }}>{rateHigh * 9 * 5} ₴</span></div>
                                <div>За місяць (20 дн): <span style={{ color: '#fff', fontWeight: 'bold' }}>{rateHigh * 9 * 20} ₴</span></div>
                            </div>
                        </div>

                        {/* Картка Інші */}
                        <div style={{ background: '#18181b', padding: '20px', borderRadius: '16px', border: '1px solid #3b82f6' }}>
                            <div style={{ color: '#3b82f6', fontWeight: 'bold', textTransform: 'uppercase', marginBottom: '15px' }}>Інші спеціальності</div>
                            <div style={{ display: 'flex', alignItems: 'center', gap: '10px', marginBottom: '15px' }}>
                                <span style={{ fontSize: '2rem', fontWeight: '900' }}>
                                    {editRates ? <input type="number" className="kiosk-input" style={{ width: '100px', fontSize: '2rem', padding: '5px' }} value={tempRateLow} onChange={e => setTempRateLow(Number(e.target.value))} /> : rateLow}
                                </span>
                                <span style={{ color: '#a1a1aa' }}>грн / год</span>
                            </div>
                            <div style={{ display: 'flex', flexDirection: 'column', gap: '5px', fontSize: '0.9rem', color: '#a1a1aa' }}>
                                <div>За 1 день (9 год): <span style={{ color: '#fff', fontWeight: 'bold' }}>{rateLow * 9} ₴</span></div>
                                <div>За тиждень (5 дн): <span style={{ color: '#fff', fontWeight: 'bold' }}>{rateLow * 9 * 5} ₴</span></div>
                                <div>За місяць (20 дн): <span style={{ color: '#fff', fontWeight: 'bold' }}>{rateLow * 9 * 20} ₴</span></div>
                            </div>
                        </div>
                    </div>
                </div>

                {/* 🔥 НОВИЙ БЛОК: УПРАВЛІННЯ ПЕРСОНАЛОМ */}
                <div className="panel" style={{ gridColumn: '1 / -1' }}>
                    <h2 className="panel-title"><span>👥</span> Управління персоналом</h2>
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))', gap: '15px' }}>
                        {workers.map(w => (
                            <div key={w.id} style={{ background: '#09090b', padding: '15px', borderRadius: '12px', border: '1px solid #27272a', display: 'flex', flexDirection: 'column', gap: '10px' }}>
                                <div style={{ fontWeight: '900', fontSize: '1.1rem', textTransform: 'uppercase' }}>{w.full_name}</div>
                                <div style={{ color: '#a1a1aa', fontSize: '0.9rem', fontWeight: 'bold' }}>ID: {w.unique_code}</div>

                                <select
                                    className="kiosk-input"
                                    style={{ width: '100%', fontSize: '1rem', padding: '10px', background: '#18181b', color: '#fff', border: '1px solid #3f3f46', outline: 'none' }}
                                    value={w.specialization || ''}
                                    onChange={(e) => handleSpecChange(w.id, e.target.value)}
                                >
                                    {SPECIALIZATIONS.map(s => <option key={s.value} value={s.value}>{s.label}</option>)}
                                </select>

                                <button
                                    className="action-btn"
                                    style={{ background: '#ef4444', marginTop: '10px', width: '100%', padding: '12px' }}
                                    onClick={() => handleDeleteWorker(w.id, w.full_name)}
                                >
                                    🗑️ Видалити назавжди
                                </button>
                            </div>
                        ))}
                    </div>
                </div>

            </section>
        </div>
    );
}