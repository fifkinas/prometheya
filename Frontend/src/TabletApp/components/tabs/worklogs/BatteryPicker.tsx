import { useState, useMemo } from 'react';
import { BatteryCharging } from 'lucide-react';
import type { BatteryOption } from '@/types';
import { Button, EmptyState } from '@/components/ui';
import BatteryName from '@/components/BatteryName';

/**
 * The group a card with no manufacturer falls into.
 *
 * A manufacturer's name is never blank in the dictionary
 * (`ck_cell_manufacturers_name_not_blank`), so the empty string is free to
 * stand for «this card has none» — and the filter stays one equality instead
 * of a null branch beside it.
 */
const NO_MANUFACTURER = '';

/** No filter at all — the «Усі» chip, and the initial state. */
const ALL = null;

interface BatteryPickerProps {
    batteries: BatteryOption[];
    selectedId: string;
    onSelect: (id: string) => void;
    /** The step heading. The output form numbers its steps; the assembly station has one. */
    heading?: string;
}

/** Step 2 of the output form: manufacturer chips plus one button per battery. */
export default function BatteryPicker({
    batteries,
    selectedId,
    onSelect,
    heading = '2 · Батарея',
}: BatteryPickerProps) {
    const [activeTag, setActiveTag] = useState<string | null>(ALL);

    /*
     * The chips are the makers of the cards in front of the foreman, derived
     * here on every render. They used to be three strings compiled into the
     * tablet, matched against the battery's NAME with `includes` — and one of
     * them, «Molicel» → «P42A», matched no card the plant has ever built, so a
     * quarter of the filter emptied the grid whatever was on the floor.
     */
    const tags = useMemo(() => {
        const found = new Set(batteries.map((b) => b.manufacturer ?? NO_MANUFACTURER));
        const named = [...found]
            .filter((maker) => maker !== NO_MANUFACTURER)
            .sort((a, b) => a.localeCompare(b, 'uk'));
        // «Інші» exists only when a card is actually in it, and it goes last:
        // it holds a card named by hand and a cell whose factory nobody here
        // has written down. Nothing invents a manufacturer for those.
        return found.has(NO_MANUFACTURER) ? [...named, NO_MANUFACTURER] : named;
    }, [batteries]);

    const labelOf = (tag: string) => (tag === NO_MANUFACTURER ? 'Інші' : tag);
    const activeTagLabel = activeTag === ALL ? null : labelOf(activeTag);

    const filteredBatteries = useMemo(() => {
        if (activeTag === ALL) return batteries;
        return batteries.filter((b) => (b.manufacturer ?? NO_MANUFACTURER) === activeTag);
    }, [batteries, activeTag]);

    return (
        <div className="flex flex-col gap-3 pt-2">
            <span className="overline border-b border-surface-hover pb-2">{heading}</span>
            {/* One group means the only thing the filter can do is show what is
                already on screen, so there is nothing to draw. The chips wrap:
                the plant buys from three makers today and the row grows by a
                line typed into the directory, not by a deploy. */}
            {tags.length > 1 && (
                <div className="flex flex-wrap gap-2">
                    <Button
                        size="md"
                        aria-pressed={activeTag === ALL}
                        variant={activeTag === ALL ? 'primary' : 'secondary'}
                        onClick={() => setActiveTag(ALL)}
                    >
                        Усі
                    </Button>
                    {tags.map((tag) => (
                        <Button
                            key={tag === NO_MANUFACTURER ? 'no-manufacturer' : tag}
                            size="md"
                            aria-pressed={activeTag === tag}
                            variant={activeTag === tag ? 'primary' : 'secondary'}
                            onClick={() => setActiveTag(tag)}
                        >
                            {labelOf(tag)}
                        </Button>
                    ))}
                </div>
            )}
            {/* Step 2 of three used to be a row of tags above nothing at
                all. A tag that matches no active model and a plant with no
                active models look identical that way, and neither of them
                tells the foreman that the «Додати» button is never going to
                light up or what to do about it (C-15). A chip can no longer be
                born empty, but the list is refetched while the tablet is open:
                the card the chip was derived from can be switched off under
                the foreman's hand, and then this is what he sees. */}
            {batteries.length === 0 ? (
                <EmptyState
                    icon={<BatteryCharging size={20} aria-hidden="true" />}
                    title="Активних моделей немає"
                    description="Моделі вмикає керівництво у панелі керування, розділ «Батареї». Поки немає жодної активної, виробіток записати не вийде."
                />
            ) : filteredBatteries.length === 0 && activeTagLabel !== null ? (
                <EmptyState
                    icon={<BatteryCharging size={20} aria-hidden="true" />}
                    title="За тегом порожньо"
                    description={`Серед активних моделей немає жодної з тегом «${activeTagLabel}».`}
                    action={
                        <Button size="md" variant="secondary" onClick={() => setActiveTag(ALL)}>
                            Показати всі
                        </Button>
                    }
                />
            ) : (
                <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-2 mt-2">
                    {filteredBatteries.map((b) => (
                        <Button
                            key={b.id}
                            variant={selectedId === b.id ? 'primary' : 'secondary'}
                            onClick={() => onSelect(b.id)}
                            className="h-auto! py-3 text-sm leading-tight"
                        >
                            {/* «Ж-8»: the card's colour, so EVE and Samsung are told
                                apart before the name is read. */}
                            <BatteryName name={b.name} color={b.color} />
                        </Button>
                    ))}
                </div>
            )}
        </div>
    );
}
