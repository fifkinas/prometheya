import type { WorkerInfo } from '@/types';
import { getWorkerSpec, getShortSpecName } from '@/TabletApp/components/useForemanDashboard';
import { createPortal } from 'react-dom';
import { useForemanStore } from '@/store/useForemanStore';

const ABSENCE_FILTERS = [
    { id: 'sick', label: 'Лікарняний', color: 'text-blue-400', border: 'border-blue-500', bg: 'bg-blue-500/10' },
    { id: 'vacation', label: 'Відпустка', color: 'text-emerald-500', border: 'border-emerald-500', bg: 'bg-emerald-500/10' },
    { id: 'personal', label: 'Відгул', color: 'text-yellow-500', border: 'border-yellow-500', bg: 'bg-yellow-500/10' },
    { id: 'truancy', label: 'Прогул', color: 'text-red-500', border: 'border-red-500', bg: 'bg-red-500/10' }
];

export default function AttendanceTab({ attendance, filteredWorkers, availableSpecs, toggleAttendance, handleHoursChange, handleHoursBlur, handleMinutesChange, deleteWorker, onRequireAbsenceReason }: any) {
    const { showPresent, setShowPresent, showAbsent, setShowAbsent, activeFilters, toggleFilter, searchQuery, setSearchQuery, infoModalWorker, setInfoModalWorker } = useForemanStore();

    return (
        <div className="w-full flex flex-col">
            <div className="flex gap-2 flex-wrap mb-4 items-center">
                <div className="flex gap-1 bg-[#121214] p-1 rounded-xl border border-[#27272a]">
                    <button onClick={() => setShowPresent(!showPresent)} className={`px-3 py-1.5 rounded-lg text-sm font-bold transition-all ${showPresent ? 'bg-[#10b981] text-black shadow-sm' : 'bg-transparent text-[#71717a]'}`}>Присутні</button>
                    <button onClick={() => setShowAbsent(!showAbsent)} className={`px-3 py-1.5 rounded-lg text-sm font-bold transition-all ${showAbsent ? 'bg-red-500 text-white shadow-sm' : 'bg-transparent text-[#71717a]'}`}>Відсутні</button>
                </div>
                <div className="w-[1px] h-[20px] bg-[#3f3f46] mx-1"></div>
                <div className="flex gap-1.5 flex-wrap">
                    {availableSpecs.map((spec: string) => (
                        <button key={spec} onClick={() => toggleFilter(spec)} className={`px-2.5 py-1 rounded-lg border text-xs font-bold transition-all ${activeFilters[spec] !== false ? 'bg-[#eab308]/10 text-[#eab308] border-[#eab308]/50' : 'bg-[#121214] text-[#71717a] border-[#27272a]'}`}>
                            {getShortSpecName(spec)} {activeFilters[spec] !== false ? '✓' : ''}
                        </button>
                    ))}
                </div>
            </div>

            <input type="text" placeholder="🔍 Пошук працівника..." value={searchQuery} onChange={(e) => setSearchQuery(e.target.value)} className="w-full mb-4 text-base px-4 py-2.5 rounded-xl bg-[#09090b] text-white border border-[#3f3f46] outline-none focus:border-[#eab308] transition-colors" />

            {/* 🔥 ФІКС: Компактні картки */}
            <div className="flex flex-col gap-2 pb-5">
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
                        <div key={w.id} className={`flex items-center justify-between bg-[#121214] p-2.5 rounded-xl border transition-all ${att.isPresent ? 'border-[#27272a] hover:border-[#3f3f46]' : 'border-red-500/30 bg-red-500/5'}`}>
                            <div className="flex flex-col flex-1 min-w-0 pr-2">
                                <div className="flex items-center gap-2">
                                    <span className={`text-base font-black truncate leading-tight ${att.isPresent ? 'text-white' : 'text-[#71717a]'}`}>{w.full_name || 'Невідомо'}</span>
                                    <button onClick={() => setInfoModalWorker(w)} className="bg-transparent border-none text-[#3b82f6] text-sm cursor-pointer p-0">ℹ️</button>
                                </div>
                                <span className={`text-[0.65rem] font-bold uppercase tracking-wider mt-0.5 ${att.isPresent ? 'text-[#eab308]' : 'text-[#52525b]'}`}>{specLabel}</span>
                            </div>
                            <div className="flex items-center gap-2">
                                {att.isPresent && (
                                    <div className="flex items-center bg-[#09090b] p-1 rounded-lg border border-[#27272a]">
                                        <input type="text" inputMode="numeric" pattern="[0-9]*" value={att.hours} onChange={(e) => handleHoursChange(w.id, e.target.value)} onBlur={() => handleHoursBlur(w.id)} className="w-7 h-7 bg-transparent text-white text-center font-bold text-sm outline-none" />
                                        <span className="text-[#52525b] text-xs font-black">:</span>
                                        <select value={att.minutes} onChange={(e) => handleMinutesChange(w.id, parseInt(e.target.value))} className="w-9 h-7 bg-transparent text-white text-center font-bold text-sm outline-none appearance-none cursor-pointer pl-1">
                                            <option value={0}>00</option><option value={15}>15</option><option value={30}>30</option><option value={45}>45</option>
                                        </select>
                                    </div>
                                )}
                                <button
                                    onClick={() => {
                                        if (att.isPresent && onRequireAbsenceReason) onRequireAbsenceReason(w);
                                        else toggleAttendance(w.id);
                                    }}
                                    className={`px-3 py-1.5 h-9 rounded-lg text-xs font-black uppercase tracking-wider transition-all w-[90px] text-center border cursor-pointer active:scale-95 ${statusClasses}`}
                                >
                                    {statusText}
                                </button>
                            </div>
                        </div>
                    );
                })}
            </div>

            {infoModalWorker && createPortal(
                <div className="fixed inset-0 bg-black/85 backdrop-blur-sm z-[999999] flex justify-center items-center p-5">
                    <div className="bg-[#18181b] p-8 rounded-3xl w-full max-w-[400px] border border-[#3f3f46] text-center shadow-[0_25px_50px_-12px_rgba(0,0,0,0.5)] animate-fade-in">
                        <div className="text-6xl mb-4">👤</div>
                        <h2 className="text-white mb-2 text-2xl font-black uppercase">{infoModalWorker.full_name}</h2>
                        <p className="text-[#eab308] text-lg mb-1 font-bold">{getWorkerSpec(infoModalWorker)}</p>
                        <p className="text-[#a1a1aa] text-lg mb-8 font-bold">ID: {infoModalWorker.unique_code}</p>

                        <div className="flex gap-3">
                            <button onClick={() => setInfoModalWorker(null)} className="flex-1 p-4 bg-[#27272a] text-white border-none rounded-2xl text-lg font-black uppercase cursor-pointer active:scale-95 transition-transform">Закрити</button>
                            <button
                                onClick={() => {
                                    if(window.confirm(`⚠️ Ви дійсно хочете видалити працівника ${infoModalWorker.full_name}?`)) {
                                        deleteWorker(infoModalWorker.id, true);
                                    }
                                }}
                                className="flex-1 p-4 bg-red-500/10 text-red-500 border border-red-500/30 rounded-2xl text-lg font-black uppercase cursor-pointer active:scale-95 transition-transform"
                            >
                                🗑️ Видалити
                            </button>
                        </div>
                    </div>
                </div>, document.body
            )}
        </div>
    );
}