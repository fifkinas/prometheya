import { useState, useMemo } from 'react';
import type { BatteryOption } from '@/types';
import { Button } from '@/components/ui';

// Brand tags. `needle` is what the battery name is matched against — kept
// apart from the label so «УСІ» could stop shouting without breaking the
// filter that used the label as its key.
const BAT_TAGS: { label: string; needle: string | null }[] = [
    { label: 'Усі', needle: null },
    { label: 'EVE', needle: 'EVE' },
    { label: 'Samsung', needle: '50S' },
    { label: 'Molicel', needle: 'P42A' },
];

/** The «show everything» tag, and the initial selection. */
const ALL_TAG = 'Усі';

interface BatteryPickerProps {
    batteries: BatteryOption[];
    selectedId: string;
    onSelect: (id: string) => void;
}

/** Step 2 of the output form: brand tags plus one button per battery. */
export default function BatteryPicker({ batteries, selectedId, onSelect }: BatteryPickerProps) {
    const [activeTag, setActiveTag] = useState<string>(ALL_TAG);

    const filteredBatteries = useMemo(() => {
        const needle = BAT_TAGS.find((t) => t.label === activeTag)?.needle;
        if (!needle) return batteries;
        return batteries.filter((b) => b.name.includes(needle));
    }, [batteries, activeTag]);

    return (
        <div className="flex flex-col gap-3 pt-2">
            <span className="overline border-b border-surface-hover pb-2">2 · Батарея</span>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
                {BAT_TAGS.map(({ label }) => (
                    <Button
                        key={label}
                        size="sm"
                        aria-pressed={activeTag === label}
                        variant={activeTag === label ? 'primary' : 'secondary'}
                        onClick={() => setActiveTag(label)}
                    >
                        {label}
                    </Button>
                ))}
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-2 mt-2">
                {filteredBatteries.map((b) => (
                    <Button
                        key={b.id}
                        variant={selectedId === b.id ? 'primary' : 'secondary'}
                        onClick={() => onSelect(b.id)}
                        className="h-auto py-3 text-sm leading-tight"
                    >
                        {b.name}
                    </Button>
                ))}
            </div>
        </div>
    );
}
