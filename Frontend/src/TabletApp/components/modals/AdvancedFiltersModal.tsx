import { Button, Modal, Switch } from '@/components/ui';
import { getWorkerSpec } from '@/lib/roles';
import {
    MACRO_CATS,
    chipBase,
    chipIdle,
    chipSelected,
} from '@/TabletApp/components/tabs/rosterFilters';

interface AdvancedFiltersModalProps {
    isOpen: boolean;
    onClose: () => void;
    availableSpecs: string[];
    activeFilters: Record<string, boolean>;
    toggleFilter: (spec: string) => void;
    /**
     * The rail's own controls, drawn here only below `md`.
     *
     * «Л-3»: on a phone the 240px filter rail is `hidden`, so without these
     * two sections the status switches and the post groups exist on the
     * tablet and nowhere else — and a roster narrowed from somewhere the
     * foreman cannot reach is the defect this screen already carries a
     * counter line for.
     */
    showPresent: boolean;
    showAbsent: boolean;
    setShowPresent: (next: boolean) => void;
    setShowAbsent: (next: boolean) => void;
    presentCount: number;
    absentCount: number;
    categorySpecs: Record<string, string[]>;
    isCategoryActive: (catKey: string) => boolean;
    toggleCategory: (catKey: string) => void;
    /**
     * Everything that can quietly shorten the roster, undone in one tap.
     *
     * It used to be a button on the list itself, beside the «Показано N з M»
     * line, and the owner had it removed on 20.09.2026 («Р-4») — the attendance
     * screen is the densest thing a foreman touches in a morning, and a control
     * that does nothing on the ordinary day earns no room there. The way back is
     * where the way in is: undefined when nothing is narrowing, so the sheet
     * draws no reset over an untouched roster.
     */
    resetFilters?: (() => void) | undefined;
}

export default function AdvancedFiltersModal({
    isOpen,
    onClose,
    availableSpecs,
    activeFilters,
    toggleFilter,
    showPresent,
    showAbsent,
    setShowPresent,
    setShowAbsent,
    presentCount,
    absentCount,
    categorySpecs,
    isCategoryActive,
    toggleCategory,
    resetFilters,
}: AdvancedFiltersModalProps) {
    return (
        <Modal
            isOpen={isOpen}
            onClose={onClose}
            title="Фільтри"
            size="md"
            placement="bottom"
            className="max-w-[460px]"
            footer={
                <div className="flex flex-wrap items-center justify-between gap-2">
                    {resetFilters ? (
                        <Button
                            variant="secondary"
                            size="lg"
                            onClick={() => {
                                resetFilters();
                                onClose();
                            }}
                        >
                            Скинути фільтри
                        </Button>
                    ) : (
                        <span />
                    )}
                    <Button variant="secondary" size="lg" onClick={onClose}>
                        Готово
                    </Button>
                </div>
            }
        >
            {/* One scroller for the sheet, not one per section: the inner
                `max-h-[50vh]` the post chips used to carry made a second
                scroll area inside a sheet that already scrolls, and a thumb
                landing on the wrong one moved nothing. */}
            <div className="scrollbar-hide flex max-h-[80vh] flex-col gap-5 overflow-y-auto pr-2">
                <div className="flex flex-col gap-2 md:hidden">
                    <span className="overline pl-1">Статус</span>
                    <Switch
                        checked={showPresent}
                        onChange={setShowPresent}
                        label={
                            <>
                                Присутні <span className="tnum text-ink-muted">{presentCount}</span>
                            </>
                        }
                        className="min-h-11 rounded-md bg-surface-raised px-3 py-2"
                    />
                    <Switch
                        checked={showAbsent}
                        onChange={setShowAbsent}
                        label={
                            <>
                                Відсутні <span className="tnum text-ink-muted">{absentCount}</span>
                            </>
                        }
                        className="min-h-11 rounded-md bg-surface-raised px-3 py-2"
                    />
                </div>

                <div className="flex flex-col gap-2 md:hidden">
                    <span className="overline pl-1">Групи посад</span>
                    <div className="flex flex-row flex-wrap gap-2">
                        {/* Only the groups somebody on this roster belongs to —
                            an empty group renders in the same grey as one that
                            is switched off and swallows the tap. */}
                        {MACRO_CATS.filter((cat) => (categorySpecs[cat.key]?.length ?? 0) > 0).map(
                            (cat) => {
                                const isActive = isCategoryActive(cat.key);
                                return (
                                    <button
                                        key={cat.key}
                                        type="button"
                                        aria-pressed={isActive}
                                        onClick={() => toggleCategory(cat.key)}
                                        className={`${chipBase} ${isActive ? chipSelected : chipIdle}`}
                                    >
                                        {cat.label}
                                    </button>
                                );
                            },
                        )}
                    </div>
                </div>

                <div className="flex flex-col gap-2">
                    <span className="overline pl-1 md:hidden">Окремі посади</span>
                    <div className="flex flex-wrap gap-2.5">
                        {availableSpecs.map((spec: string) => {
                            // activeFilters blocks rather than admits (useForemanStore):
                            // a post nobody has touched is shown, so its chip is on.
                            const isActive = activeFilters[spec] !== false;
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
                                    className={`rounded-md border px-4 py-2.5 text-sm font-semibold transition-colors duration-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ${isActive ? 'border-accent/40 bg-accent/10 text-accent-text' : 'border-transparent bg-surface-raised text-ink-muted hover:bg-line-strong hover:text-ink'}`}
                                >
                                    {translatedSpec}
                                </button>
                            );
                        })}
                    </div>
                </div>
            </div>
        </Modal>
    );
}
