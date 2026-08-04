import type { WorkerInfo } from '@/types';
import { getWorkerSpec } from '@/TabletApp/components/useForemanDashboard';
import { createPortal } from 'react-dom';
import { useForemanStore } from '@/store/useForemanStore';
import { Input } from '@/components/ui/Input';

const ABSENCE_FILTERS = [
    { id: 'sick', label: 'Лікарняний', color: 'text-blue-400', border: 'border-blue-500/50', bg: 'bg-blue-500/10' },
    { id: 'vacation', label: 'Відпустка', color: 'text-emerald-500', border: 'border-emerald-500/50', bg: 'bg-emerald-500/10' },
    { id: 'personal', label: 'За свій рах.', color: 'text-yellow-500', border: 'border-yellow-500/50', bg: 'bg-yellow-500/10' },
    { id: 'truancy', label: 'Прогул', color: 'text-red-500', border: 'border-red-500/50', bg: 'bg-red-500/10' }
];

export default function AttendanceTab({ attendance, filteredWorkers, availableSpecs, toggleAttendance, handleHoursChange, handleHoursBlur, handleMinutesChange, deleteWorker, onRequireAbsenceReason }: any) {
    const { showPresent, setShowPresent, showAbsent, setShowAbsent, activeFilters, toggleFilter, searchQuery, setSearchQuery, infoModalWorker, setInfoModalWorker } = useForemanStore();

    return (
        <div className="w-full flex flex-col lg:flex-row gap-6 lg:gap-8 items-start">

            {/* Filters Section */}
            <div className="w-full lg:w-[260px] shrink-0 flex flex-col gap-6 lg:sticky lg:top-6">

                {/* Status Toggle (Segmented control on mobile) */}
                <div className="flex flex-col gap-2 bg-[#1c1c1e] p-4 lg:p-6 rounded-2xl border border-[#2c2c2e]">
                    <h3 className="text-[#8e8e93] text-xs font-semibold uppercase tracking-wider mb-2 hidden lg:block">Статус</h3>
                    <div className="flex lg:flex-col gap-2">
                        <button onClick={() => setShowPresent(!showPresent)} className={`flex-1 lg:w-full py-3 rounded-xl text-sm font-semibold transition-all border ${showPresent ? 'bg-[#10b981]/10 text-[#10b981] border-[#10b981]/50' : 'bg-[#2c2c2e] text-[#8e8e93] border-transparent hover:text-white'}`}>
                            Присутні
                        </button>
                        <button onClick={() => setShowAbsent(!showAbsent)} className={`flex-1 lg:w-full py-3 rounded-xl text-sm font-semibold transition-all border ${showAbsent ? 'bg-red-500/10 text-red-500 border-red-500/50' : 'bg-[#2c2c2e] text-[#8e8e93] border-transparent hover:text-white'}`}>
                            Відсутні
                        </button>
                    </div>
                </div>

                {/* Role Chips (Horizontal scroll on mobile) */}
                <div className="bg-[#1c1c1e] p-4 lg:p-6 rounded-2xl border border-[#2c2c2e]">
                    <h3 className="text-[#8e8e93] text-xs font-semibold uppercase tracking-wider mb-3">Посади</h3>
                    <div className="flex flex-row lg:flex-row flex-nowrap lg:flex-wrap gap-2 overflow-x-auto lg:overflow-visible pb-2 lg:pb-0 scrollbar-hide">
                        {availableSpecs.map((spec: string) => {
                            const isActive = activeFilters[spec] !== false;
                            const translatedSpec = getWorkerSpec({ specialization: spec });
                            return (
                                <button key={spec} onClick={() => toggleFilter(spec)} className={`px-4 py-2 rounded-xl border text-xs font-semibold whitespace-nowrap transition-all ${isActive ? 'bg-[#eab308]/10 text-[#eab308] border-[#eab308]/50' : 'bg-[#2c2c2e] text-[#8e8e93] border-transparent hover:bg-[#3a3a3c] hover:text-white'}`}>
                                    {translatedSpec} {isActive && '✓'}
                                </button>
                            );
                        })}
                    </div>
                </div>
            </div>

            {/* Workers List Area */}
            <div className="flex-1 min-w-0 flex flex-col gap-6 w-full">
                {/* Search */}
                <div className="sticky top-0 z-10 bg-black pt-2 pb-4 lg:py-0 lg:static">
                    <Input
                        inputSize="md"
                        placeholder="Пошук працівника..."
                        value={searchQuery}
                        onChange={(e) => setSearchQuery(e.target.value)}
                        className="bg-[#1c1c1e] border-[#2c2c2e] focus:border-[#0a84ff] focus:bg-[#2c2c2e] rounded-2xl"
                    />
                </div>

                {/* List */}
                <div className="flex flex-col gap-3 pb-10">
                    {filteredWorkers.map((w: WorkerInfo) => {
                        if (!w || !w.id) return null;
                        const att = attendance[w.id] || { isPresent: true, hours: 9, minutes: 0, absence_reason: null };
                        const specLabel = getWorkerSpec(w);

                        let statusText = att.isPresent ? 'Є' : 'Відсутній';
                        let statusClasses = att.isPresent ? 'bg-[#10b981] text-black border-transparent' : 'bg-red-500/10 text-red-500 border-red-500/30';
                        if (!att.isPresent) {
                            const reasonData = ABSENCE_FILTERS.find(f => f.id === (att.absence_reason || 'truancy'));
                            if (reasonData) {
                                statusText = reasonData.label;
                                statusClasses = `${reasonData.bg} ${reasonData.color} border border-transparent`;
                            }
                        }

                        return (
                            <div key={w.id} className={`flex flex-col sm:flex-row items-start sm:items-center justify-between p-4 sm:p-5 rounded-2xl border transition-all ${att.isPresent ? 'bg-[#1c1c1e] border-[#2c2c2e]' : 'bg-[#1c1c1e]/60 border-red-500/20'}`}>

                                {/* Info Section */}
                                <div className="flex flex-col min-w-0 pr-4 flex-1 mb-4 sm:mb-0 w-full sm:w-auto">
                                    <div className="flex justify-between items-center w-full">
                                        <span className={`text-base font-semibold truncate ${att.isPresent ? 'text-white' : 'text-[#8e8e93]'}`}>{w.full_name}</span>
                                        {/* Info Button (Mobile optimized location) */}
                                        <button onClick={() => setInfoModalWorker(w)} className="sm:hidden flex items-center justify-center w-8 h-8 rounded-full bg-[#2c2c2e] text-[#0a84ff] ml-2 shrink-0">
                                            <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"></circle><path d="M12 16v-4"></path><path d="M12 8h.01"></path></svg>
                                        </button>
                                    </div>
                                    <span className={`text-xs font-medium uppercase tracking-wide mt-1 ${att.isPresent ? 'text-[#eab308]' : 'text-[#52525b]'}`}>{specLabel}</span>
                                </div>

                                {/* Controls Section */}
                                <div className="flex items-center gap-2 w-full sm:w-auto shrink-0">
                                    {att.isPresent && (
                                        <div className="flex flex-1 sm:flex-none items-center justify-center bg-[#2c2c2e] rounded-xl p-1 border border-[#3a3a3c]">
                                            <input type="text" inputMode="numeric" pattern="[0-9]*" value={att.hours} onChange={(e) => handleHoursChange(w.id, e.target.value)} onBlur={() => handleHoursBlur(w.id)} className="w-12 h-10 bg-transparent text-center text-lg font-semibold text-white outline-none" />
                                            <span className="text-[#8e8e93] font-semibold text-lg">:</span>
                                            <select value={att.minutes} onChange={(e) => handleMinutesChange(w.id, parseInt(e.target.value))} className="w-14 h-10 bg-transparent text-center text-lg font-semibold text-white outline-none appearance-none cursor-pointer">
                                                <option value={0}>00</option><option value={15}>15</option><option value={30}>30</option><option value={45}>45</option>
                                            </select>
                                        </div>
                                    )}

                                    {/* Desktop Info Button */}
                                    <button onClick={() => setInfoModalWorker(w)} className="hidden sm:flex items-center justify-center w-12 h-12 rounded-xl bg-[#2c2c2e] text-[#0a84ff] hover:bg-[#3a3a3c] transition-colors shrink-0">
                                        <svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"></circle><path d="M12 16v-4"></path><path d="M12 8h.01"></path></svg>
                                    </button>

                                    {/* Toggle Button */}
                                    <button
                                        onClick={() => {
                                            if (att.isPresent && onRequireAbsenceReason) onRequireAbsenceReason(w);
                                            else toggleAttendance(w.id);
                                        }}
                                        className={`flex-1 sm:flex-none sm:w-[120px] h-12 rounded-xl text-sm font-semibold transition-transform active:scale-95 ${statusClasses}`}
                                    >
                                        {statusText}
                                    </button>
                                </div>
                            </div>
                        );
                    })}
                </div>
            </div>

            {/* Info Modal */}
            {infoModalWorker && createPortal(
                <div className="fixed inset-0 bg-black/85 backdrop-blur-sm z-[999999] flex justify-center items-center p-5">
                    <div className="bg-[#1c1c1e] p-8 rounded-3xl w-full max-w-[380px] border border-[#2c2c2e] text-center shadow-2xl animate-fade-in">
                        <div className="text-6xl mb-4">👤</div>
                        <h2 className="text-white mb-2 text-xl font-semibold">{infoModalWorker.full_name}</h2>
                        <p className="text-[#eab308] text-sm mb-1 font-medium">{getWorkerSpec(infoModalWorker)}</p>
                        <p className="text-[#8e8e93] text-sm mb-8 font-medium">ID: {infoModalWorker.unique_code}</p>
                        <div className="flex flex-col gap-3">
                            <button onClick={() => setInfoModalWorker(null)} className="w-full py-4 bg-[#2c2c2e] text-white border-none rounded-xl text-sm font-semibold cursor-pointer active:scale-95 transition-transform hover:bg-[#3a3a3c]">ЗАКРИТИ</button>
                            <button onClick={() => { if(window.confirm(`Видалити працівника ${infoModalWorker.full_name}?`)) { deleteWorker(infoModalWorker.id, true); } }} className="w-full py-4 bg-red-500/10 text-red-500 border border-transparent rounded-xl text-sm font-semibold cursor-pointer active:scale-95 transition-transform hover:bg-red-500/20">ВИДАЛИТИ ПРАЦІВНИКА</button>
                        </div>
                    </div>
                </div>, document.body
            )}
        </div>
    );
}