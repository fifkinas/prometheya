import { useState, useMemo } from 'react';
import type { WorkerInfo } from '@/types';
import { Button } from '@/components/ui';

// Label and filter are separate fields on purpose: the label used to BE the
// key, so shouting it in caps was load-bearing and the caps could not be
// dropped without breaking the filter.
const WORKER_TAGS: { label: string; spec: string | null }[] = [
    { label: 'Усі', spec: null },
    { label: 'Паяння', spec: 'solderer' },
    { label: 'Зварювання', spec: 'welder' },
    { label: 'Збірка', spec: 'assembler' },
    { label: 'Інші', spec: 'handyman' },
];

/** The «show everything» tag, and the initial selection. */
const ALL_TAG = 'Усі';

interface WorkerPickerProps {
    workers: WorkerInfo[];
    selectedId: number | '';
    onSelect: (worker: WorkerInfo) => void;
}

/** Step 1 of the output form: specialization tags plus one button per worker. */
export default function WorkerPicker({ workers, selectedId, onSelect }: WorkerPickerProps) {
    const [activeTag, setActiveTag] = useState<string>(ALL_TAG);

    const filteredWorkers = useMemo(() => {
        const specNeedle = WORKER_TAGS.find((t) => t.label === activeTag)?.spec;
        if (!specNeedle) return workers;
        return workers.filter((w) => (w.specialization || '').includes(specNeedle));
    }, [workers, activeTag]);

    return (
        <div className="flex flex-col gap-3">
            <span className="overline border-b border-surface-hover pb-2">1 · Працівник</span>
            {/* Five columns straight from two put «Зварювання» in a ~130px box on
                a 768 tablet; the intermediate step keeps every tag readable. */}
            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 gap-2">
                {WORKER_TAGS.map(({ label }) => (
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
                {filteredWorkers.map((w: WorkerInfo) => (
                    <Button
                        key={w.id}
                        variant={selectedId === w.id ? 'success' : 'secondary'}
                        onClick={() => onSelect(w)}
                        className="h-auto py-3 text-sm leading-tight"
                    >
                        {w.full_name}
                    </Button>
                ))}
            </div>
        </div>
    );
}
