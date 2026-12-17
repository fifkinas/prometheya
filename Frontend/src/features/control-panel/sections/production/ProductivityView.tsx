import { useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Download } from 'lucide-react';

import { productivityApi, type ProductivityPerson } from '@/api/productivity.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, DateField, Input, Skeleton, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { todayKyivISO } from '@/lib/date';

import PersonProductivity from './PersonProductivity';
import ProductivityTable from './ProductivityTable';

/** «Шевч» finds «Шевченко Олена» — the surname is what a foreman types. */
function matches(person: ProductivityPerson, query: string): boolean {
    const needle = query.trim().toLocaleLowerCase('uk-UA');
    return needle === '' || person.full_name.toLocaleLowerCase('uk-UA').includes(needle);
}

/**
 * «Люди → За період» («У-3», «У-3b», 02.10.2026) — the owner:
 * «продуктивность каждого человека — в пайке, в сварке, везде». The range opens on this month
 * so far, the question it is usually asked; the server holds it to 92 days and
 * says so in its own sentence. A name opens that person's card.
 */
export default function ProductivityView({
    canCorrect = false,
    canManageRates = false,
}: {
    /** correct_production: the card's «Скинути баланс з дати…» («КЯ-12»). */
    canCorrect?: boolean;
    /** manage_pay_rates: the reset moves the premium, so it asks for this too («БХ-2a»). */
    canManageRates?: boolean;
}) {
    const today = todayKyivISO();
    const [start, setStart] = useState(`${today.slice(0, 8)}01`);
    const [end, setEnd] = useState(today);
    const [query, setQuery] = useState('');
    const [open, setOpen] = useState<ProductivityPerson | null>(null);
    const toast = useToast();

    const ready = start !== '' && end !== '';
    const people = useQuery({
        queryKey: productionKeys.productivity(start, end),
        queryFn: () => productivityApi.people(start, end),
        enabled: ready,
    });
    const download = useMutation({
        mutationFn: () => productivityApi.downloadPeople(start, end),
        onError: (error: Error) =>
            toast.error(error.message || 'Таблицю не вивантажено - спробуйте ще раз', 6000),
    });

    const rows = (people.data ?? []).filter((person) => matches(person, query));
    return (
        <div className="flex flex-col gap-4">
            <div className="flex flex-wrap items-end gap-3">
                <div className="w-40">
                    <DateField
                        label="Від"
                        inputSize="sm"
                        value={start}
                        max={today}
                        onChange={(iso) => setStart(iso ?? '')}
                    />
                </div>
                <div className="w-40">
                    <DateField
                        label="До"
                        inputSize="sm"
                        value={end}
                        max={today}
                        onChange={(iso) => setEnd(iso ?? '')}
                    />
                </div>
                <div className="min-w-0 flex-1 basis-48">
                    <Input
                        label="Прізвище"
                        inputSize="sm"
                        value={query}
                        onChange={(e) => setQuery(e.target.value)}
                    />
                </div>
                <Button
                    variant="outline"
                    size="sm"
                    isLoading={download.isPending}
                    disabled={!ready || people.isError}
                    onClick={() => download.mutate()}
                >
                    <Download size={16} aria-hidden="true" />
                    Завантажити xlsx
                </Button>
            </div>

            {!ready ? (
                <p className="m-0 text-sm text-ink-muted">Вкажіть обидві дати.</p>
            ) : people.isPending ? (
                <Skeleton lines={5} />
            ) : people.isError ? (
                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                    {stationErrorText(people.error)}
                </p>
            ) : people.data.length === 0 ? (
                <p className="m-0 text-sm text-ink-muted">За ці дні на столах ніхто не сканував.</p>
            ) : rows.length === 0 ? (
                <p className="m-0 text-sm text-ink-muted">
                    Нікого з прізвищем «{query.trim()}» серед тих, хто сканував.
                </p>
            ) : (
                <ProductivityTable rows={rows} withNorm onOpen={setOpen} />
            )}

            {open?.worker_id != null && (
                <PersonProductivity
                    workerId={open.worker_id}
                    name={open.full_name}
                    start={start}
                    end={end}
                    canCorrect={canCorrect}
                    canManageRates={canManageRates}
                    onClose={() => setOpen(null)}
                />
            )}
        </div>
    );
}
