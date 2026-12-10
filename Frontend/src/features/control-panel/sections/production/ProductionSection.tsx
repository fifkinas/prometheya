import { CalendarDays } from 'lucide-react';

import { Card, DateField } from '@/components/ui';

import ProductionPanel, { type ProductionTab } from './ProductionPanel';

interface ProductionSectionProps {
    attDate: string;
    setAttDate: (date: string) => void;
    canManage: boolean;
    /** «Я-20»: a table's card offers «Поставити пристрій…» with manage_devices. */
    canManageDevices?: boolean;
    canCorrect: boolean;
    /** manage_pay_rates: the balance reset moves the premium («БХ-2a» review). */
    canManageRates: boolean;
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
    canManageDevices = false,
    canCorrect,
    canManageRates,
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
                    <div className="min-w-0 max-w-full sm:max-w-[280px]">
                        <DateField
                            label={
                                <>
                                    <CalendarDays size={16} aria-hidden="true" />
                                    Дані за день
                                </>
                            }
                            labelClassName="flex items-center gap-2 text-sm font-semibold text-ink"
                            inputSize="sm"
                            value={attDate}
                            onChange={(iso) => setAttDate(iso ?? '')}
                        />
                    </div>
                </Card>
            )}
            <ProductionPanel
                attDate={attDate}
                canManage={canManage}
                canManageDevices={canManageDevices}
                canCorrect={canCorrect}
                canManageRates={canManageRates}
                canErase={canErase}
                tab={tab}
                onOpenScheme={onOpenScheme}
                isProgrammer={isProgrammer}
            />
        </div>
    );
}
