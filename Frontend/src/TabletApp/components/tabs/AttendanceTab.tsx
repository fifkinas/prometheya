import type { WorkerInfo } from '@/types';
import { getWorkerSpec } from '@/TabletApp/components/useForemanDashboard';
import { createPortal } from 'react-dom';
import { useForemanStore } from '@/store/useForemanStore';
import { Input } from '@/components/ui/Input';

const ABSENCE_FILTERS = [
    { id: 'sick', label: 'Лікарняний', color: 'text-blue-400', border: 'border-blue-500/50', bg: 'bg-blue-500/10' },
    { id: 'vacation', label: 'Відпустка', color: 'text-emerald-500', border: 'border-emerald-500/50', bg: 'bg-emerald-500/10' },
    { id: 'personal', label: 'Відгул', color: 'text-yellow-500', border: 'border-yellow-500/50', bg: 'bg-yellow-500/10' },
    { id: 'truancy', label: 'Прогул', color: 'text-red-500', border: 'border-red-500/50', bg: 'bg-red-500/10' }
];

export default function AttendanceTab({ attendance, filteredWorkers, availableSpecs, toggleAttendance, handleHoursChange, handleHoursBlur, handleMinutesChange, deleteWorker, onRequireAbsenceReason }: any) {
    const { showPresent, setShowPresent, showAbsent, setShowAbsent, activeFilters, toggleFilter, searchQuery, setSearchQuery, infoModalWorker, setInfoModalWorker } = useForemanStore();

    return (
        <div className="w-full flex flex-col md:flex-row gap-8 items-start">

            {/* 🔥 ЛІВИЙ СТОВПЕЦЬ: САЙДБАР З ФІЛЬТРАМИ (Ідеально для планшетів) */}
            <div className="w-full md:w-[280px] shrink-0 flex flex-col gap-8 bg-[#1c1c1e] p-7 rounded-[32px] border border-[#2c2c2e] sticky top-6 shadow-lg">
                <div>
                    <h3 className="text-[#71717a] text-[13px] font-black uppercase tracking-widest mb-4">Статус</h3>
                    <div className="flex flex-col gap-3">
                        <button onClick={() => setShowPresent(!showPresent)} className={`w-full py-4 rounded-[16px] text-[15px] font-black uppercase tracking-wider transition-all border ${showPresent ? 'bg-[#10b981] text-black border-[#10b981] shadow-md' : 'bg-transparent text-[#a1a1aa] border-[#3a3a3c] hover:border-[#48484a] hover:text-white'}`}>Присутні</button>
                        <button onClick={() => setShowAbsent(!showAbsent)} className={`w-full py-4 rounded-[16px] text-[15px] font-black uppercase tracking-wider transition-all border ${showAbsent ? 'bg-red-500 text-white border-red-500 shadow-md' : 'bg-transparent text-[#a1a1aa] border-[#3a3a3c] hover:border-[#48484a] hover:text-white'}`}>Відсутні</button>
                    </div>
                </div>

                <div className="w-full h-[1px] bg-[#3a3a3c]"></div>

                <div>
                    <h3 className="text-[#71717a] text-[13px] font-black uppercase tracking-widest mb-4">Посади</h3>
                    <div className="flex flex-wrap gap-2.5">
                        {availableSpecs.map((spec: string) => {
                            const isActive = activeFilters[spec] !== false;
                            const translatedSpec = getWorkerSpec({ specialization: spec });
                            return (
                                <button key={spec} onClick={() => toggleFilter(spec)} className={`px-5 py-3 rounded-[16px] border text-[14px] font-bold tracking-wider uppercase transition-all ${isActive ? 'bg-[#eab308] text-black border-[#eab308] shadow-md' : 'bg-transparent text-[#a1a1aa] border-[#3a3a3c] hover:border-[#48484a] hover:text-white'}`}>
                                    {translatedSpec} {isActive ? '✓' : ''}
                                </button>
                            );
                        })}
                    </div>
                </div>
            </div>

            {/* 🔥 ПРАВИЙ СТОВПЕЦЬ: ПОШУК ТА СПИСОК (Розтягується на весь вільний простір) */}
            <div className="flex-1 min-w-0 flex flex-col gap-8 w-full">

                <Input
                    inputSize="lg"
                    placeholder="🔍 Пошук працівника..."
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    className="bg-[#1c1c1e] border-[#2c2c2e] focus:bg-[#2c2c2e] rounded-[24px]"
                />

                <div className="flex flex-col gap-5 pb-10">
                    {filteredWorkers.map((w: WorkerInfo) => {
                        if (!w || !w.id) return null;
                        const att = attendance[w.id] || { isPresent: true, hours: 9, minutes: 0, absence_reason: null };
                        const specLabel = getWorkerSpec(w);

                        let statusText = att.isPresent ? 'Є' : 'ПРОГУЛ';
                        let statusClasses = att.isPresent ? 'bg-[#10b981] text-black border-[#10b981]' : 'bg-red-500/10 text-red-500 border-red-500/50';

                        if (!att.isPresent) {
                            const reasonData = ABSENCE_FILTERS.find(f => f.id === (att.absence_reason || 'truancy'));
                            if (reasonData) {
                                statusText = reasonData.label.toUpperCase();
                                statusClasses = `${reasonData.bg} ${reasonData.color} ${reasonData.border}`;
                            }
                        }

                        return (
                            <div key={w.id} className={`flex items-center justify-between p-6 pl-8 rounded-[32px] border shadow-sm transition-all ${att.isPresent ? 'bg-[#1c1c1e] border-[#2c2c2e]' : 'bg-[#1c1c1e]/50 border-red-500/30'}`}>

                                <div className="flex flex-col min-w-0 pr-6 flex-1">
                                    <span className={`text-[22px] font-black truncate leading-tight ${att.isPresent ? 'text-white' : 'text-[#8e8e93]'}`}>{w.full_name}</span>
                                    <span className={`text-[13px] font-bold uppercase tracking-widest mt-2 ${att.isPresent ? 'text-[#eab308]' : 'text-[#52525b]'}`}>{specLabel}</span>
                                </div>

                                <div className="flex items-center gap-5 shrink-0">
                                    {att.isPresent && (
                                        <div className="flex items-center bg-black/50 rounded-[20px] p-2 border border-[#3a3a3c]">
                                            <input type="text" inputMode="numeric" pattern="[0-9]*" value={att.hours} onChange={(e) => handleHoursChange(w.id, e.target.value)} onBlur={() => handleHoursBlur(w.id)} className="w-14 h-12 bg-transparent text-center text-[22px] font-black text-white outline-none" />
                                            <span className="text-[#a1a1aa] font-black text-xl">:</span>
                                            <select value={att.minutes} onChange={(e) => handleMinutesChange(w.id, parseInt(e.target.value))} className="w-16 h-12 bg-transparent text-center text-[22px] font-black text-white outline-none appearance-none cursor-pointer">
                                                <option value={0}>00</option><option value={15}>15</option><option value={30}>30</option><option value={45}>45</option>
                                            </select>
                                        </div>
                                    )}

                                    {/* 🔥 КНОПКИ ПОМІНЯЛИ МІСЦЯМИ */}
                                    {/* 1. Синя кнопка "Інфо" тепер ЗЛІВА від статусу */}
                                    <button onClick={() => setInfoModalWorker(w)} className="flex items-center justify-center w-[56px] h-[56px] rounded-full bg-[#0a84ff]/10 text-[#0a84ff] border border-[#0a84ff]/30 hover:bg-[#0a84ff]/20 transition-colors shrink-0 ml-2">
                                        <svg xmlns="http://www.w3.org/2000/svg" width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"></circle><path d="M12 16v-4"></path><path d="M12 8h.01"></path></svg>
                                    </button>

                                    {/* 2. Кнопка статусу (Присутній/Відсутній) тепер на САМОМУ КРАЮ справа */}
                                    <button
                                        onClick={() => {
                                            if (att.isPresent && onRequireAbsenceReason) onRequireAbsenceReason(w);
                                            else toggleAttendance(w.id);
                                        }}
                                        className={`w-[140px] h-[56px] rounded-[20px] text-[16px] font-black uppercase tracking-wider transition-transform active:scale-95 border ${statusClasses}`}
                                    >
                                        {statusText}
                                    </button>
                                </div>
                            </div>
                        );
                    })}
                </div>
            </div>

            {/* МОДАЛКА */}
            {infoModalWorker && createPortal(
                <div className="fixed inset-0 bg-black/85 backdrop-blur-sm z-[999999] flex justify-center items-center p-5">
                    <div className="bg-[#1c1c1e] p-10 rounded-[36px] w-full max-w-[420px] border border-[#2c2c2e] text-center shadow-2xl animate-fade-in">
                        <div className="text-7xl mb-6">👤</div>
                        <h2 className="text-white mb-3 text-3xl font-black uppercase tracking-wider">{infoModalWorker.full_name}</h2>
                        <p className="text-[#eab308] text-[16px] mb-2 font-bold uppercase tracking-widest">{getWorkerSpec(infoModalWorker)}</p>
                        <p className="text-[#8e8e93] text-[16px] mb-10 font-bold tracking-widest">ID: {infoModalWorker.unique_code}</p>

                        <div className="flex flex-col gap-4">
                            <button onClick={() => setInfoModalWorker(null)} className="w-full py-5 bg-[#2c2c2e] text-white border-none rounded-2xl text-[16px] font-black uppercase tracking-widest cursor-pointer active:scale-95 transition-transform hover:bg-[#3a3a3c]">Закрити</button>
                            <button onClick={() => { if(window.confirm(`⚠️ Ви дійсно хочете видалити працівника ${infoModalWorker.full_name}?`)) { deleteWorker(infoModalWorker.id, true); } }} className="w-full py-5 bg-red-500/10 text-red-500 border border-red-500/30 rounded-2xl text-[16px] font-black uppercase tracking-widest cursor-pointer active:scale-95 transition-transform hover:bg-red-500/20">🗑️ Видалити</button>
                        </div>
                    </div>
                </div>, document.body
            )}
        </div>
    );
}