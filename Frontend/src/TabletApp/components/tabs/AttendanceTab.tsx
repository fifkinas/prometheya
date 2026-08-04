import type { WorkerInfo } from '@/types';
import { getWorkerSpec } from '@/TabletApp/components/useForemanDashboard';
import { createPortal } from 'react-dom';
import { useForemanStore } from '@/store/useForemanStore';
import { Input } from '@/components/ui/Input';
import { Button } from '@/components/ui/Button';

const ABSENCE_FILTERS = [
    { id: 'sick', label: 'Лікарняний', color: 'text-blue-400', border: 'border-blue-500/50', bg: 'bg-blue-500/10' },
    { id: 'vacation', label: 'Відпустка', color: 'text-emerald-500', border: 'border-emerald-500/50', bg: 'bg-emerald-500/10' },
    { id: 'personal', label: 'За свій рах.', color: 'text-yellow-500', border: 'border-yellow-500/50', bg: 'bg-yellow-500/10' },
    { id: 'truancy', label: 'Прогул', color: 'text-red-500', border: 'border-red-500/50', bg: 'bg-red-500/10' }
];

export default function AttendanceTab({ attendance, filteredWorkers, availableSpecs, toggleAttendance, handleHoursChange, handleHoursBlur, handleMinutesChange, deleteWorker, onRequireAbsenceReason }: any) {
    const { showPresent, setShowPresent, showAbsent, setShowAbsent, activeFilters, toggleFilter, searchQuery, setSearchQuery, infoModalWorker, setInfoModalWorker } = useForemanStore();

    return (
        <div className="w-full flex flex-col lg:flex-row gap-5 items-start">

            {/* Filters Section (Sticky Desktop, Horizontal Scroll Mobile) */}
            <div className="w-full lg:w-[240px] shrink-0 flex flex-col gap-4 lg:sticky lg:top-6">

                <div className="flex flex-col gap-2 bg-[#1c1c1e] p-4 rounded-2xl border border-[#2c2c2e]">
                    <h3 className="text-[#8e8e93] text-[11px] font-bold uppercase tracking-wider mb-1 hidden lg:block">Статус</h3>
                    <div className="flex lg:flex-col gap-2">
                        <Button
                            variant={showPresent ? 'success' : 'secondary'}
                            size="sm"
                            onClick={() => setShowPresent(!showPresent)}
                            className={`flex-1 lg:w-full font-bold ${!showPresent ? '!bg-[#2c2c2e] !text-[#8e8e93] border-transparent' : ''}`}
                        >
                            Присутні
                        </Button>
                        <Button
                            variant={showAbsent ? 'danger' : 'secondary'}
                            size="sm"
                            onClick={() => setShowAbsent(!showAbsent)}
                            className={`flex-1 lg:w-full font-bold ${!showAbsent ? '!bg-[#2c2c2e] !text-[#8e8e93] border-transparent' : ''}`}
                        >
                            Відсутні
                        </Button>
                    </div>
                </div>

                <div className="bg-[#1c1c1e] p-4 rounded-2xl border border-[#2c2c2e]">
                    <h3 className="text-[#8e8e93] text-[11px] font-bold uppercase tracking-wider mb-2">Посади</h3>
                    <div className="flex flex-row lg:flex-col flex-nowrap gap-2 overflow-x-auto lg:overflow-visible pb-1 lg:pb-0 scrollbar-hide">
                        {availableSpecs.map((spec: string) => {
                            const isActive = activeFilters[spec] !== false;
                            const translatedSpec = getWorkerSpec({ specialization: spec });
                            return (
                                <Button
                                    key={spec}
                                    variant={isActive ? 'primary' : 'ghost'}
                                    size="sm"
                                    onClick={() => toggleFilter(spec)}
                                    className={`justify-between text-left border ${isActive ? '!bg-[#eab308]/10 !text-[#eab308] border-[#eab308]/40' : '!text-[#8e8e93] border-transparent hover:!bg-[#2c2c2e] hover:!text-white'}`}
                                >
                                    <span>{translatedSpec}</span>
                                    {isActive && <span className="text-[#eab308]">✓</span>}
                                </Button>
                            );
                        })}
                    </div>
                </div>
            </div>

            {/* Workers List Area */}
            <div className="flex-1 min-w-0 flex flex-col gap-4 w-full">
                <div className="sticky top-0 z-10 bg-black py-2 lg:py-0 lg:static">
                    <Input
                        inputSize="md"
                        placeholder="Пошук працівника..."
                        value={searchQuery}
                        onChange={(e) => setSearchQuery(e.target.value)}
                        className="bg-[#1c1c1e] border-[#2c2c2e] focus:border-[#0a84ff] focus:bg-[#2c2c2e] rounded-2xl shadow-sm text-sm"
                    />
                </div>

                {/* Compact List */}
                <div className="flex flex-col gap-2.5 pb-10">
                    {filteredWorkers.map((w: WorkerInfo) => {
                        if (!w || !w.id) return null;
                        const att = attendance[w.id] || { isPresent: true, hours: 9, minutes: 0, absence_reason: null };
                        const specLabel = getWorkerSpec(w);

                        let statusText = att.isPresent ? 'ПРИСУТНІЙ' : 'ВІДСУТНІЙ';
                        // Динамические классы для специфических статусов отсутствия
                        let customAbsenceClasses = '';

                        if (!att.isPresent) {
                            const reasonData = ABSENCE_FILTERS.find(f => f.id === (att.absence_reason || 'truancy'));
                            if (reasonData) {
                                statusText = reasonData.label.toUpperCase();
                                customAbsenceClasses = `!${reasonData.bg} !${reasonData.color} !border-transparent`;
                            }
                        }

                        return (
                            <div key={w.id} className={`flex flex-col sm:flex-row items-start sm:items-center justify-between p-3 sm:px-4 sm:py-3 rounded-2xl border transition-all ${att.isPresent ? 'bg-[#1c1c1e] border-[#2c2c2e]' : 'bg-[#1c1c1e]/40 border-red-500/20'}`}>

                                {/* Info Section (С отступом слева pl-3) */}
                                <div className="flex flex-col min-w-0 flex-1 w-full sm:w-auto pl-2 sm:pl-3 border-l-2 border-[#3a3a3c]">
                                    <div className="flex justify-between items-center w-full">
                                        <span className={`text-[15px] font-bold truncate ${att.isPresent ? 'text-white' : 'text-[#8e8e93]'}`}>{w.full_name}</span>
                                        {/* Mobile Info Button */}
                                        <Button
                                            variant="secondary"
                                            size="icon"
                                            onClick={() => setInfoModalWorker(w)}
                                            className="sm:hidden !w-7 !h-7 text-[#a1a1aa] ml-2 shrink-0"
                                        >
                                            <svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"></circle><path d="M12 16v-4"></path><path d="M12 8h.01"></path></svg>
                                        </Button>
                                    </div>
                                    <span className={`text-[11px] font-bold uppercase tracking-wider mt-0.5 ${att.isPresent ? 'text-[#eab308]' : 'text-[#52525b]'}`}>{specLabel}</span>
                                </div>

                                {/* Controls Section */}
                                <div className="flex items-center justify-between sm:justify-end gap-3 w-full sm:w-auto shrink-0 mt-3 sm:mt-0">
                                    {att.isPresent && (
                                        <div className="flex items-center justify-center bg-[#09090b] rounded-xl px-2 py-1 border border-[#3a3a3c] shadow-inner h-[40px]">
                                            <input type="text" inputMode="numeric" pattern="[0-9]*" value={att.hours} onChange={(e) => handleHoursChange(w.id, e.target.value)} onBlur={() => handleHoursBlur(w.id)} className="w-10 h-full bg-transparent text-center text-[16px] font-bold text-white outline-none" />
                                            <span className="text-[#8e8e93] font-bold text-sm">:</span>
                                            <select value={att.minutes} onChange={(e) => handleMinutesChange(w.id, parseInt(e.target.value))} className="w-12 h-full bg-transparent text-center text-[16px] font-bold text-white outline-none appearance-none cursor-pointer">
                                                <option value={0}>00</option><option value={15}>15</option><option value={30}>30</option><option value={45}>45</option>
                                            </select>
                                        </div>
                                    )}

                                    {/* Desktop Info Button */}
                                    <Button
                                        variant="ghost"
                                        size="icon"
                                        onClick={() => setInfoModalWorker(w)}
                                        className="hidden sm:flex !w-10 !h-10 bg-transparent text-[#71717a] hover:!bg-[#2c2c2e] hover:!text-white shrink-0"
                                    >
                                        <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"></circle><path d="M12 16v-4"></path><path d="M12 8h.01"></path></svg>
                                    </Button>

                                    {/* Action Button */}
                                    <Button
                                        variant={att.isPresent ? 'success' : 'danger'}
                                        size="sm"
                                        onClick={() => {
                                            if (att.isPresent && onRequireAbsenceReason) onRequireAbsenceReason(w);
                                            else toggleAttendance(w.id);
                                        }}
                                        className={`flex-1 sm:flex-none sm:w-[130px] !h-10 text-[12px] font-bold tracking-wide ${customAbsenceClasses}`}
                                    >
                                        {statusText}
                                    </Button>
                                </div>
                            </div>
                        );
                    })}
                </div>
            </div>

            {/* Info Modal */}
            {infoModalWorker && createPortal(
                <div className="fixed inset-0 bg-black/85 backdrop-blur-sm z-[999999] flex justify-center items-center p-4">
                    <div className="bg-[#1c1c1e] p-6 rounded-[24px] w-full max-w-[340px] border border-[#2c2c2e] text-center shadow-2xl animate-fade-in">
                        <div className="text-5xl mb-3">👤</div>
                        <h2 className="text-white mb-1 text-lg font-bold">{infoModalWorker.full_name}</h2>
                        <p className="text-[#eab308] text-xs mb-1 font-bold uppercase tracking-wider">{getWorkerSpec(infoModalWorker)}</p>
                        <p className="text-[#8e8e93] text-xs mb-6 font-medium">ID: {infoModalWorker.unique_code}</p>
                        <div className="flex flex-col gap-2.5">
                            <Button variant="secondary" size="md" onClick={() => setInfoModalWorker(null)} className="w-full">
                                ЗАКРИТИ
                            </Button>
                            <Button
                                variant="danger"
                                size="md"
                                onClick={() => { if(window.confirm(`Видалити працівника ${infoModalWorker.full_name}?`)) { deleteWorker(infoModalWorker.id, true); } }}
                                className="w-full !bg-red-500/10 !text-red-500 border-transparent hover:!bg-red-500/20"
                            >
                                ВИДАЛИТИ ПРАЦІВНИКА
                            </Button>
                        </div>
                    </div>
                </div>, document.body
            )}
        </div>
    );
}