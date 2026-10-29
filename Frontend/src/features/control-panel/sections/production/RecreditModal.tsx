import { useId, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { productionApi, type CreditablePerson, type TimelineEvent } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Input, Modal, Select, Skeleton, useToast } from '@/components/ui';
import { eventStageLabel } from '@/features/production/stageLabels';
import { stationErrorText } from '@/features/stations/stationErrors';

import { kyivDayClock } from './kyivClock';

/** The server's bounds, `REASON_MIN` / `REASON_MAX` in production_service. */
export const REASON_MIN = 5;
export const REASON_MAX = 300;

type Trade = 'all' | 'welding' | 'soldering';

const TRADES: { value: Trade; label: string }[] = [
    { value: 'all', label: 'Усі' },
    { value: 'welding', label: 'Зварники' },
    { value: 'soldering', label: 'Паяльники' },
];

/** The trade a scan of this stage is the work of, for the filter's first value. */
const tradeOf = (stage: string): Trade =>
    stage === 'welded' ? 'welding' : stage === 'soldered' ? 'soldering' : 'all';

/** The reason as the server will store it: whitespace collapsed, ends trimmed. */
const cleanReason = (text: string) => text.trim().replace(/\s+/g, ' ');

const normalise = (text: string) => text.trim().toLocaleLowerCase('uk');

interface RecreditModalProps {
    serial: string;
    event: TimelineEvent & { id: number };
    onClose: () => void;
}

/**
 * «Зарахувати іншому»: one scan credited to the person who actually did the work («КЯ-4»).
 *
 * The list is the server's (`GET /production/creditable`, the same people the
 * route accepts: this corrector's own people, never himself), filtered here by
 * trade — a weld opens on the welders, since
 * that is where the right name almost always is — and by a typed surname. The
 * reason is required: the correction is a journal line and a row under the
 * scan that somebody will read back in a pay talk, and «.» explains nothing.
 *
 * The dialog closes only on the server's yes; a refusal (the person it
 * already counts for, a card archived a minute ago) stays in the dialog in
 * the server's own words, with the choice still made.
 */
export default function RecreditModal({ serial, event, onClose }: RecreditModalProps) {
    const ids = { reason: useId(), count: useId() };
    const queryClient = useQueryClient();
    const toast = useToast();
    const [trade, setTrade] = useState<Trade>(tradeOf(event.stage));
    const [query, setQuery] = useState('');
    const [chosen, setChosen] = useState<CreditablePerson | null>(null);
    const [reason, setReason] = useState('');

    const people = useQuery({
        queryKey: productionKeys.creditable(),
        queryFn: () => productionApi.getCreditable(),
    });

    const save = useMutation({
        mutationFn: (person: CreditablePerson) =>
            productionApi.recredit(event.id, {
                worker_id: person.worker_id,
                reason: cleanReason(reason),
            }),
        onSuccess: (result) => {
            toast.success(
                `«${eventStageLabel(result.stage)}» виробу ${result.serial} тепер зараховано: ${result.to_worker_name}.`,
            );
            void queryClient.invalidateQueries({ queryKey: productionKeys.all });
            onClose();
        },
    });

    // «КЯ-10»: never the person the scan already counts for — the server
    // refuses that choice, so offering it is offering a refusal.
    const all = (people.data ?? []).filter((person) => person.worker_id !== event.worker_id);
    const needle = normalise(query);
    const shown = all.filter(
        (person) =>
            (trade === 'all' || person.production_role === trade) &&
            (needle === '' || normalise(person.full_name).includes(needle)),
    );
    const length = cleanReason(reason).length;
    const reasonOk = length >= REASON_MIN && length <= REASON_MAX;

    return (
        <Modal
            isOpen
            onClose={onClose}
            size="md"
            title={`Зарахувати іншому: виріб ${serial}`}
            description={`«${eventStageLabel(event.stage)}»${event.pass_no > 1 ? `, прохід ${event.pass_no}` : ''}, ${kyivDayClock(event.scanned_at)} — зараз зараховано: ${event.worker_name ?? 'нікому (стіл не був закріплений)'}.`}
            footer={
                <div className="flex justify-end gap-2">
                    <Button variant="ghost" onClick={onClose}>
                        Скасувати
                    </Button>
                    <Button
                        disabled={chosen === null || !reasonOk}
                        isLoading={save.isPending}
                        onClick={() => chosen && save.mutate(chosen)}
                    >
                        Зарахувати
                    </Button>
                </div>
            }
        >
            <div className="flex flex-col gap-3">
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
                                        onClick={() => setChosen(person)}
                                        className={`flex min-h-11 w-full flex-col justify-center px-3 py-2 text-left hover:bg-surface-raised ${
                                            picked
                                                ? 'border-l-4 border-l-accent bg-surface-hover'
                                                : ''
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

                <div className="flex flex-col gap-1">
                    <label htmlFor={ids.reason} className="text-sm font-semibold text-ink">
                        Причина
                    </label>
                    <textarea
                        id={ids.reason}
                        aria-describedby={ids.count}
                        value={reason}
                        onChange={(e) => setReason(e.target.value)}
                        rows={2}
                        maxLength={REASON_MAX + 50}
                        placeholder="Наприклад: зварював Петренко, стіл був закріплений за Іваненком"
                        className="w-full resize-y rounded-md border border-line bg-surface-raised/50 px-4 py-3 text-base text-ink outline-none transition-colors focus:border-accent"
                    />
                    <p
                        id={ids.count}
                        className={`tnum m-0 text-xs ${length > REASON_MAX ? 'text-danger' : 'text-ink-muted'}`}
                    >
                        {length < REASON_MIN
                            ? `${length} / ${REASON_MAX} · щонайменше ${REASON_MIN} символів`
                            : `${length} / ${REASON_MAX}`}
                    </p>
                </div>

                {chosen && (
                    <p className="m-0 text-sm text-ink">
                        {`Буде зараховано: ${chosen.full_name}. Запис піде в журнал і під це сканування.`}
                    </p>
                )}
                {save.isError && (
                    <p role="alert" className="m-0 text-sm text-danger">
                        {stationErrorText(save.error)}
                    </p>
                )}
            </div>
        </Modal>
    );
}
