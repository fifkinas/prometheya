import type { WorkerInfo } from '@/types';
import { getWorkerSpec, getShortSpecName } from '@/TabletApp/components/useForemanDashboard';
import { createPortal } from 'react-dom';
import { useForemanStore } from '@/store/useForemanStore';

const ABSENCE_FILTERS = [
    { id: 'sick', label: 'Лікарняний', color: 'text-blue-400', border: 'border-blue-500/30', bg: 'bg-blue-500/10' },
    { id: 'vacation', label: 'Відпустка', color: 'text-emerald-500', border: 'border-emerald-500/30', bg: 'bg-emerald-500/10' },
    { id: 'personal', label: 'Відгул', color: 'text-yellow-500', border: 'border-yellow-500/30', bg: 'bg-yellow-500/10' },
    { id: 'truancy', label: 'Прогул', color: 'text-red-500', border: 'border-red-500/30', bg: 'bg-red-500/10' }
];

export default function AttendanceTab({ attendance, filteredWorkers, availableSpecs, toggleAttendance, handleHoursChange, handleHoursBlur, handleMinutesChange, deleteWorker, onRequireAbsenceReason }: any) {
    const { showPresent, setShowPresent, showAbsent, setShowAbsent, activeFilters, toggleFilter, searchQuery, setSearchQuery, infoModalWorker, setInfoModalWorker } = useForemanStore();

    return (
        <div className="w-full flex flex-col">

            {/* 🔥 ФІЛЬТРИ: Apple Style (Горизонтальний скрол, приємні "таблетки") */}
            <div className="flex gap-3 overflow-x-auto whitespace-nowrap scrollbar-hide pb-2 mb-4 items-center">
                <div className="flex gap-1.5 shrink-0 bg-[#1c1c1e] p-1.5 rounded-full border border-[#2c2c2e]">
                    <button onClick={() => setShowPresent(!showPresent)} className={`px-4 py-1.5 rounded-full text-sm font-black tracking-wide transition-all ${showPresent ? 'bg-[#10b981] text-black shadow-md' : 'bg-transparent text-[#8e8e93] hover:text-white'}`}>Присутні</button>
                    <button onClick={() => setShowAbsent(!showAbsent)} className={`px-4 py-1.5 rounded-full text-sm font-black tracking-wide transition-all ${showAbsent ? 'bg-red-500 text-white shadow-md' : 'bg-transparent text-[#8e8e93] hover:text-white'}`}>Відсутні</button>
                </div>

                <div className="w-[1px] h-[24px] bg-[#3a3a3c] mx-1 shrink-0"></div>

                {availableSpecs.map((spec: string) => {
                    const isActive = activeFilters[spec] !== false;
                    return (
                        <button key={spec} onClick={() => toggleFilter(spec)} className={`shrink-0 px-4 py-1.5 rounded-full border text-sm font-bold tracking-wide transition-all ${isActive ? 'bg-white text-black border-white shadow-md' : 'bg-[#1c1c1e] text-[#8e8e93] border-[#2c2c2e] hover:border-[#48484a]'}`}>
                            {getShortSpecName(spec)}
                        </button>
                    );
                })}
            </div>

            <input type="text" placeholder="🔍 Пошук працівника..." value={searchQuery} onChange={(e) => setSearchQuery(e.target.value)} className="w-full mb-5 text-[17px] px-5 py-3.5 rounded-2xl bg-[#1c1c1e] text-white border border-[#2c2c2e] outline-none focus:border-[#eab308] focus:bg-[#2c2c2e] transition-colors shadow-sm" />

            {/* 🔥 КАРТКИ: Преміальний дизайн. Імена зліва, синя кнопка ідеально справа. */}
            <div className="flex flex-col gap-3 pb-8">
                {filteredWorkers.map((w: WorkerInfo) => {
                    if (!w || !w.id) return null;
                    const att = attendance[w.id] || { isPresent: true, hours: 9, minutes: 0, absence_reason: null };
                    const specLabel = getWorkerSpec(w);

                    let statusText = att.isPresent ? 'Є' : 'ПРОГУЛ';
                    let statusClasses = att.isPresent ? 'bg-[#10b981] text-black border-transparent' : 'bg-red-500/10 text-red-500 border-red-500/30';

                    if (!att.isPresent) {
                        const reasonData = ABSENCE_FILTERS.find(f => f.id === (att.absence_reason || 'truancy'));
                        if (reasonData) {
                            statusText = reasonData.label.toUpperCase();
                            statusClasses = `${reasonData.bg} ${reasonData.color} ${reasonData.border}`;
                        }
                    }

                    return (
                        <div key={w.id} className={`flex items-center justify-between p-3.5 pl-4 rounded-[20px] border transition-all ${att.isPresent ? 'bg-[#1c1c1e] border-[#2c2c2e]' : 'bg-[#1c1c1e]/50 border-red-500/30'}`}>

                            {/* Ліва частина: Ім'я та Посада */}
                            <div className="flex flex-col min-w-0 pr-3 flex-1">
                                <span className={`text-[17px] font-semibold truncate tracking-tight ${att.isPresent ? 'text-white' : 'text-[#8e8e93]'}`}>{w.full_name}</span>
                                <span className={`text-[12px] font-bold uppercase tracking-wider mt-1 ${att.isPresent ? 'text-[#eab308]' : 'text-[#52525b]'}`}>{specLabel}</span>
                            </div>

                            {/* Права частина: Елементи керування */}
                            <div className="flex items-center gap-3 shrink-0">
                                {att.isPresent && (
                                    <div className="flex items-center bg-black/40 rounded-xl p-1 border border-[#3a3a3c]">
                                        <input type="text" inputMode="numeric" pattern="[0-9]*" value={att.hours} onChange={(e) => handleHoursChange(w.id, e.target.value)} onBlur={() => handleHoursBlur(w.id)} className="w-8 h-8 bg-transparent text-center text-[15px] font-bold text-white outline-none" />
                                        <span className="text-[#8e8e93] font-black">:</span>
                                        <select value={att.minutes} onChange={(e) => handleMinutesChange(w.id, parseInt(e.target.value))} className="w-10 h-8 bg-transparent text-center text-[15px] font-bold text-white outline-none appearance-none cursor-pointer pl-1">
                                            <option value={0}>00</option><option value={15}>15</option><option value={30}>30</option><option value={45}>45</option>
                                        </select>
                                    </div>
                                )}

                                <button
                                    onClick={() => {
                                        if (att.isPresent && onRequireAbsenceReason) onRequireAbsenceReason(w);
                                        else toggleAttendance(w.id);
                                    }}
                                    className={`w-[95px] h-10 rounded-xl text-[13px] font-bold tracking-wide transition-transform active:scale-95 border ${statusClasses}`}
                                >
                                    {statusText}
                                </button>

                                {/* 🔥 Ідеальна кнопка інфо (магніт вправо) */}
                                <button onClick={() => setInfoModalWorker(w)} className="w-10 h-10 flex items-center justify-center bg-[#2c2c2e] hover:bg-[#3a3a3c] rounded-full transition-colors text-[#0a84ff] shrink-0">
                                    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"></circle><path d="M12 16v-4"></path><path d="M12 8h.01"></path></svg>
                                </button>
                            </div>
                        </div>
                    );
                })}
            </div>

            {/* Модалка інфо (залишилася без змін) */}
            {infoModalWorker && createPortal(
                <div className="fixed inset-0 bg-black/85 backdrop-blur-sm z-[999999] flex justify-center items-center p-5">
                    <div className="bg-[#1c1c1e] p-8 rounded-3xl w-full max-w-[400px] border border-[#2c2c2e] text-center shadow-[0_25px_50px_-12px_rgba(0,0,0,0.5)] animate-fade-in">
                        <div className="text-6xl mb-4">👤</div>
                        <h2 className="text-white mb-2 text-2xl font-black uppercase">{infoModalWorker.full_name}</h2>
                        <p className="text-[#eab308] text-lg mb-1 font-bold">{getWorkerSpec(infoModalWorker)}</p>
                        <p className="text-[#8e8e93] text-lg mb-8 font-bold">ID: {infoModalWorker.unique_code}</p>

                        <div className="flex gap-3">
                            <button onClick={() => setInfoModalWorker(null)} className="flex-1 p-4 bg-[#2c2c2e] text-white border-none rounded-2xl text-[15px] font-bold uppercase tracking-wide cursor-pointer active:scale-95 transition-transform hover:bg-[#3a3a3c]">Закрити</button>
                            <button onClick={() => { if(window.confirm(`⚠️ Ви дійсно хочете видалити працівника ${infoModalWorker.full_name}?`)) { deleteWorker(infoModalWorker.id, true); } }} className="flex-1 p-4 bg-red-500/10 text-red-500 border border-red-500/30 rounded-2xl text-[15px] font-bold uppercase tracking-wide cursor-pointer active:scale-95 transition-transform hover:bg-red-500/20">🗑️ Видалити</button>
                        </div>
                    </div>
                </div>, document.body
            )}
        </div>
    );
}