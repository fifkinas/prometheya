import { Button, Modal } from '@/components/ui';
import { getWorkerSpec } from '@/TabletApp/components/useForemanDashboard';

interface AdvancedFiltersModalProps {
    isOpen: boolean;
    onClose: () => void;
    availableSpecs: string[];
    activeFilters: Record<string, boolean>;
    toggleFilter: (spec: string) => void;
}

export default function AdvancedFiltersModal({
    isOpen,
    onClose,
    availableSpecs,
    activeFilters,
    toggleFilter,
}: AdvancedFiltersModalProps) {
    return (
        <Modal
            isOpen={isOpen}
            onClose={onClose}
            title="Розширені фільтри"
            size="md"
            className="max-w-[460px]"
            footer={
                <Button
                    variant="secondary"
                    size="lg"
                    onClick={onClose}
                    className="w-full border-transparent bg-surface-raised text-ink hover:bg-line-strong"
                >
                    ГОТОВО
                </Button>
            }
        >
            <div className="scrollbar-hide flex max-h-[50vh] flex-wrap gap-2.5 overflow-y-auto pr-2">
                {availableSpecs.map((spec: string) => {
                    const isActive = activeFilters[spec];
                    const translatedSpec = getWorkerSpec({ specialization: spec });
                    return (
                        <button
                            key={spec}
                            type="button"
                            // aria-pressed, because this is a state toggle rather than an ordinary
                            // button: without it a screen reader announces only the post name
                            // and never says whether the filter is on.
                            aria-pressed={isActive}
                            onClick={() => toggleFilter(spec)}
                            className={`rounded-xl border px-4 py-2.5 text-[13px] font-bold tracking-wide transition-all focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ${isActive ? 'border-accent/40 bg-accent/10 text-accent-text' : 'border-transparent bg-surface-raised text-ink-muted hover:bg-line-strong hover:text-ink'}`}
                        >
                            {translatedSpec} {isActive && <span aria-hidden="true">✓</span>}
                        </button>
                    );
                })}
            </div>
        </Modal>
    );
}
