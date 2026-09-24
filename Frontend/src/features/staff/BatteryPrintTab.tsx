import { useState } from 'react';

import { Button, Input, Select } from '@/components/ui';
import type { BatteryLabelKind, PrintableBattery } from '@/api/staff.api';
import BatterySmallPrintForm from '@/features/staff/BatterySmallPrintForm';
import BatterySpecPrintForm from '@/features/staff/BatterySpecPrintForm';
import { BATTERY_LABEL_SIZES, batterySizeHint } from '@/features/staff/batteryLabelSizes';
import { groupByMaker, matchesQuery } from '@/lib/batteryMakers';

/**
 * One «Батареї» tab for both battery stickers («Р-19», owner 20.09.2026).
 *
 * The small (65 × 20) and the big (58 × 40) sticker used to be two tabs, and
 * which one a battery takes was something the person printing had to
 * remember. Now the battery is picked once, and the size is offered from its
 * card (`preferred_label_kind`). A card that does not say gets no size
 * preselected — the tab asks, and says where the choice can be made for good,
 * rather than guessing one and printing a roll of the wrong sticker.
 *
 * The size is re-read from the card on every pick, the way the role is on the
 * worker tab: a size changed by hand for one battery must not ride along to
 * the next. Changing it here never changes the card.
 *
 * The two label kinds, their printers and their queues are untouched: this
 * tab only chooses which of the two forms is drawn, and so which kind is queued.
 *
 * The dropdown is filed under cell makers by the catalogue's own rule
 * (`groupByMaker`, «Р-3») and narrowed by a search over the article, the cell
 * code and the maker — the plant's articles differ in the middle, which is
 * the part a person cannot find by scrolling.
 */
export default function BatteryPrintTab({ batteries }: { batteries: PrintableBattery[] }) {
    const [batteryId, setBatteryId] = useState('');
    const [size, setSize] = useState<BatteryLabelKind | null>(null);
    const [query, setQuery] = useState('');

    const battery = batteries.find((b) => String(b.id) === batteryId);

    // The picked battery stays in the list whatever the search says: a search
    // typed after the pick must not empty the dropdown above the form it drives.
    const shown = batteries.filter(
        (b) =>
            String(b.id) === batteryId ||
            matchesQuery(query, [b.name, b.cell_code, b.manufacturer]),
    );
    const groups = groupByMaker(shown, (b) => b.manufacturer);
    // One heading over the whole list tells nothing apart, so headings are
    // drawn only when there are at least two makers to tell apart.
    const grouped = groups.length > 1;
    const options = groups.flatMap((group) =>
        group.items.map((b) => ({
            value: String(b.id),
            label: b.name,
            ...(grouped ? { group: group.maker } : {}),
        })),
    );

    const pickBattery = (id: string) => {
        setBatteryId(id);
        const picked = batteries.find((b) => String(b.id) === id);
        setSize(picked?.preferred_label_kind ?? null);
    };

    return (
        <div className="flex flex-col gap-4">
            <Input
                label="Пошук батареї"
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Артикул, код елемента або виробник"
            />
            <Select
                label="Батарея"
                placeholder="Оберіть батарею"
                value={batteryId}
                onChange={(e) => pickBattery(e.target.value)}
                options={options}
            />
            {shown.length === 0 && (
                <p className="text-sm text-ink-muted">
                    За запитом «{query.trim()}» батарей немає. Спробуйте частину артикула або код
                    елемента.
                </p>
            )}

            {battery && (
                <div>
                    <span
                        id="battery-size-label"
                        className="mb-2 block text-sm font-medium text-ink-muted"
                    >
                        Розмір наклейки
                    </span>
                    <div role="group" aria-labelledby="battery-size-label" className="flex gap-2">
                        {BATTERY_LABEL_SIZES.map((option) => (
                            <Button
                                key={option.kind}
                                type="button"
                                size="sm"
                                variant={size === option.kind ? 'primary' : 'outline'}
                                aria-pressed={size === option.kind}
                                onClick={() => setSize(option.kind)}
                            >
                                {option.label}
                            </Button>
                        ))}
                    </div>
                    <p className="mt-2 text-sm text-ink-muted">
                        {batterySizeHint(battery.preferred_label_kind ?? null)}
                    </p>
                </div>
            )}

            {battery && size === 'battery_small' && (
                <BatterySmallPrintForm key={battery.id} battery={battery} />
            )}
            {battery && size === 'battery_spec' && (
                <BatterySpecPrintForm key={battery.id} battery={battery} />
            )}
        </div>
    );
}
