import { useState, useMemo } from 'react';
import type { WorkerInfo } from '@/types';
import { Button } from '@/components/ui';

const WORKER_TAGS = ['УСІ', 'ПАЙКА', 'ЗВАРЮВАННЯ', 'ЗБІРКА', 'ІНШІ'];

interface WorkerPickerProps {
    workers: WorkerInfo[];
    selectedId: number | '';
    onSelect: (worker: WorkerInfo) => void;
}

/** Step 1 of the output form: specialization tags plus one button per worker. */
export default function WorkerPicker({ workers, selectedId, onSelect }: WorkerPickerProps) {
    const [activeTag, setActiveTag] = useState<string>('УСІ');

    const filteredWorkers = useMemo(() => {
        let res = workers;
        if (activeTag !== 'УСІ') {
            const map: Record<string, string> = {
                ПАЙКА: 'solderer',
                ЗВАРЮВАННЯ: 'welder',
                ЗБІРКА: 'assembler',
                ІНШІ: 'handyman',
            };
            const specNeedle = map[activeTag];
            if (specNeedle) res = res.filter((w) => (w.specialization || '').includes(specNeedle));
        }
        return res;
    }, [workers, activeTag]);

    return (
        <div className="flex flex-col gap-3">
            <span className="text-ink-muted font-black uppercase tracking-widest text-xs border-b border-surface-hover pb-2">
                1. Працівник
            </span>
            <div className="grid grid-cols-2 md:grid-cols-5 gap-2">
                {WORKER_TAGS.map((tag) => (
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
                {filteredWorkers.map((w: WorkerInfo) => (
                    <Button
                        key={w.id}
                        variant={selectedId === w.id ? 'success' : 'secondary'}
                        onClick={() => onSelect(w)}
                        className="h-auto py-3 text-[13px] leading-tight"
                    >
                        {w.full_name}
                    </Button>
                ))}
            </div>
        </div>
    );
}
