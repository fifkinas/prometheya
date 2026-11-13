import { CalendarDays } from 'lucide-react';

import { Card } from '@/components/ui';

import ProductionPanel, { type ProductionTab } from './ProductionPanel';

interface ProductionSectionProps {
    attDate: string;
    setAttDate: (date: string) => void;
    canManage: boolean;
    canCorrect: boolean;
    canErase: boolean;
    /** «Р-27d» 3d-3: the section's tab this is; the date is drawn only where a day is read. */
    tab?: ProductionTab | undefined;
    onOpenScheme?: (() => void) | undefined;
    isProgrammer?: boolean;
}

/**
 * «Виробництво» as a section of its own («КЯ-4», 25.10.2026); since «Р-27d»
 * 3d-3 each of its tabs is one of the section's, for everybody who reads the
 * floor.
 *
 * For a reader of the floor who does not open «Огляд» — «Старший», whose
 * bundle opens this one section: the same panel «Огляд» draws, under the same
 * «Дані за день», so a pack found faulty yesterday is a date away.
 */
export default function ProductionSection({
    attDate,
    setAttDate,
    canManage,
    canCorrect,
    canErase,
    tab,
    onOpenScheme,
    isProgrammer = false,
}: ProductionSectionProps) {
    // «Графіки» picks its own range and «Столи» reads no day.
    const readsDay = tab === undefined || tab === 'flow' || tab === 'people' || tab === 'reconcile';
    return (
        <div className="flex flex-col gap-4">
            {readsDay && (
                <Card padding="md">
                    <label className="flex min-w-0 max-w-full flex-col gap-2 sm:max-w-[280px]">
                        <span className="flex items-center gap-2 text-sm font-semibold text-ink">
                            <CalendarDays size={16} aria-hidden="true" />
                            Дані за день
                        </span>
                        <input
                            type="date"
                            value={attDate}
                            onChange={(e) => setAttDate(e.target.value)}
                            className="min-w-0 max-w-full rounded-lg border border-line-strong bg-surface-raised/50 px-4 py-3 text-sm font-semibold text-ink shadow-sm outline-none transition-colors focus:border-accent"
                        />
                    </label>
                </Card>
            )}
            <ProductionPanel
                attDate={attDate}
                canManage={canManage}
                canCorrect={canCorrect}
                canErase={canErase}
                tab={tab}
                onOpenScheme={onOpenScheme}
                isProgrammer={isProgrammer}
            />
        </div>
    );
}
