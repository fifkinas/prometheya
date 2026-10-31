import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { productionApi, type CreditablePerson } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Input, Select, Skeleton } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import { normalise, TRADES, type Trade } from './creditTrades';

interface CreditablePickerProps {
    /** The trade the list opens on — a weld opens on the welders. */
    initialTrade: Trade;
    /** «КЯ-10»: the person the scan already counts for, never offered. */
    excludeId?: number | null | undefined;
    chosen: CreditablePerson | null;
    onChoose: (person: CreditablePerson) => void;
}

/**
 * Whom a scan, or a run of scans, may be credited to: the server's list
 * (`GET /production/creditable` — this corrector's own people on the floor
 * today, never himself) in the house order it sends («посада → прізвище»,
 * `worker_sort_key`), filtered here by trade and by a typed surname and never
 * re-sorted.
 */
export default function CreditablePicker({
    initialTrade,
    excludeId = null,
    chosen,
    onChoose,
}: CreditablePickerProps) {
    const [trade, setTrade] = useState<Trade>(initialTrade);
    const [query, setQuery] = useState('');

    const people = useQuery({
        queryKey: productionKeys.creditable(),
        queryFn: () => productionApi.getCreditable(),
    });

    // The server refuses the person the scan already counts for, so offering
    // that name is offering a refusal.
    const all = (people.data ?? []).filter((person) => person.worker_id !== excludeId);
    const needle = normalise(query);
    const shown = all.filter(
        (person) =>
            (trade === 'all' || person.production_role === trade) &&
            (needle === '' || normalise(person.full_name).includes(needle)),
    );

    return (
        <>
            <div className="flex flex-wrap gap-3">
                <div className="w-40">
                    <Select
                        selectSize="sm"
                        label="Ремесло"
                        value={trade}
                        options={TRADES}
                        onChange={(e) => setTrade(e.target.value as Trade)}
                    />
                </div>
                <div className="min-w-0 flex-1 self-end">
                    <Input
                        inputSize="sm"
                        aria-label="Пошук за прізвищем"
                        placeholder="Прізвище"
                        autoComplete="off"
                        value={query}
                        onChange={(e) => setQuery(e.target.value)}
                    />
                </div>
            </div>

            {people.isPending ? (
                <Skeleton lines={4} />
            ) : people.isError ? (
                <p role="alert" className="text-sm text-danger">
                    {stationErrorText(people.error)}
                </p>
            ) : shown.length === 0 ? (
                <p className="text-sm text-ink-muted">
                    {all.length === 0
                        ? 'У списку лише ті, хто працює сьогодні — не в архіві, не схований і вже вийшов на роботу. Таких зараз немає.'
                        : 'За цим відбором нікого немає. Оберіть «Усі» або іншу частину прізвища.'}
                </p>
            ) : (
                <ul
                    aria-label="Кому зарахувати"
                    className="max-h-64 overflow-y-auto rounded-md border border-line"
                >
                    {shown.map((person) => {
                        const picked = chosen?.worker_id === person.worker_id;
                        return (
                            <li
                                key={person.worker_id}
                                className="border-t border-line first:border-t-0"
                            >
                                <button
                                    type="button"
                                    aria-pressed={picked}
                                    onClick={() => onChoose(person)}
                                    className={`flex min-h-11 w-full flex-col justify-center px-3 py-2 text-left hover:bg-surface-raised ${
                                        picked ? 'border-l-4 border-l-accent bg-surface-hover' : ''
                                    }`}
                                >
                                    <span className="truncate font-semibold text-ink">
                                        {person.full_name}
                                    </span>
                                    {person.post_label && (
                                        <span className="truncate text-xs text-ink-muted">
                                            {person.post_label}
                                        </span>
                                    )}
                                </button>
                            </li>
                        );
                    })}
                </ul>
            )}
        </>
    );
}
