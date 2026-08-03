import { useState, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import { BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid } from 'recharts';
import WorkerDossierModal from './WorkerDossierModal';
import { ROLE_PRIORITY, normalizeRoleKey, getRoleLabel, shortenName, formatTime } from './director.utils';

interface MainTabProps {
    data: { liveShifts: any[]; analytics: any; liveAttendance: any[]; workers: any[]; phasesData: any[]; };
    adminCode: string; loadData: () => void; attDate: string; setAttDate: (date: string) => void;
    rateHigh: number; setRateHigh: (rate: number) => void; rateLow: number; setRateLow: (rate: number) => void;
}

const ABSENCE_FILTERS = [
    { id: 'sick', label: 'Лікарняний', color: '#60a5fa' },
    { id: 'vacation', label: 'Відпустка', color: '#10b981' },
    { id: 'personal', label: 'Відгул', color: '#eab308' },
    { id: 'truancy', label: 'Прогул', color: '#ef4444' }
];

export default function MainTab({ data, adminCode, loadData, attDate, setAttDate, rateHigh, setRateHigh, rateLow, setRateLow }: MainTabProps) {
    const navigate = useNavigate();
    const { liveShifts, analytics, liveAttendance, workers, phasesData } = data;

    const [searchQuery, setSearchQuery] = useState('');
    const [selectedSpec, setSelectedSpec] = useState<string>('');
    const [onlyWithPersonalRate] = useState(false);
    const [activeAbsenceFilter, setActiveAbsenceFilter] = useState<string | null>(null);

    const [selectedWorker, setSelectedWorker] = useState<any>(null);
    const [broadcastText, setBroadcastText] = useState('');
    const [isBroadcasting, setIsBroadcasting] = useState(false);
    const [editRates, setEditRates] = useState(false);
    const [tempRateHigh, setTempRateHigh] = useState(rateHigh);
    const [tempRateLow, setTempRateLow] = useState(rateLow);

    const hiddenWorkers = useMemo(() => workers.filter((w: any) => w.is_hidden), [workers]);
    const visibleLiveShifts = useMemo(() => liveShifts.filter((s: any) => !hiddenWorkers.some((hw: any) => hw.id === s.foreman_id)), [liveShifts, hiddenWorkers]);

    const filteredActiveWorkers = useMemo(() => {
        let res = workers.filter((w: any) => !w.is_hidden);

        if (searchQuery) res = res.filter((w: any) => w.full_name.toLowerCase().includes(searchQuery.toLowerCase()) || String(w.unique_code).includes(searchQuery));
        if (selectedSpec) res = res.filter((w: any) => normalizeRoleKey(w.specialization) === selectedSpec);
        if (onlyWithPersonalRate) res = res.filter((w: any) => w.hourly_rate > 0 || w.rate_solder > 0 || w.rate_weld > 0 || w.rate_assemble > 0);

        if (activeAbsenceFilter) {
            res = res.filter((w: any) => {
                const record = liveAttendance.find((la: any) => la.worker_name === w.full_name);
                if (!record || record.marks.length === 0) return false;
                const latestMark = record.marks[0];
                if (latestMark.is_present) return false;

                // 🔥 Якщо причина null, вважаємо це прогулом
                const actualReason = latestMark.absence_reason || 'truancy';
                return actualReason === activeAbsenceFilter;
            });
        }

        const conflictMap = new Map(liveAttendance.map((la: any) => [la.worker_name, la.has_conflict]));

        // 🔥 Хелпер: чи відмічена людина хоча б одним бригадиром?
        const isMarked = (workerName: string) => {
            const record = liveAttendance.find((la: any) => la.worker_name === workerName);
            return record && record.marks && record.marks.length > 0;
        };

        return res.sort((a: any, b: any) => {
            // 1. Конфлікти завжди на самому верху
            const conflictA = conflictMap.get(a.full_name) ? 1 : 0;
            const conflictB = conflictMap.get(b.full_name) ? 1 : 0;
            if (conflictA !== conflictB) return conflictB - conflictA;

            // 2. 🔥 ФІКС СОРТУВАННЯ: Відмічені (1) йдуть вище, ніж "Не починав" (0)
            const markedA = isMarked(a.full_name) ? 1 : 0;
            const markedB = isMarked(b.full_name) ? 1 : 0;
            if (markedA !== markedB) return markedB - markedA;

            // 3. Тільки після цього сортуємо за пріоритетом посади
            return (ROLE_PRIORITY[normalizeRoleKey(a.specialization)] || 99) - (ROLE_PRIORITY[normalizeRoleKey(b.specialization)] || 99);
        });
    }, [workers, searchQuery, selectedSpec, onlyWithPersonalRate, activeAbsenceFilter, liveAttendance]);

    const uniqueSpecsRaw = useMemo(() => Array.from(new Set(workers.map((w: any) => normalizeRoleKey(w.specialization)).filter(Boolean))), [workers]);

    const getAttendanceStatus = (workerName: string) => {
        const record = liveAttendance.find((la: any) => la.worker_name === workerName);
        if (!record || record.marks.length === 0) return { badge: <span className="badge neutral">НЕ ПОЧИНАВ</span>, marker: null };

        const mark = record.marks[0];
        const displayHours = mark.live_hours !== undefined ? mark.live_hours : mark.hours;
        const displayMinutes = mark.live_minutes !== undefined ? mark.live_minutes : mark.minutes;
        const isStandard = mark.hours >= 9;

        if (!mark.is_present) {
            // 🔥 ФІКС "ВІДСУТНІЙ": Якщо причина порожня (null), автоматично ставимо "Прогул"
            const reasonKey = mark.absence_reason || 'truancy';
            const reasonData = ABSENCE_FILTERS.find(f => f.id === reasonKey);

            let labelText = reasonData ? reasonData.label : 'Прогул';
            if (labelText.includes('сві')) labelText = 'Відгул';

            return {
                badge: <span className="badge" style={{ background: `${reasonData?.color}15`, color: reasonData?.color, border: `1px solid ${reasonData?.color}40` }}>{labelText}</span>,
                marker: mark.foreman
            };
        }

        return { badge: <span className={`badge ${isStandard ? 'success' : 'warning'}`}>{formatTime(displayHours, displayMinutes)}</span>, marker: mark.foreman };
    };

    const handleBroadcast = async (target: 'telegram' | 'audio') => {
        if (!broadcastText.trim()) return alert('Текст не може бути порожнім!');
        if (!window.confirm("Увага: це почує весь цех! Відправляємо?")) return;
        setIsBroadcasting(true);
        try {
            const res = await fetch('/api/v1/director/broadcast', { method: 'POST', headers: { 'Content-Type': 'application/json', 'admin-code': adminCode }, body: JSON.stringify({ text: broadcastText, target }) });
            if (res.ok) { alert(`Відправлено!`); setBroadcastText(''); } else alert(`Помилка`);
        } catch (e) { alert("Збій мережі"); } finally { setIsBroadcasting(false); }
    };

    return (
        <div style={{ animation: 'fadeIn 0.3s ease' }}>
            {selectedWorker && <WorkerDossierModal worker={selectedWorker} onClose={() => setSelectedWorker(null)} adminCode={adminCode} loadData={loadData} liveAttendance={liveAttendance} liveShifts={liveShifts} />}

            <section className="metrics-grid">
                <div className="metric-card"><span className="metric-title">Друк сьогодні</span><h2 className="metric-value today">{analytics?.global_trends.today || 0}<span>шт.</span></h2></div>
                <div className="metric-card"><span className="metric-title">За останні 3 дні</span><h2 className="metric-value days3">{analytics?.global_trends.last_3_days || 0}<span>шт.</span></h2></div>
                <div className="metric-card"><span className="metric-title">За тиждень (7 дн)</span><h2 className="metric-value days7">{analytics?.global_trends.last_7_days || 0}<span>шт.</span></h2></div>
            </section>

            <div className="panel" style={{ marginBottom: '20px', minWidth: 0, overflow: 'hidden' }}>
                <h2 className="panel-title" style={{ color: '#eab308' }}>📈 Динаміка виробництва по фазах (Сьогодні)</h2>
                <div style={{ width: '100%', height: 260, marginTop: '15px', minWidth: 0 }}>
                    <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={phasesData}>
                            <CartesianGrid strokeDasharray="3 3" stroke="#27272a" vertical={false} />
                            <XAxis dataKey="name" stroke="#a1a1aa" fontSize={12} tickLine={false} axisLine={false} />
                            <YAxis stroke="#a1a1aa" fontSize={12} tickLine={false} axisLine={false} />
                            <Tooltip contentStyle={{ backgroundColor: '#18181b', borderColor: '#3f3f46', borderRadius: '10px', color: '#fff' }} itemStyle={{ color: '#eab308', fontWeight: 'bold' }} cursor={{fill: '#27272a'}} />
                            <Bar dataKey="Кількість" fill="#eab308" radius={[8, 8, 0, 0]} maxBarSize={60} />
                        </BarChart>
                    </ResponsiveContainer>
                </div>
            </div>

            <div className="dense-grid">
                <div className="panel">
                    <h2 className="panel-title">📋 Статуси Бригадирів</h2>
                    <div className="shift-list">
                        {visibleLiveShifts.map((shift: any) => (
                            <div key={shift.foreman_id} className="dense-item">
                                <div><div className="name">{shortenName(shift.foreman_name)}</div><div className="subtext">{shift.submitted_at !== '-' ? `Оновлено: ${shift.submitted_at}` : 'Оновлень немає'}</div></div>
                                <div>{shift.status === 'closed' || shift.status === 'exported' ? <span className="badge success">✅ ЗБЕРЕЖЕНО</span> : shift.status === 'draft' ? <span className="badge warning">✍️ ВІДКРИТО</span> : <span className="badge neutral">🔴 НЕ ПОЧИНАВ</span>}
                                    {shift.shift_id && shift.status !== 'not_started' && <button className="action-btn" style={{marginLeft: '10px', padding: '6px 12px'}} onClick={() => navigate(`/read-only-shift/${shift.shift_id}`)}>👁</button>}</div>
                            </div>
                        ))}
                    </div>
                </div>

                <div className="panel">
                    <h2 className="panel-title">🖨 Матриця Друку (Сьогодні)</h2>
                    <div className="matrix-list">
                        {analytics?.print_matrix && analytics.print_matrix.length > 0 ? analytics.print_matrix.map((item: any, idx: number) => (
                            <div key={idx} style={{ background: '#121214', padding: '14px 18px', borderRadius: '12px', border: '1px solid #27272a' }}>
                                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '10px', borderBottom: '1px solid #1f1f22', paddingBottom: '10px' }}>
                                    <span style={{ fontWeight: '900', color: '#3b82f6', textTransform: 'uppercase', fontSize: '1.05rem' }}>{shortenName(item.author)}</span>
                                    <span style={{ color: '#eab308', fontWeight: '900', fontSize: '1.2rem' }}>{item.total_by_author} <span style={{fontSize: '0.8rem', color: '#71717a'}}>шт.</span></span>
                                </div>
                                <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                                    {item.printed_for.map((t: any, i: number) => (
                                        <div key={i} style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.9rem', color: '#a1a1aa', paddingLeft: '12px', borderLeft: '2px solid #3f3f46' }}>
                                            <span>↳ для {shortenName(t.target)}</span>
                                            <span style={{ color: '#fff', fontWeight: 'bold' }}>{t.amount}</span>
                                        </div>
                                    ))}
                                </div>
                            </div>
                        )) : <div style={{ textAlign: 'center', color: '#71717a', padding: '20px' }}>Друків сьогодні не було</div>}
                    </div>
                </div>
            </div>

            <div className="panel">
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '20px', flexWrap: 'wrap', gap: '15px', borderBottom: '1px solid #27272a', paddingBottom: '15px' }}>
                    <h2 className="panel-title" style={{ margin: 0, border: 'none', padding: 0 }}>👥 Персонал та Явка</h2>

                    <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap', alignItems: 'center' }}>
                        <input type="date" value={attDate} onChange={e => setAttDate(e.target.value)} style={{ padding: '10px 14px', borderRadius: '8px', background: '#09090b', color: '#fff', border: '1px solid #3f3f46', outline: 'none' }} />
                        <select value={selectedSpec} onChange={e => setSelectedSpec(e.target.value)} style={{ padding: '10px 14px', borderRadius: '8px', background: '#09090b', color: '#fff', border: '1px solid #3f3f46', outline: 'none' }}>
                            <option value="">Всі посади</option>{uniqueSpecsRaw.map((s: any) => <option key={s} value={s}>{getRoleLabel(s)}</option>)}
                        </select>
                        <input type="text" placeholder="Пошук (Ім'я, ID)..." value={searchQuery} onChange={e => setSearchQuery(e.target.value)} style={{ padding: '10px 14px', borderRadius: '8px', background: '#09090b', color: '#fff', border: '1px solid #3f3f46', outline: 'none' }} />
                    </div>
                </div>

                <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', width: '100%', marginBottom: '20px', padding: '12px', background: '#121214', borderRadius: '12px', border: '1px dashed #3f3f46' }}>
                    <button onClick={() => setActiveAbsenceFilter(null)} style={{ background: activeAbsenceFilter === null ? '#3f3f46' : 'transparent', color: '#fff', border: '1px solid #3f3f46', padding: '8px 16px', borderRadius: '8px', fontWeight: 'bold', cursor: 'pointer', fontSize: '0.85rem', transition: '0.2s' }}>Всі відсутні</button>
                    {ABSENCE_FILTERS.map((f) => (
                        <button key={f.id} onClick={() => setActiveAbsenceFilter(f.id)} style={{ background: activeAbsenceFilter === f.id ? `${f.color}20` : 'transparent', color: activeAbsenceFilter === f.id ? f.color : '#a1a1aa', border: `1px solid ${activeAbsenceFilter === f.id ? f.color : '#3f3f46'}`, padding: '8px 16px', borderRadius: '8px', fontWeight: 'bold', cursor: 'pointer', transition: '0.2s', fontSize: '0.85rem' }}>{f.label}</button>
                    ))}
                </div>

                <div className="workers-grid">
                    {filteredActiveWorkers.length === 0 ? (
                        <div style={{ color: '#a1a1aa', textAlign: 'center', width: '100%', padding: '30px' }}>Співробітників не знайдено.</div>
                    ) : (
                        filteredActiveWorkers.map((w: any) => {
                            const { badge, marker } = getAttendanceStatus(w.full_name);
                            const record = liveAttendance.find((la: any) => la.worker_name === w.full_name);
                            const hasConflict = record?.has_conflict || false;

                            return (
                                /* 🔥 НОВА СТРУКТУРА КАРТКИ (Повітряна і читабельна) */
                                <div
                                    key={w.id}
                                    className="worker-card"
                                    onClick={() => setSelectedWorker(w)}
                                    style={{
                                        borderColor: hasConflict ? '#ef4444' : '#27272a',
                                        backgroundColor: hasConflict ? 'rgba(239, 68, 68, 0.1)' : '#121214',
                                        boxShadow: hasConflict ? '0 0 15px rgba(239, 68, 68, 0.3)' : 'none',
                                    }}
                                >
                                    <div className="w-header">
                                        <div className="w-name">
                                            {w.full_name}
                                            {hasConflict && <span style={{ display: 'block', color: '#ef4444', fontSize: '0.7rem', marginTop: '6px', fontWeight: '900', animation: 'pulse-glow 2s infinite' }}>⚠️ КОНФЛІКТ ДАНИХ</span>}
                                        </div>
                                        <div style={{ flexShrink: 0 }}>{badge}</div>
                                    </div>
                                    <div className="w-bottom">
                                        <span className="w-spec">{getRoleLabel(w.specialization)}</span>
                                        <span className="w-marker" style={{visibility: marker ? 'visible' : 'hidden'}}>Відмітив: <span style={{color: '#fff', fontWeight: 'bold'}}>{marker ? shortenName(marker) : 'Ніхто'}</span></span>
                                    </div>
                                </div>
                            )
                        })
                    )}
                </div>
            </div>

            <div className="panel" style={{ marginTop: '20px' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '15px' }}>
                    <h2 className="panel-title" style={{ margin: 0, border: 'none', padding: 0 }}>💰 Ставки Зарплати</h2>
                    {!editRates ? <button className="action-btn" style={{ background: '#3f3f46' }} onClick={() => setEditRates(true)}>Змінити</button> : (
                        <div style={{ display: 'flex', gap: '10px' }}>
                            <button className="action-btn" style={{ background: '#10b981' }} onClick={() => { setRateHigh(tempRateHigh); setRateLow(tempRateLow); setEditRates(false); }}>Зберегти</button>
                            <button className="action-btn" style={{ background: '#ef4444' }} onClick={() => { setEditRates(false); setTempRateHigh(rateHigh); setTempRateLow(rateLow); }}>Скасувати</button>
                        </div>
                    )}
                </div>
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '15px' }}>
                    <div style={{ background: '#09090b', padding: '20px', borderRadius: '12px', border: '1px solid #eab308' }}>
                        <div style={{ color: '#eab308', fontWeight: 'bold', fontSize: '0.9rem', marginBottom: '10px' }}>Висока ставка (Пайка/Сварка)</div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}><span style={{ fontSize: '1.8rem', fontWeight: '900', color: '#fff' }}>{editRates ? <input type="number" style={{ width: '90px', fontSize: '1.4rem', background: 'transparent', color: '#fff', border: '1px solid #eab308', borderRadius: '8px', textAlign: 'center', outline: 'none' }} value={tempRateHigh} onChange={e => setTempRateHigh(Number(e.target.value))} /> : rateHigh}</span><span style={{ color: '#a1a1aa', fontWeight: 'bold' }}>грн/год</span></div>
                    </div>
                    <div style={{ background: '#09090b', padding: '20px', borderRadius: '12px', border: '1px solid #3b82f6' }}>
                        <div style={{ color: '#3b82f6', fontWeight: 'bold', fontSize: '0.9rem', marginBottom: '10px' }}>Низька ставка (Інші)</div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}><span style={{ fontSize: '1.8rem', fontWeight: '900', color: '#fff' }}>{editRates ? <input type="number" style={{ width: '90px', fontSize: '1.4rem', background: 'transparent', color: '#fff', border: '1px solid #3b82f6', borderRadius: '8px', textAlign: 'center', outline: 'none' }} value={tempRateLow} onChange={e => setTempRateLow(Number(e.target.value))} /> : rateLow}</span><span style={{ color: '#a1a1aa', fontWeight: 'bold' }}>грн/год</span></div>
                    </div>
                </div>
            </div>

            <div className="panel" style={{ marginTop: '20px', borderColor: '#3f3f46', background: '#121214' }}>
                <h2 className="panel-title" style={{ color: '#a1a1aa', borderBottomColor: '#27272a', fontSize: '1rem', margin: '0 0 15px 0', paddingBottom: '10px' }}>📢 Гучномовець цеху / Telegram-розсилка</h2>
                <div style={{ display: 'flex', gap: '15px', flexWrap: 'wrap', alignItems: 'center' }}>
                    <textarea style={{ flex: '1 1 300px', height: '45px', padding: '12px 15px', borderRadius: '10px', background: '#09090b', color: '#fff', border: '1px solid #3f3f46', fontSize: '1rem', resize: 'none', outline: 'none', boxSizing: 'border-box' }} placeholder="Введіть текст оголошення..." value={broadcastText} onChange={e => setBroadcastText(e.target.value)} disabled={isBroadcasting} />
                    <div style={{ display: 'flex', gap: '10px', flex: '1 1 auto' }}>
                        <button className="action-btn" style={{ flex: 1, background: '#3b82f6', padding: '12px' }} onClick={() => handleBroadcast('telegram')} disabled={isBroadcasting}>📨 В TELEGRAM</button>
                        <button className="action-btn" style={{ flex: 1, background: '#8b5cf6', padding: '12px' }} onClick={() => handleBroadcast('audio')} disabled={isBroadcasting}>🔊 НА КОЛОНКИ</button>
                    </div>
                </div>
            </div>
        </div>
    );
}