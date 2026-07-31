import { useState, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import { BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid } from 'recharts';
import WorkerDossierModal from './WorkerDossierModal';
import { ROLE_PRIORITY, normalizeRoleKey, getRoleLabel, shortenName, formatTime } from './director.utils';

// 🔥 BIGTECH FIX: Позбавляємося any на рівні пропсів
interface MainTabProps {
    data: {
        liveShifts: any[];
        analytics: any;
        liveAttendance: any[];
        workers: any[];
        phasesData: any[];
    };
    adminCode: string;
    loadData: () => void;
    attDate: string;
    setAttDate: (date: string) => void;
    rateHigh: number;
    setRateHigh: (rate: number) => void;
    rateLow: number;
    setRateLow: (rate: number) => void;
}

const ABSENCE_FILTERS = [
    { id: 'sick', label: '🏥 Лікарняні', color: '#60a5fa' },
    { id: 'vacation', label: '🌴 Відпустки', color: '#10b981' },
    { id: 'personal', label: '🏠 За свій рахунок', color: '#eab308' },
    { id: 'truancy', label: '🚫 Прогули', color: '#ef4444' }
];

export default function MainTab({ data, adminCode, loadData, attDate, setAttDate, rateHigh, setRateHigh, rateLow, setRateLow }: MainTabProps) {
    const navigate = useNavigate();
    const { liveShifts, analytics, liveAttendance, workers, phasesData } = data;

    const [searchQuery, setSearchQuery] = useState('');
    const [selectedSpec, setSelectedSpec] = useState<string>('');
    const [onlyWithPersonalRate] = useState(false);

    const [showAbsenceReasons, setShowAbsenceReasons] = useState(false);
    const [activeAbsenceFilter, setActiveAbsenceFilter] = useState<string | null>(null);

    const [selectedWorker, setSelectedWorker] = useState<any>(null);
    const [broadcastText, setBroadcastText] = useState('');
    const [isBroadcasting, setIsBroadcasting] = useState(false);

    const [editRates, setEditRates] = useState(false);
    const [tempRateHigh, setTempRateHigh] = useState(rateHigh);
    const [tempRateLow, setTempRateLow] = useState(rateLow);

    // 🔥 СТЕЛС-РЕЖИМ: Відділяємо прихованих працівників
    const hiddenWorkers = useMemo(() => workers.filter((w: any) => w.is_hidden), [workers]);
    const visibleLiveShifts = useMemo(() => liveShifts.filter((s: any) => !hiddenWorkers.some((hw: any) => hw.id === s.foreman_id)), [liveShifts, hiddenWorkers]);

    const filteredActiveWorkers = useMemo(() => {
        let res = workers.filter((w: any) => !w.is_hidden);

        if (searchQuery) res = res.filter((w: any) => w.full_name.toLowerCase().includes(searchQuery.toLowerCase()) || String(w.unique_code).includes(searchQuery));
        if (selectedSpec) res = res.filter((w: any) => normalizeRoleKey(w.specialization) === selectedSpec);
        if (onlyWithPersonalRate) res = res.filter((w: any) => w.hourly_rate > 0 || w.rate_solder > 0 || w.rate_weld > 0 || w.rate_assemble > 0);

        if (showAbsenceReasons) {
            res = res.filter((w: any) => {
                const record = liveAttendance.find((la: any) => la.worker_name === w.full_name);
                if (!record || record.marks.length === 0) return false;
                const latestMark = record.marks[0];

                if (latestMark.is_present) return false;
                if (activeAbsenceFilter) return latestMark.absence_reason === activeAbsenceFilter;
                return true;
            });
        }

        // 🔥 BIGTECH OPTIMIZATION: Map для миттєвого доступу (O(1)) до статусу конфлікту
        const conflictMap = new Map(liveAttendance.map((la: any) => [la.worker_name, la.has_conflict]));

        return res.sort((a: any, b: any) => {
            const conflictA = conflictMap.get(a.full_name) ? 1 : 0;
            const conflictB = conflictMap.get(b.full_name) ? 1 : 0;

            // 1. КОНФЛІКТИ ЗАВЖДИ ЗВЕРХУ
            if (conflictA !== conflictB) return conflictB - conflictA;

            // 2. Потім сортуємо за пріоритетом посади
            return (ROLE_PRIORITY[normalizeRoleKey(a.specialization)] || 99) - (ROLE_PRIORITY[normalizeRoleKey(b.specialization)] || 99);
        });
    }, [workers, searchQuery, selectedSpec, onlyWithPersonalRate, showAbsenceReasons, activeAbsenceFilter, liveAttendance]);

    const uniqueSpecsRaw = useMemo(() => Array.from(new Set(workers.map((w: any) => normalizeRoleKey(w.specialization)).filter(Boolean))), [workers]);

    const getAttendanceStatus = (workerName: string) => {
        const record = liveAttendance.find((la: any) => la.worker_name === workerName);
        if (!record || record.marks.length === 0) return { badge: <span className="badge neutral">⏳ ОЧІКУВАННЯ</span>, marker: null };

        const mark = record.marks[0];
        const displayHours = mark.live_hours !== undefined ? mark.live_hours : mark.hours;
        const displayMinutes = mark.live_minutes !== undefined ? mark.live_minutes : mark.minutes;
        const isStandard = displayHours === 9 && displayMinutes === 0;

        if (!mark.is_present) {
            if (showAbsenceReasons && mark.absence_reason) {
                const reasonData = ABSENCE_FILTERS.find(f => f.id === mark.absence_reason);
                return {
                    badge: <span className="badge" style={{ background: `${reasonData?.color}20`, color: reasonData?.color, border: `1px solid ${reasonData?.color}` }}>{reasonData?.label}</span>,
                    marker: mark.foreman
                };
            }
            return { badge: <span className="badge error">ВІДСУТНІЙ</span>, marker: mark.foreman };
        }

        return { badge: <span className={`badge ${isStandard ? 'success' : 'warning'}`}>{formatTime(displayHours, displayMinutes)}</span>, marker: mark.foreman };
    };

    const handleBroadcast = async (target: 'telegram' | 'audio') => {
        if (!broadcastText.trim()) return alert('Введіть текст!');
        if (!window.confirm("Відправити оповіщення?")) return;
        setIsBroadcasting(true);
        try {
            const res = await fetch('/api/v1/director/broadcast', { method: 'POST', headers: { 'Content-Type': 'application/json', 'admin-code': adminCode }, body: JSON.stringify({ text: broadcastText, target }) });
            if (res.ok) { alert(`✅ Відправлено`); setBroadcastText(''); } else alert(`❌ Помилка відправки`);
        } catch (e) { alert("❌ Помилка мережі"); } finally { setIsBroadcasting(false); }
    };

    return (
        <div style={{ animation: 'fadeIn 0.3s ease' }}>
            {selectedWorker && <WorkerDossierModal worker={selectedWorker} onClose={() => setSelectedWorker(null)} adminCode={adminCode} loadData={loadData} liveAttendance={liveAttendance} liveShifts={liveShifts} />}

            <section className="metrics-grid">
                <div className="metric-card"><span className="metric-title">Друк Сьогодні</span><h2 className="metric-value today">{analytics?.global_trends.today || 0}<span>шт.</span></h2></div>
                <div className="metric-card"><span className="metric-title">За останні 3 дні</span><h2 className="metric-value days3">{analytics?.global_trends.last_3_days || 0}<span>шт.</span></h2></div>
                <div className="metric-card"><span className="metric-title">За Тиждень (7 дн)</span><h2 className="metric-value days7">{analytics?.global_trends.last_7_days || 0}<span>шт.</span></h2></div>
            </section>

            <div className="panel" style={{ marginBottom: '25px' }}>
                <h2 className="panel-title" style={{ color: '#eab308' }}>📈 Динаміка виробництва по фазах (Сьогодні)</h2>
                <div style={{ width: '100%', height: 260, marginTop: '15px' }}>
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
                    <h2 className="panel-title">📋 СТАТУСИ БРИГАДИРІВ</h2>
                    <div className="shift-list">
                        {visibleLiveShifts.map((shift: any) => (
                            <div key={shift.foreman_id} className="dense-item">
                                <div><div className="name">{shortenName(shift.foreman_name)}</div><div className="subtext">{shift.submitted_at !== '-' ? `Оновлено: ${shift.submitted_at}` : 'Оновлень немає'}</div></div>
                                <div>{shift.status === 'closed' || shift.status === 'exported' ? <span className="badge success">✅ Здано</span> : shift.status === 'draft' ? <span className="badge warning">✍️ Відкрито</span> : <span className="badge neutral">🔴 Не починав</span>}
                                    {shift.shift_id && shift.status !== 'not_started' && <button className="action-btn" style={{marginLeft: '10px'}} onClick={() => navigate(`/read-only-shift/${shift.shift_id}`)}>👁️</button>}</div>
                            </div>
                        ))}
                    </div>
                </div>

                <div className="panel">
                    <h2 className="panel-title">🖨️ МАТРИЦЯ ДРУКУ (СЬОГОДНІ)</h2>
                    <div className="matrix-list">
                        {analytics?.print_matrix && analytics.print_matrix.length > 0 ? analytics.print_matrix.map((item: any, idx: number) => (
                            <div key={idx} className="dense-item" style={{flexDirection: 'column', alignItems: 'flex-start'}}>
                                <div style={{display:'flex', justifyContent:'space-between', width:'100%', marginBottom:'8px', borderBottom:'1px solid #18181b', paddingBottom:'5px'}}><span style={{fontWeight:'900', color:'#60a5fa', textTransform: 'uppercase'}}>{shortenName(item.author)}</span><span style={{color:'#eab308', fontWeight:'900'}}>{item.total_by_author} шт.</span></div>
                                <div style={{fontSize:'0.85rem', color:'#a1a1aa', paddingLeft:'10px', borderLeft:'2px solid #27272a', width: '100%', boxSizing: 'border-box'}}>
                                    {item.printed_for.map((t:any, i:number) => <div key={i} style={{display: 'flex', justifyContent: 'space-between', padding: '2px 0'}}><span>↳ для {shortenName(t.target)}</span><span style={{color:'#fff', fontWeight: 'bold'}}>{t.amount}</span></div>)}
                                </div>
                            </div>
                        )) : <div style={{ textAlign: 'center', color: '#71717a', padding: '10px' }}>Дані відсутні</div>}
                    </div>
                </div>
            </div>

            <div className="panel">
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '20px', flexWrap: 'wrap', gap: '15px', borderBottom: '1px solid #27272a', paddingBottom: '15px' }}>
                    <h2 className="panel-title" style={{ margin: 0, border: 'none', padding: 0 }}>👥 ПЕРСОНАЛ ТА ЯВКА</h2>
                    <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap', alignItems: 'center' }}>

                        <div
                            style={{ display: 'flex', alignItems: 'center', gap: '8px', background: showAbsenceReasons ? 'rgba(234, 179, 8, 0.1)' : '#18181b', padding: '8px 16px', borderRadius: '10px', border: `1px solid ${showAbsenceReasons ? '#eab308' : '#3f3f46'}`, cursor: 'pointer', transition: '0.2s' }}
                            onClick={() => { setShowAbsenceReasons(!showAbsenceReasons); setActiveAbsenceFilter(null); }}
                        >
                            <span style={{ fontSize: '1.2rem' }}>{showAbsenceReasons ? '📂' : '📁'}</span>
                            <span style={{ color: showAbsenceReasons ? '#eab308' : '#a1a1aa', fontWeight: 'bold' }}>Деталізація відсутностей</span>
                        </div>

                        <input type="date" value={attDate} onChange={e => setAttDate(e.target.value)} style={{ padding: '8px 12px', borderRadius: '10px', background: '#09090b', color: '#fff', border: '1px solid #3f3f46' }} />
                        <select value={selectedSpec} onChange={e => setSelectedSpec(e.target.value)} style={{ padding: '8px 12px', borderRadius: '10px', background: '#09090b', color: '#fff', border: '1px solid #3f3f46' }}>
                            <option value="">Всі посади</option>{uniqueSpecsRaw.map((s: any) => <option key={s} value={s}>{getRoleLabel(s)}</option>)}
                        </select>
                        <input type="text" placeholder="Пошук (Ім'я, ID)..." value={searchQuery} onChange={e => setSearchQuery(e.target.value)} style={{ padding: '8px 12px', borderRadius: '10px', background: '#09090b', color: '#fff', border: '1px solid #3f3f46' }} />
                    </div>
                </div>

                {showAbsenceReasons && (
                    <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap', width: '100%', marginBottom: '20px', padding: '15px', background: '#121214', borderRadius: '12px', border: '1px dashed #3f3f46' }}>
                        <button onClick={() => setActiveAbsenceFilter(null)} style={{ background: activeAbsenceFilter === null ? '#3f3f46' : 'transparent', color: '#fff', border: '1px solid #3f3f46', padding: '8px 16px', borderRadius: '8px', fontWeight: 'bold', cursor: 'pointer' }}>Всі відсутні</button>
                        {ABSENCE_FILTERS.map((f) => (
                            <button key={f.id} onClick={() => setActiveAbsenceFilter(f.id)} style={{ background: activeAbsenceFilter === f.id ? `${f.color}20` : 'transparent', color: activeAbsenceFilter === f.id ? f.color : '#a1a1aa', border: `1px solid ${activeAbsenceFilter === f.id ? f.color : '#3f3f46'}`, padding: '8px 16px', borderRadius: '8px', fontWeight: 'bold', cursor: 'pointer', transition: '0.2s' }}>{f.label}</button>
                        ))}
                    </div>
                )}

                <div className="workers-grid">
                    {filteredActiveWorkers.length === 0 ? (
                        <div style={{ color: '#a1a1aa', textAlign: 'center', width: '100%', padding: '20px' }}>За цими фільтрами нікого не знайдено.</div>
                    ) : (
                        filteredActiveWorkers.map((w: any) => {
                            const { badge, marker } = getAttendanceStatus(w.full_name);
                            const record = liveAttendance.find((la: any) => la.worker_name === w.full_name);
                            const hasConflict = record?.has_conflict || false;

                            return (
                                <div
                                    key={w.id}
                                    className="worker-card"
                                    onClick={() => setSelectedWorker(w)}
                                    style={{
                                        borderColor: hasConflict ? '#ef4444' : '#27272a',
                                        backgroundColor: hasConflict ? 'rgba(239, 68, 68, 0.1)' : '#09090b',
                                        boxShadow: hasConflict ? '0 0 15px rgba(239, 68, 68, 0.3)' : 'none',
                                    }}
                                >
                                    <div className="w-name">
                                        {shortenName(w.full_name)}
                                        {hasConflict && <span style={{ display: 'block', color: '#ef4444', fontSize: '0.75rem', marginTop: '4px', fontWeight: '900', animation: 'pulse-glow 2s infinite' }}>⚠️ КОНФЛІКТ ДАНИХ</span>}
                                    </div>
                                    <div className="w-bottom">
                                        <div className="w-spec-wrapper"><span className="w-spec">{getRoleLabel(w.specialization)}</span><span className="w-marker" style={{visibility: marker ? 'visible' : 'hidden'}}>Відмітив: {marker ? shortenName(marker) : '—'}</span></div>
                                        <div style={{ flexShrink: 0 }}>{badge}</div>
                                    </div>
                                </div>
                            )
                        })
                    )}
                </div>

                {/* 🔥 СТЕЛС-РЕЖИМ (Видно тільки Директору) */}
                {hiddenWorkers.length > 0 && (
                    <div className="hidden-list-panel mt-10 border-t-2 border-dashed border-gray-800 pt-6">
                        <h2 className="panel-title" style={{ color: '#ef4444', border: 'none' }}>👻 ПРИХОВАНИЙ ПЕРСОНАЛ (СТЕЛС-РЕЖИМ)</h2>
                        <div className="workers-grid" style={{ opacity: 0.7 }}>
                            {hiddenWorkers.map((w: any) => {
                                const { badge } = getAttendanceStatus(w.full_name);
                                return (
                                    <div key={w.id} className="worker-card" onClick={() => setSelectedWorker(w)} style={{ borderStyle: 'dashed', borderColor: '#ef4444' }}>
                                        <div className="w-name text-red-400">{shortenName(w.full_name)}</div>
                                        <div className="w-bottom">
                                            <div className="w-spec-wrapper"><span className="w-spec">{getRoleLabel(w.specialization)}</span></div>
                                            <div style={{ flexShrink: 0 }}>{badge}</div>
                                        </div>
                                    </div>
                                )
                            })}
                        </div>
                    </div>
                )}
            </div>

            <div className="panel" style={{ marginTop: '25px' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '15px' }}>
                    <h2 className="panel-title" style={{ margin: 0, border: 'none', padding: 0 }}>💳 ГЛОБАЛЬНІ СТАВКИ (БАЗА ЗП)</h2>
                    {!editRates ? <button className="action-btn" style={{ background: '#3f3f46' }} onClick={() => setEditRates(true)}>✏️ Редагувати</button> : (
                        <div style={{ display: 'flex', gap: '8px' }}>
                            <button className="action-btn" style={{ background: '#10b981' }} onClick={() => { setRateHigh(tempRateHigh); setRateLow(tempRateLow); setEditRates(false); }}>✅ Зберегти</button>
                            <button className="action-btn" style={{ background: '#ef4444' }} onClick={() => { setEditRates(false); setTempRateHigh(rateHigh); setTempRateLow(rateLow); }}>❌</button>
                        </div>
                    )}
                </div>
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(250px, 1fr))', gap: '15px' }}>
                    <div style={{ background: '#09090b', padding: '15px', borderRadius: '12px', border: '1px solid #eab308' }}>
                        <div style={{ color: '#eab308', fontWeight: 'bold', fontSize: '0.85rem' }}>Пайщики / Сварщики</div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}><span style={{ fontSize: '1.8rem', fontWeight: '900', color: '#fff' }}>{editRates ? <input type="number" style={{ width: '80px', fontSize: '1.5rem', background: 'transparent', color: '#fff', border: '1px solid #eab308', borderRadius: '6px', textAlign: 'center' }} value={tempRateHigh} onChange={e => setTempRateHigh(Number(e.target.value))} /> : rateHigh}</span><span style={{ color: '#a1a1aa', fontWeight: 'bold' }}>грн / год</span></div>
                    </div>
                    <div style={{ background: '#09090b', padding: '15px', borderRadius: '12px', border: '1px solid #3b82f6' }}>
                        <div style={{ color: '#3b82f6', fontWeight: 'bold', fontSize: '0.85rem' }}>Інші спеціальності</div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}><span style={{ fontSize: '1.8rem', fontWeight: '900', color: '#fff' }}>{editRates ? <input type="number" style={{ width: '80px', fontSize: '1.5rem', background: 'transparent', color: '#fff', border: '1px solid #3b82f6', borderRadius: '6px', textAlign: 'center' }} value={tempRateLow} onChange={e => setTempRateLow(Number(e.target.value))} /> : rateLow}</span><span style={{ color: '#a1a1aa', fontWeight: 'bold' }}>грн / год</span></div>
                    </div>
                </div>
            </div>

            <div className="panel" style={{ marginTop: '25px', borderColor: '#3f3f46', background: '#121214' }}>
                <h2 className="panel-title" style={{ color: '#a1a1aa', borderBottomColor: '#27272a', fontSize: '1rem', margin: '0 0 15px 0', paddingBottom: '10px' }}>📢 СИСТЕМА ОПОВІЩЕНЬ</h2>
                <div style={{ display: 'flex', gap: '15px', flexWrap: 'wrap', alignItems: 'center' }}>
                    <textarea style={{ flex: '1 1 300px', height: '50px', padding: '12px 15px', borderRadius: '10px', background: '#09090b', color: '#fff', border: '1px solid #3f3f46', fontSize: '1rem', resize: 'none', outline: 'none', boxSizing: 'border-box' }} placeholder="Текст оголошення..." value={broadcastText} onChange={e => setBroadcastText(e.target.value)} disabled={isBroadcasting} />
                    <div style={{ display: 'flex', gap: '10px', flex: '1 1 auto' }}>
                        <button className="action-btn" style={{ flex: 1, background: '#3b82f6', padding: '12px' }} onClick={() => handleBroadcast('telegram')} disabled={isBroadcasting}>📨 В ТЕЛЕГРАМ</button>
                        <button className="action-btn" style={{ flex: 1, background: '#8b5cf6', padding: '12px' }} onClick={() => handleBroadcast('audio')} disabled={isBroadcasting}>🔊 В ЦЕХ</button>
                    </div>
                </div>
            </div>
        </div>
    );
}