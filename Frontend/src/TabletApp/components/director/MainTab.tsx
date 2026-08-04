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
    { id: 'sick', label: 'Лікарняний', color: 'text-blue-400', bg: 'bg-blue-500/10', border: 'border-blue-500/30' },
    { id: 'vacation', label: 'Відпустка', color: 'text-emerald-500', bg: 'bg-emerald-500/10', border: 'border-emerald-500/30' },
    { id: 'personal', label: 'Відгул', color: 'text-yellow-500', bg: 'bg-yellow-500/10', border: 'border-yellow-500/30' },
    { id: 'truancy', label: 'Прогул', color: 'text-red-500', bg: 'bg-red-500/10', border: 'border-red-500/30' }
];

export default function MainTab({ data, adminCode, loadData, attDate, setAttDate, rateHigh, setRateHigh, rateLow, setRateLow }: MainTabProps) {
    const navigate = useNavigate();
    const { liveShifts, analytics, liveAttendance, workers, phasesData } = data;

    const [searchQuery, setSearchQuery] = useState('');
    const [selectedSpec, setSelectedSpec] = useState<string>('');
    const [activeAbsenceFilter, setActiveAbsenceFilter] = useState<string | null>(null);

    const [selectedWorker, setSelectedWorker] = useState<any>(null);
    const [broadcastText, setBroadcastText] = useState('');
    const [isBroadcasting, setIsBroadcasting] = useState(false);
    const [editRates, setEditRates] = useState(false);
    const [tempRateHigh, setTempRateHigh] = useState(rateHigh);
    const [tempRateLow, setTempRateLow] = useState(rateLow);

    // 🔥 Изолируем Стелс-сотрудников
    const stealthWorkers = useMemo(() => workers.filter((w: any) => w.is_hidden), [workers]);
    const visibleLiveShifts = useMemo(() => liveShifts.filter((s: any) => !stealthWorkers.some((hw: any) => hw.id === s.foreman_id)), [liveShifts, stealthWorkers]);

    const filterWorkerList = (list: any[]) => {
        let res = [...list];
        if (searchQuery) res = res.filter((w: any) => w.full_name.toLowerCase().includes(searchQuery.toLowerCase()) || String(w.unique_code).includes(searchQuery));
        if (selectedSpec) res = res.filter((w: any) => normalizeRoleKey(w.specialization) === selectedSpec);

        if (activeAbsenceFilter) {
            res = res.filter((w: any) => {
                const record = liveAttendance.find((la: any) => la.worker_name === w.full_name);
                if (!record || record.marks.length === 0) return false;
                const latestMark = record.marks[0];
                if (latestMark.is_present) return false;
                const actualReason = latestMark.absence_reason || 'truancy';
                return actualReason === activeAbsenceFilter;
            });
        }
        return res;
    };

    const conflictMap = new Map(liveAttendance.map((la: any) => [la.worker_name, la.has_conflict]));
    const isMarked = (workerName: string) => {
        const record = liveAttendance.find((la: any) => la.worker_name === workerName);
        return record && record.marks && record.marks.length > 0;
    };

    const sortWorkers = (a: any, b: any) => {
        const conflictA = conflictMap.get(a.full_name) ? 1 : 0;
        const conflictB = conflictMap.get(b.full_name) ? 1 : 0;
        if (conflictA !== conflictB) return conflictB - conflictA;

        const markedA = isMarked(a.full_name) ? 1 : 0;
        const markedB = isMarked(b.full_name) ? 1 : 0;
        if (markedA !== markedB) return markedB - markedA;

        return (ROLE_PRIORITY[normalizeRoleKey(a.specialization)] || 99) - (ROLE_PRIORITY[normalizeRoleKey(b.specialization)] || 99);
    };

    const filteredActiveWorkers = useMemo(() => filterWorkerList(workers.filter(w => !w.is_hidden)).sort(sortWorkers), [workers, searchQuery, selectedSpec, activeAbsenceFilter, liveAttendance]);
    const filteredStealthWorkers = useMemo(() => filterWorkerList(stealthWorkers).sort((a: any, b: any) => (a.full_name || '').localeCompare(b.full_name || '')), [stealthWorkers, searchQuery, selectedSpec, activeAbsenceFilter]);

    const uniqueSpecsRaw = useMemo(() => Array.from(new Set(workers.map((w: any) => normalizeRoleKey(w.specialization)).filter(Boolean))), [workers]);

    const getAttendanceStatus = (workerName: string) => {
        const record = liveAttendance.find((la: any) => la.worker_name === workerName);
        if (!record || record.marks.length === 0) return { badge: <span className="px-2.5 py-1 text-[11px] font-black uppercase tracking-wider rounded-md border border-[#3f3f46] bg-[#27272a] text-[#a1a1aa]">НЕ ПОЧИНАВ</span>, marker: null };

        const mark = record.marks[0];
        const displayHours = mark.live_hours !== undefined ? mark.live_hours : mark.hours;
        const displayMinutes = mark.live_minutes !== undefined ? mark.live_minutes : mark.minutes;
        const isStandard = mark.hours >= 9;

        if (!mark.is_present) {
            const reasonKey = mark.absence_reason || 'truancy';
            const reasonData = ABSENCE_FILTERS.find(f => f.id === reasonKey);
            let labelText = reasonData ? reasonData.label : 'Прогул';
            if (labelText.includes('сві')) labelText = 'Відгул';

            return {
                badge: <span className={`px-2.5 py-1 text-[11px] font-black uppercase tracking-wider rounded-md border ${reasonData?.border} ${reasonData?.bg} ${reasonData?.color}`}>{labelText}</span>,
                marker: mark.foreman
            };
        }

        return {
            badge: <span className={`px-2.5 py-1 text-[11px] font-black uppercase tracking-wider rounded-md border ${isStandard ? 'border-[#10b981]/50 bg-[#10b981]/10 text-[#10b981]' : 'border-[#eab308]/50 bg-[#eab308]/10 text-[#eab308]'}`}>{formatTime(displayHours, displayMinutes)}</span>,
            marker: mark.foreman
        };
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
        <div className="flex flex-col gap-6 animate-fade-in pb-10">
            {selectedWorker && <WorkerDossierModal worker={selectedWorker} onClose={() => setSelectedWorker(null)} adminCode={adminCode} loadData={loadData} liveAttendance={liveAttendance} liveShifts={liveShifts} />}

            {/* МЕТРИКИ */}
            <section className="grid grid-cols-1 md:grid-cols-3 gap-4">
                <div className="bg-[#1c1c1e] border border-[#2c2c2e] rounded-2xl p-5 flex justify-between items-center shadow-sm">
                    <span className="text-[#8e8e93] text-[13px] font-bold uppercase tracking-wider">Друк сьогодні</span>
                    <h2 className="text-3xl font-black m-0 text-white">{analytics?.global_trends.today || 0}<span className="text-sm text-[#71717a] ml-1">шт.</span></h2>
                </div>
                <div className="bg-[#1c1c1e] border border-[#2c2c2e] rounded-2xl p-5 flex justify-between items-center shadow-sm">
                    <span className="text-[#8e8e93] text-[13px] font-bold uppercase tracking-wider">Останні 3 дні</span>
                    <h2 className="text-3xl font-black m-0 text-white">{analytics?.global_trends.last_3_days || 0}<span className="text-sm text-[#71717a] ml-1">шт.</span></h2>
                </div>
                <div className="bg-[#1c1c1e] border border-[#2c2c2e] rounded-2xl p-5 flex justify-between items-center shadow-sm">
                    <span className="text-[#8e8e93] text-[13px] font-bold uppercase tracking-wider">За тиждень</span>
                    <h2 className="text-3xl font-black m-0 text-white">{analytics?.global_trends.last_7_days || 0}<span className="text-sm text-[#71717a] ml-1">шт.</span></h2>
                </div>
            </section>

            {/* ГРАФІК */}
            <div className="bg-[#1c1c1e] border border-[#2c2c2e] rounded-[24px] p-6 shadow-sm">
                <h2 className="text-lg font-black text-[#eab308] uppercase tracking-widest mb-6">📈 Динаміка виробництва по фазах (Сьогодні)</h2>
                <div className="w-full h-[260px]">
                    <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={phasesData}>
                            <CartesianGrid strokeDasharray="3 3" stroke="#2c2c2e" vertical={false} />
                            <XAxis dataKey="name" stroke="#8e8e93" fontSize={12} tickLine={false} axisLine={false} />
                            <YAxis stroke="#8e8e93" fontSize={12} tickLine={false} axisLine={false} />
                            <Tooltip contentStyle={{ backgroundColor: '#1c1c1e', borderColor: '#3a3a3c', borderRadius: '12px', color: '#fff' }} itemStyle={{ color: '#eab308', fontWeight: 'bold' }} cursor={{fill: '#2c2c2e'}} />
                            <Bar dataKey="Кількість" fill="#eab308" radius={[8, 8, 0, 0]} maxBarSize={60} />
                        </BarChart>
                    </ResponsiveContainer>
                </div>
            </div>

            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                {/* СТАТУСИ БРИГАДИРІВ */}
                <div className="bg-[#1c1c1e] border border-[#2c2c2e] rounded-[24px] p-6 shadow-sm flex flex-col max-h-[400px]">
                    <h2 className="text-lg font-black text-white uppercase tracking-widest mb-4 pb-3 border-b border-[#2c2c2e]">📋 Статуси Бригадирів</h2>
                    <div className="flex flex-col gap-2.5 overflow-y-auto pr-2 scrollbar-hide">
                        {visibleLiveShifts.map((shift: any) => (
                            <div key={shift.foreman_id} className="flex justify-between items-center bg-[#2c2c2e]/40 p-3.5 rounded-2xl border border-[#3a3a3c]">
                                <div className="flex flex-col min-w-0 pr-2">
                                    <div className="text-[15px] font-bold text-white truncate">{shortenName(shift.foreman_name)}</div>
                                    <div className="text-[12px] font-semibold text-[#8e8e93] mt-0.5">{shift.submitted_at !== '-' ? `Оновлено: ${shift.submitted_at}` : 'Оновлень немає'}</div>
                                </div>
                                <div className="flex items-center gap-2 shrink-0">
                                    {shift.status === 'closed' || shift.status === 'exported' ? <span className="px-2.5 py-1 text-[11px] font-black uppercase tracking-wider rounded-md border border-[#10b981]/50 bg-[#10b981]/10 text-[#10b981]">✅ ЗБЕРЕЖЕНО</span> : shift.status === 'draft' ? <span className="px-2.5 py-1 text-[11px] font-black uppercase tracking-wider rounded-md border border-[#eab308]/50 bg-[#eab308]/10 text-[#eab308]">✍️ ВІДКРИТО</span> : <span className="px-2.5 py-1 text-[11px] font-black uppercase tracking-wider rounded-md border border-[#3f3f46] bg-[#27272a] text-[#a1a1aa]">🔴 НЕ ПОЧИНАВ</span>}
                                    {shift.shift_id && shift.status !== 'not_started' && <button className="bg-[#3a3a3c] hover:bg-[#48484a] text-white border-none rounded-lg px-3 py-1.5 cursor-pointer transition-colors" onClick={() => navigate(`/read-only-shift/${shift.shift_id}`)}>👁</button>}
                                </div>
                            </div>
                        ))}
                    </div>
                </div>

                {/* МАТРИЦЯ ДРУКУ */}
                <div className="bg-[#1c1c1e] border border-[#2c2c2e] rounded-[24px] p-6 shadow-sm flex flex-col max-h-[400px]">
                    <h2 className="text-lg font-black text-white uppercase tracking-widest mb-4 pb-3 border-b border-[#2c2c2e]">🖨 Матриця Друку</h2>
                    <div className="flex flex-col gap-3 overflow-y-auto pr-2 scrollbar-hide">
                        {analytics?.print_matrix && analytics.print_matrix.length > 0 ? analytics.print_matrix.map((item: any, idx: number) => (
                            <div key={idx} className="bg-[#2c2c2e]/40 p-4 rounded-2xl border border-[#3a3a3c]">
                                <div className="flex justify-between items-center mb-3 pb-3 border-b border-[#3a3a3c]/50">
                                    <span className="font-black text-[#0a84ff] uppercase tracking-wide text-[15px]">{shortenName(item.author)}</span>
                                    <span className="text-[#eab308] font-black text-lg">{item.total_by_author} <span className="text-xs text-[#8e8e93]">шт.</span></span>
                                </div>
                                <div className="flex flex-col gap-1.5">
                                    {item.printed_for.map((t: any, i: number) => (
                                        <div key={i} className="flex justify-between text-[13px] text-[#a1a1aa] pl-3 border-l-2 border-[#48484a]">
                                            <span className="truncate pr-2">↳ для {shortenName(t.target)}</span>
                                            <span className="text-white font-bold shrink-0">{t.amount}</span>
                                        </div>
                                    ))}
                                </div>
                            </div>
                        )) : <div className="text-center text-[#71717a] py-6 font-bold">Друків сьогодні не було</div>}
                    </div>
                </div>
            </div>

            {/* ПЕРСОНАЛ ТА ЯВКА */}
            <div className="bg-[#1c1c1e] border border-[#2c2c2e] rounded-[24px] p-6 shadow-sm">
                <div className="flex flex-col lg:flex-row justify-between items-start lg:items-center mb-6 gap-4 border-b border-[#2c2c2e] pb-5">
                    <h2 className="text-lg font-black text-white uppercase tracking-widest m-0">👥 Персонал та Явка</h2>

                    <div className="flex flex-wrap items-center gap-2">
                        <input type="date" value={attDate} onChange={e => setAttDate(e.target.value)} className="px-3.5 py-2.5 rounded-xl bg-[#2c2c2e]/50 text-white border border-[#3a3a3c] outline-none focus:border-[#eab308] text-sm font-bold transition-colors" />
                        <select value={selectedSpec} onChange={e => setSelectedSpec(e.target.value)} className="px-3.5 py-2.5 rounded-xl bg-[#2c2c2e]/50 text-white border border-[#3a3a3c] outline-none focus:border-[#eab308] text-sm font-bold transition-colors appearance-none cursor-pointer">
                            <option value="">Всі посади</option>{uniqueSpecsRaw.map((s: any) => <option key={s} value={s}>{getRoleLabel(s)}</option>)}
                        </select>
                        <input type="text" placeholder="Пошук (Ім'я, ID)..." value={searchQuery} onChange={e => setSearchQuery(e.target.value)} className="px-3.5 py-2.5 rounded-xl bg-[#2c2c2e]/50 text-white border border-[#3a3a3c] outline-none focus:border-[#eab308] text-sm font-bold transition-colors w-[200px]" />
                    </div>
                </div>

                <div className="flex flex-wrap gap-2 mb-6 p-2 bg-[#2c2c2e]/30 rounded-2xl border border-[#3a3a3c]/50">
                    <button onClick={() => setActiveAbsenceFilter(null)} className={`px-4 py-2 rounded-xl text-sm font-bold transition-colors ${activeAbsenceFilter === null ? 'bg-[#48484a] text-white shadow-sm' : 'bg-transparent text-[#8e8e93] hover:text-white'}`}>Всі відсутні</button>
                    {ABSENCE_FILTERS.map((f) => (
                        <button key={f.id} onClick={() => setActiveAbsenceFilter(f.id)} className={`px-4 py-2 rounded-xl text-sm font-bold transition-colors border ${activeAbsenceFilter === f.id ? `${f.bg} ${f.color} ${f.border} shadow-sm` : 'border-transparent text-[#8e8e93] bg-transparent hover:text-white hover:bg-[#3a3a3c]/50'}`}>
                            {f.label}
                        </button>
                    ))}
                </div>

                {/* Основний список працівників */}
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
                    {filteredActiveWorkers.length === 0 ? (
                        <div className="col-span-full text-[#71717a] text-center p-8 font-bold text-sm uppercase tracking-wider">Співробітників не знайдено</div>
                    ) : (
                        filteredActiveWorkers.map((w: any) => {
                            const { badge, marker } = getAttendanceStatus(w.full_name);
                            const record = liveAttendance.find((la: any) => la.worker_name === w.full_name);
                            const hasConflict = record?.has_conflict || false;

                            return (
                                <div key={w.id} className={`flex flex-col p-4 rounded-[20px] border transition-all cursor-pointer hover:-translate-y-0.5 ${hasConflict ? 'bg-red-500/10 border-red-500/50 shadow-[0_0_15px_rgba(239,68,68,0.2)]' : 'bg-[#2c2c2e]/40 border-[#3a3a3c] hover:border-[#eab308]/50'}`} onClick={() => setSelectedWorker(w)}>
                                    <div className="flex justify-between items-start gap-2 mb-4">
                                        <div className="text-[15px] font-black text-white leading-tight truncate">
                                            {w.full_name}
                                            {hasConflict && <span className="block text-red-500 text-[10px] uppercase tracking-widest mt-1.5 animate-pulse">⚠️ Конфлікт даних</span>}
                                        </div>
                                        <div className="shrink-0">{badge}</div>
                                    </div>
                                    <div className="flex flex-col mt-auto gap-1">
                                        <span className="text-[11px] font-bold text-[#8e8e93] uppercase tracking-wider truncate">{getRoleLabel(w.specialization)}</span>
                                        <span className={`text-[10px] font-bold text-[#71717a] truncate ${marker ? 'visible' : 'invisible'}`}>Відмітив: <span className="text-white">{marker ? shortenName(marker) : 'Ніхто'}</span></span>
                                    </div>
                                </div>
                            )
                        })
                    )}
                </div>

                {/* 🕵️‍♂️ СТЕЛС ВІДДІЛ */}
                {filteredStealthWorkers.length > 0 && (
                    <div className="mt-8 pt-6 border-t border-[#3a3a3c]">
                        <h3 className="text-[15px] font-black text-[#bf5af2] uppercase tracking-widest mb-5 flex items-center gap-2">
                            🕵️‍♂️ Стелс Відділ
                            <span className="text-[11px] bg-[#bf5af2]/20 border border-[#bf5af2]/30 text-[#bf5af2] px-2 py-0.5 rounded-md">{filteredStealthWorkers.length}</span>
                        </h3>
                        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3 opacity-90 hover:opacity-100 transition-opacity">
                            {filteredStealthWorkers.map((w: any) => {
                                const { badge, marker } = getAttendanceStatus(w.full_name);
                                const record = liveAttendance.find((la: any) => la.worker_name === w.full_name);
                                const hasConflict = record?.has_conflict || false;

                                return (
                                    <div key={w.id} className={`flex flex-col p-4 rounded-[20px] border transition-all cursor-pointer hover:-translate-y-0.5 ${hasConflict ? 'bg-red-500/10 border-red-500/50' : 'bg-[#2c2c2e]/20 border-[#bf5af2]/40 hover:border-[#bf5af2]'}`} onClick={() => setSelectedWorker(w)}>
                                        <div className="flex justify-between items-start gap-2 mb-4">
                                            <div className="text-[15px] font-black text-[#d8b4fe] leading-tight truncate">
                                                {w.full_name}
                                                {hasConflict && <span className="block text-red-500 text-[10px] uppercase tracking-widest mt-1.5 animate-pulse">⚠️ Конфлікт</span>}
                                            </div>
                                            <div className="shrink-0">{badge}</div>
                                        </div>
                                        <div className="flex flex-col mt-auto gap-1">
                                            <span className="text-[11px] font-bold text-[#8e8e93] uppercase tracking-wider truncate">{getRoleLabel(w.specialization)}</span>
                                        </div>
                                    </div>
                                )
                            })}
                        </div>
                    </div>
                )}
            </div>

            {/* ФІНАНСИ */}
            <div className="bg-[#1c1c1e] border border-[#2c2c2e] rounded-[24px] p-6 shadow-sm">
                <div className="flex justify-between items-center mb-5 pb-3 border-b border-[#2c2c2e]">
                    <h2 className="text-lg font-black text-white uppercase tracking-widest m-0">💰 Ставки Зарплати</h2>
                    {!editRates ? (
                        <button className="bg-[#2c2c2e] hover:bg-[#3a3a3c] text-white text-sm font-bold uppercase tracking-wider px-4 py-2 rounded-xl transition-colors" onClick={() => setEditRates(true)}>Змінити</button>
                    ) : (
                        <div className="flex gap-2">
                            <button className="bg-[#10b981] hover:bg-[#059669] text-black text-sm font-bold uppercase tracking-wider px-4 py-2 rounded-xl transition-colors" onClick={() => { setRateHigh(tempRateHigh); setRateLow(tempRateLow); setEditRates(false); }}>Зберегти</button>
                            <button className="bg-red-500/20 hover:bg-red-500/30 border border-red-500/50 text-red-500 text-sm font-bold uppercase tracking-wider px-4 py-2 rounded-xl transition-colors" onClick={() => { setEditRates(false); setTempRateHigh(rateHigh); setTempRateLow(rateLow); }}>Скасувати</button>
                        </div>
                    )}
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                    <div className="bg-[#2c2c2e]/40 p-5 rounded-[20px] border border-[#eab308]/50 flex justify-between items-center">
                        <div className="text-[#eab308] font-bold text-[13px] uppercase tracking-wider">Висока ставка <span className="block text-[#a1a1aa] text-[10px] mt-1">(Пайка/Сварка)</span></div>
                        <div className="flex items-end gap-2">
                            {editRates ? <input type="number" className="w-20 text-2xl bg-[#09090b] text-white border border-[#eab308] rounded-xl text-center py-1 outline-none font-black" value={tempRateHigh} onChange={e => setTempRateHigh(Number(e.target.value))} /> : <span className="text-3xl font-black text-white leading-none">{rateHigh}</span>}
                            <span className="text-[#a1a1aa] font-bold text-sm pb-1">грн/год</span>
                        </div>
                    </div>
                    <div className="bg-[#2c2c2e]/40 p-5 rounded-[20px] border border-[#0a84ff]/50 flex justify-between items-center">
                        <div className="text-[#0a84ff] font-bold text-[13px] uppercase tracking-wider">Низька ставка <span className="block text-[#a1a1aa] text-[10px] mt-1">(Інші)</span></div>
                        <div className="flex items-end gap-2">
                            {editRates ? <input type="number" className="w-20 text-2xl bg-[#09090b] text-white border border-[#0a84ff] rounded-xl text-center py-1 outline-none font-black" value={tempRateLow} onChange={e => setTempRateLow(Number(e.target.value))} /> : <span className="text-3xl font-black text-white leading-none">{rateLow}</span>}
                            <span className="text-[#a1a1aa] font-bold text-sm pb-1">грн/год</span>
                        </div>
                    </div>
                </div>
            </div>

            {/* ТЕЛЕГРАМ РОЗСИЛКА */}
            <div className="bg-[#1c1c1e] border border-[#2c2c2e] rounded-[24px] p-6 shadow-sm">
                <h2 className="text-[13px] font-black text-[#a1a1aa] uppercase tracking-widest m-0 mb-4">📢 Гучномовець цеху / Telegram-розсилка</h2>
                <div className="flex flex-col md:flex-row gap-4 items-stretch md:items-center">
                    <textarea className="flex-1 h-[52px] px-4 py-3.5 rounded-2xl bg-[#2c2c2e]/50 text-white border border-[#3a3a3c] text-[15px] resize-none outline-none focus:border-[#eab308] transition-colors" placeholder="Введіть текст оголошення..." value={broadcastText} onChange={e => setBroadcastText(e.target.value)} disabled={isBroadcasting} />
                    <div className="flex gap-2 shrink-0">
                        <button className="bg-[#0a84ff] hover:bg-[#007aff] text-white border-none px-5 py-3.5 rounded-2xl font-bold text-[13px] uppercase tracking-wider cursor-pointer transition-colors disabled:opacity-50" onClick={() => handleBroadcast('telegram')} disabled={isBroadcasting}>📨 Telegram</button>
                        <button className="bg-[#bf5af2] hover:bg-[#af52de] text-white border-none px-5 py-3.5 rounded-2xl font-bold text-[13px] uppercase tracking-wider cursor-pointer transition-colors disabled:opacity-50" onClick={() => handleBroadcast('audio')} disabled={isBroadcasting}>🔊 Колонки</button>
                    </div>
                </div>
            </div>
        </div>
    );
}