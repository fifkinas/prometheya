import { useState, useMemo } from 'react';
import type { BatteryOption } from '@/types';
import { Button } from '@/components/ui';

const BAT_TAGS = ['УСІ', 'EVE', 'Samsung', 'Molicel'];

interface BatteryPickerProps {
    batteries: BatteryOption[];
    selectedId: string;
    onSelect: (id: string) => void;
}

/** Step 2 of the output form: brand tags plus one button per battery. */
export default function BatteryPicker({ batteries, selectedId, onSelect }: BatteryPickerProps) {
    const [activeTag, setActiveTag] = useState<string>('УСІ');

    const filteredBatteries = useMemo(() => {
        let res = batteries;
        if (activeTag !== 'УСІ') {
            if (activeTag === 'Samsung') res = res.filter((b) => b.name.includes('50S'));
            else if (activeTag === 'Molicel') res = res.filter((b) => b.name.includes('P42A'));
            else res = res.filter((b) => b.name.includes(activeTag));
        }
        return res;
    }, [batteries, activeTag]);

    return (
        <div className="flex flex-col gap-3 pt-2">
            <span className="text-ink-muted font-black uppercase tracking-widest text-xs border-b border-surface-hover pb-2">
                2. Батарея
            </span>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
                {BAT_TAGS.map((tag) => (
                    <Button
                        key={tag}
                        size="sm"
                        variant={activeTag === tag ? 'primary' : 'secondary'}
                        onClick={() => setActiveTag(tag)}
                    >
                        {tag}
                    </Button>
                ))}
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-2 mt-2">
                {filteredBatteries.map((b) => (
                    <Button
                        key={b.id}
                        variant={selectedId === b.id ? 'primary' : 'secondary'}
                        onClick={() => onSelect(b.id)}
                        className="h-auto py-3 text-[13px] leading-tight"
                    >
                        {b.name}
                    </Button>
                ))}
            </div>
        </div>
    );
}
