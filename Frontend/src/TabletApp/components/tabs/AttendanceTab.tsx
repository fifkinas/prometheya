import type { WorkerInfo } from '@/types';
import { getWorkerSpec, getShortSpecName } from '@/TabletApp/components/useForemanDashboard';
import { createPortal } from 'react-dom';
import { useForemanStore } from '@/store/useForemanStore';

const ABSENCE_FILTERS = [
    { id: 'sick', label: 'Лікарняний', color: 'text-blue-400', border: 'border-blue-500', bg: 'bg-blue-500/20' },
    { id: 'vacation', label: 'Відпустка', color: 'text-emerald-500', border: 'border-emerald-500', bg: 'bg-emerald-500/20' },
    { id: 'personal', label: 'Відгул', color: 'text-yellow-500', border: 'border-yellow-500', bg: 'bg-yellow-500/20' },
    { id: 'truancy', label: 'Прогул', color: 'text-red-500', border: 'border-red-500', bg: 'bg-red-500/20' }
];

export default function AttendanceTab({
                                          attendance,
                                          filteredWorkers,
                                          availableSpecs,
                                          toggleAttendance,
                                          handleHoursChange,
                                          handleHoursBlur,
                                          handleMinutesChange,
                                          deleteWorker,
                                          onRequireAbsenceReason
                                      }: any) {
    // Дістаємо UI-стейт напряму з Zustand
    const {
        showPresent, setShowPresent,
        showAbsent, setShowAbsent,
        activeFilters, toggleFilter,
        searchQuery, setSearchQuery,
        infoModalWorker, setInfoModalWorker
    } = useForemanStore();

    return (
        <div className="w-full flex flex-col">
            <div className="flex gap-2.5 flex-wrap mb-4 items-center">
                <div className="flex gap-2 bg-[#18181b] p-1.5 rounded-2xl border border-[#3f3f46]">
                    <button onClick={() => setShowPresent(!showPresent)} className={`px-4 py-2 rounded-xl text-lg font-black transition-all ${showPresent ? 'bg-[#10b981] text-black' : 'bg-transparent text-[#a1a1aa]'}`}>Присутні</button>
                    <button onClick={() => setShowAbsent(!showAbsent)} className={`px-4 py-2 rounded-xl text-lg font-black transition-all ${showAbsent ? 'bg-[#ef4444] text-white' : 'bg-transparent text-[#a1a1aa]'}`}>Відсутні</button>
                </div>
                <div className="w-[2px] h-[30px] bg-[#3f3f46] mx-1"></div>
                <div className="flex gap-2 flex-wrap">
                    {availableSpecs.map((spec: string) => (
                        <button key={spec} onClick={() => toggleFilter(spec)} className={`px-4 py-2 rounded-xl border text-base font-bold transition-all ${activeFilters[spec] !== false ? 'bg-[#eab308] text-black border-[#eab308]' : 'bg-[#18181b] text-[#a1a1aa] border-[#3f3f46]'}`}>
                            {getShortSpecName(spec)} {activeFilters[spec] !== false ? '✓' : ''}
                        </button>
                    ))}
                </div>
            </div>

            <input type="text" placeholder="🔍 Пошук працівника..." value={searchQuery} onChange={(e) => setSearchQuery(e.target.value)} className="w-full mb-5 text-lg px-5 py-4 rounded-xl bg-[#09090b] text-white border border-[#3f3f46] outline-none focus:border-[#eab308] transition-colors" />

            <div className="flex flex-col gap-3 pb-5">
                {filteredWorkers.map((w: WorkerInfo) => {
                    if (!w || !w.id) return null;
                    const att = attendance[w.id] || { isPresent: true, hours: 9, minutes: 0, absence_reason: null };
                    const specLabel = getWorkerSpec(w);

                    let statusText = att.isPresent ? 'ПРИСУТНІЙ' : 'ПРОГУЛ';
                    let statusClasses = att.isPresent ? 'bg-[#10b981] text-white border-transparent' : 'bg-red-500/20 text-red-500 border-red-500';

                    if (!att.isPresent) {
                        const reasonKey = att.absence_reason || 'truancy';
                        const reasonData = ABSENCE_FILTERS.find(f => f.id === reasonKey);
                        if (reasonData) {
                            statusText = reasonData.label.toUpperCase();
                            statusClasses = `${reasonData.bg} ${reasonData.color} ${reasonData.border}`;
                        }
                    }

                    return (
                        <div key={w.id} className={`flex flex-col gap-4 bg-[#18181b] p-4 rounded-2xl border transition-all ${att.isPresent ? 'border-[#eab308]' : 'border-[#3f3f46]'}`}>
                            <div className="flex justify-between items-start">
                                <div className="flex flex-col">
                                    <span className={`text-xl font-black leading-tight ${att.isPresent ? 'text-white' : 'text-[#71717a]'}`}>{w.full_name || 'Невідомо'}</span>
                                    <span className={`text-base font-bold mt-1 ${att.isPresent ? 'text-[#eab308]' : 'text-[#52525b]'}`}>{getShortSpecName(specLabel)}</span>
                                </div>
                                <button onClick={() => setInfoModalWorker(w)} className="bg-transparent border-none text-[#3b82f6] text-2xl cursor-pointer p-0">ℹ️</button>
                            </div>
                            <div className="flex justify-between items-center">
                                <div className={`flex items-center gap-2 ${att.isPresent ? 'visible' : 'invisible'}`}>
                                    <span className="text-[#a1a1aa] text-base font-bold">ГОД:</span>
                                    <input type="text" inputMode="numeric" pattern="[0-9]*" value={att.hours} onChange={(e) => handleHoursChange(w.id, e.target.value)} onBlur={() => handleHoursBlur(w.id)} className="w-[45px] h-[40px] text-lg font-bold text-center rounded-lg border border-[#3f3f46] bg-[#27272a] text-white outline-none focus:border-[#eab308]" />
                                    <span className="text-[#a1a1aa] text-base font-bold ml-1">ХВ:</span>
                                    <select value={att.minutes || 0} onChange={(e) => handleMinutesChange(w.id, parseInt(e.target.value))} className="w-[60px] h-[40px] text-lg font-bold text-center rounded-lg border border-[#3f3f46] bg-[#27272a] text-white outline-none appearance-none cursor-pointer px-2 focus:border-[#eab308]">
                                        <option value={0}>00</option><option value={15}>15</option><option value={30}>30</option><option value={45}>45</option>
                                    </select>
                                </div>
                                <button
                                    onClick={() => {
                                        if (att.isPresent && onRequireAbsenceReason) onRequireAbsenceReason(w);
                                        else toggleAttendance(w.id);
                                    }}
                                    className={`px-4 py-2 text-lg font-black rounded-xl border cursor-pointer transition-all active:scale-95 ${statusClasses}`}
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