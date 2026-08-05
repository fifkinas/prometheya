import { createPortal } from 'react-dom';
import { Button } from '@/components/ui/Button';
import { getWorkerSpec } from '@/TabletApp/components/useForemanDashboard';

interface AdvancedFiltersModalProps {
    isOpen: boolean;
    onClose: () => void;
    availableSpecs: string[];
    activeFilters: Record<string, boolean>;
    toggleFilter: (spec: string) => void;
}

export default function AdvancedFiltersModal({ isOpen, onClose, availableSpecs, activeFilters, toggleFilter }: AdvancedFiltersModalProps) {
    if (!isOpen) return null;

    return createPortal(
        <div className="fixed inset-0 bg-black/85 backdrop-blur-sm z-[999999] flex justify-center items-center p-4" onClick={onClose}>
            <div className="bg-[#1c1c1e] p-6 sm:p-8 rounded-[24px] w-full max-w-[460px] border border-[#2c2c2e] shadow-2xl animate-fade-in" onClick={e => e.stopPropagation()}>
                <h2 className="text-white mb-6 text-2xl font-black tracking-wide text-center">Розширені фільтри</h2>
                <div className="flex flex-wrap gap-2.5 mb-8 max-h-[50vh] overflow-y-auto scrollbar-hide pr-2">
                    {availableSpecs.map((spec: string) => {
                        const isActive = activeFilters[spec] !== false;
                        const translatedSpec = getWorkerSpec({ specialization: spec });
                        return (
                            <button
                                key={spec}
                                onClick={() => toggleFilter(spec)}
                                className={`px-4 py-2.5 rounded-xl border text-[13px] font-bold tracking-wide transition-all ${isActive ? 'bg-[#eab308]/10 text-[#eab308] border-[#eab308]/40' : 'bg-[#2c2c2e] text-[#8e8e93] border-transparent hover:bg-[#3a3a3c] hover:text-white'}`}
                            >
                                {translatedSpec} {isActive && '✓'}
                            </button>
                        );
                    })}
                </div>
                <Button variant="secondary" size="lg" onClick={onClose} className="w-full text-white bg-[#2c2c2e] hover:bg-[#3a3a3c] border-transparent">
                    ГОТОВО
                </Button>
            </div>
        </div>,
        document.body
    );
}