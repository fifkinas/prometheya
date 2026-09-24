import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { productionApi, type SeatablePerson } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Input, Modal, Skeleton } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

interface SeatDialogProps {
    /** The table being filled, named in the title so a wrong row is visible. */
    code: string;
    label: string;
    onClose: () => void;
    /** The person chosen; the caller closes the dialog and runs the seating. */
    onPick: (person: SeatablePerson) => void;
}

const normalise = (text: string) => text.trim().toLocaleLowerCase('uk');

/**
 * «Посадити за стіл»: a foreman puts somebody at a table on their behalf («Р-18»).
 *
 * For the person with no phone, or a phone that will not scan: the only
 * other way onto a table is the sticker. The list is the server's own —
 * `GET /production/seatable`, filtered by the rule the seat route applies —
 * so nobody is offered here whom the route then refuses as hidden, archived
 * or not yet started. The per-table access restriction is NOT pre-filtered:
 * a refusal from it names the allowed posts and the repair, which a silently
 * shorter list would not.
 *
 * A person who holds another table says so beside the name: seating them
 * here moves them, and the foreman should see that before tapping.
 */
export default function SeatDialog({ code, label, onClose, onPick }: SeatDialogProps) {
    const [query, setQuery] = useState('');

    const people = useQuery({
        queryKey: productionKeys.seatable(),
        queryFn: () => productionApi.getSeatable(),
    });

    const all = people.data ?? [];
    const needle = normalise(query);
    const shown =
        needle === ''
            ? all
            : all.filter(
                  (person) =>
                      normalise(person.full_name).includes(needle) ||
                      person.unique_code.includes(needle),
              );

    return (
        <Modal
            isOpen
            onClose={onClose}
            size="md"
            title={`Посадити за стіл «${label}»`}
            description="Для того, хто не може відсканувати наклейку своїм телефоном. Виробіток за цим столом зараховуватиметься обраній людині."
            footer={
                <div className="flex justify-end">
                    <Button variant="ghost" onClick={onClose}>
                        Скасувати
                    </Button>
                </div>
            }
        >
            <Input
                inputSize="sm"
                aria-label="Пошук за прізвищем або номером"
                placeholder="Прізвище або номер"
                autoComplete="off"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
            />

            <div className="mt-3">
                {people.isPending ? (
                    <Skeleton lines={4} />
                ) : people.isError ? (
                    <p role="alert" className="text-sm text-danger">
                        {stationErrorText(people.error)}
                    </p>
                ) : all.length === 0 ? (
                    <p className="text-sm text-ink-muted">
                        Посадити нікого: у списку лише ті, хто працює сьогодні — не в архіві, не
                        схований і вже вийшов на роботу.
                    </p>
                ) : shown.length === 0 ? (
                    <p className="text-sm text-ink-muted">
                        {`За запитом «${query.trim()}» нікого немає. Спробуйте частину прізвища або номер.`}
                    </p>
                ) : (
                    <ul className="max-h-80 overflow-y-auto rounded-md border border-line">
                        {shown.map((person) => {
                            const here = person.workplace_code === code;
                            return (
                                <li
                                    key={person.worker_id}
                                    className="border-t border-line first:border-t-0"
                                >
                                    <button
                                        type="button"
                                        disabled={here}
                                        onClick={() => onPick(person)}
                                        className="flex min-h-11 w-full items-center justify-between gap-3 px-3 py-2 text-left hover:bg-surface-raised disabled:cursor-default disabled:hover:bg-transparent"
                                    >
                                        <span className="flex min-w-0 flex-col">
                                            <span className="truncate font-semibold text-ink">
                                                {person.full_name}
                                            </span>
                                            <span className="truncate text-xs text-ink-muted">
                                                {[`№ ${person.unique_code}`, person.post_label]
                                                    .filter(Boolean)
                                                    .join(' · ')}
                                            </span>
                                        </span>
                                        {here ? (
                                            <span className="shrink-0 text-xs text-ink-subtle">
                                                вже за цим столом
                                            </span>
                                        ) : person.workplace_code ? (
                                            <span className="shrink-0 text-xs text-warning">
                                                {`зараз за столом ${person.workplace_code}`}
                                            </span>
                                        ) : null}
                                    </button>
                                </li>
                            );
                        })}
                    </ul>
                )}
            </div>
        </Modal>
    );
}
