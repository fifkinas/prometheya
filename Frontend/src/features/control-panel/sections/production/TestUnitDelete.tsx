import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Trash2 } from 'lucide-react';

import { productionApi } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Modal, useToast } from '@/components/ui';
import { unitStageLabel } from '@/features/production/stageLabels';
import { stationErrorText } from '@/features/stations/stationErrors';
import { plural } from '@/lib/plural';
import { serialForPeople } from '@/lib/serial';

const SERIAL_DIGITS = /^\d{10}$/;

// «Зникне … 1 подія сканування» and «разом із 1 подією»: the two cases the
// sentences need («КЯ-10» — the dialog said «1 подію»).
const eventsWord = (n: number) => plural(n, 'подія', 'події', 'подій');
const eventsWith = (n: number) => plural(n, 'подією', 'подіями', 'подіями');
// «КЯ-8b»: «і 2 виправлення зарахування», «разом із 1 виправленням».
const correctionsWord = (n: number) => plural(n, 'виправлення', 'виправлення', 'виправлень');
const correctionsWith = (n: number) => plural(n, 'виправленням', 'виправленнями', 'виправленнями');

/**
 * «Видалити назавжди (тестовий виріб)» — the programmer's alone («КЯ-8», 25.10.2026).
 *
 * The owner: the pilot's packs were tests, and they go one at a time. The
 * dialog says what goes (the pack, its scans and, since «КЯ-8b», the
 * corrections of those scans, counted) and what stays (the record that the
 * label existed, the write-offs, the refused scans), and the
 * button stays dead until the ten digits are typed again. It reads the same
 * timeline the card above draws, so the count it names is the one on screen;
 * after the delete that timeline answers the tombstone.
 */
export default function TestUnitDelete({ serial }: { serial: string }) {
    const [open, setOpen] = useState(false);
    const [typed, setTyped] = useState('');
    const queryClient = useQueryClient();
    const toast = useToast();

    const timeline = useQuery({
        queryKey: productionKeys.unitTimeline(serial),
        queryFn: () => productionApi.getUnitTimeline(serial),
        retry: false,
    });

    const remove = useMutation({
        mutationFn: () => productionApi.deleteTestUnit(serial, typed.trim()),
        onSuccess: (result) => {
            setOpen(false);
            setTyped('');
            const corrections =
                result.corrections > 0
                    ? ` і ${result.corrections} ${correctionsWith(result.corrections)} зарахування`
                    : '';
            // «КЯ-14»: the record of a changed article goes with the test pack too.
            const articles =
                result.article_changes > 0
                    ? `, ${result.article_changes} ${correctionsWith(result.article_changes)} артикула`
                    : '';
            toast.success(
                `Виріб ${serialForPeople(result.serial)} видалено назавжди разом із ${result.events} ${eventsWith(result.events)} сканування${corrections}${articles}.`,
                6000,
            );
            void queryClient.invalidateQueries({ queryKey: productionKeys.all });
        },
    });

    const unit = timeline.data?.unit;
    if (!unit) return null;

    const events = timeline.data?.events.length ?? 0;
    const corrections =
        timeline.data?.events.reduce((sum, event) => sum + (event.corrections?.length ?? 0), 0) ??
        0;
    const articleChanges = timeline.data?.article_changes?.length ?? 0;
    const matches = typed.trim() === unit.serial;
    const close = () => {
        if (remove.isPending) return;
        setOpen(false);
        setTyped('');
        remove.reset();
    };

    return (
        <>
            <div className="mt-4 border-t border-line pt-3">
                <Button variant="danger" size="sm" onClick={() => setOpen(true)}>
                    <Trash2 size={16} aria-hidden="true" />
                    Видалити назавжди (тестовий виріб)
                </Button>
            </div>
            <Modal
                isOpen={open}
                onClose={close}
                title={`Видалити виріб ${serialForPeople(unit.serial)} назавжди`}
                footer={
                    <div className="flex w-full flex-wrap justify-end gap-2">
                        <Button variant="secondary" onClick={close} disabled={remove.isPending}>
                            Не видаляти
                        </Button>
                        <Button
                            variant="danger"
                            onClick={() => remove.mutate()}
                            isLoading={remove.isPending}
                            disabled={!matches}
                        >
                            <Trash2 size={16} aria-hidden="true" />
                            Видалити назавжди
                        </Button>
                    </div>
                }
            >
                <div className="flex flex-col gap-3 text-sm text-ink">
                    <p className="m-0">
                        Зникне виріб «{unit.battery_name}» (етап «
                        {unitStageLabel(unit.current_stage)}») і{' '}
                        {events === 0
                            ? 'жодної події сканування — його ще ніде не сканували'
                            : `${events} ${eventsWord(events)} сканування`}
                        {corrections > 0 &&
                            `, а з ними ${corrections} ${correctionsWord(corrections)} зарахування — це теж тестові дані`}
                        {articleChanges > 0 &&
                            `, і ${articleChanges} ${correctionsWord(articleChanges)} артикула`}
                        . Повернути це не можна.
                    </p>
                    <p className="m-0 text-ink-muted">
                        Залишиться запис, що така етикетка існувала (номер більше не діє, і станція
                        відхилить його скан), списання матеріалів і відмови сканування з цим
                        номером.
                    </p>
                    <label className="flex flex-col gap-1">
                        Введіть номер виробу ще раз, усі десять цифр
                        <input
                            value={typed}
                            onChange={(e) => setTyped(e.target.value)}
                            inputMode="numeric"
                            autoComplete="off"
                            spellCheck={false}
                            maxLength={12}
                            placeholder="0000000000"
                            className="tnum rounded-lg border border-line-strong bg-surface-raised/50 px-3 py-2 font-mono text-base text-ink outline-none focus:border-accent"
                        />
                    </label>
                    {typed.trim() !== '' && SERIAL_DIGITS.test(typed.trim()) && !matches && (
                        <p className="m-0 text-danger">
                            Введіть номер виробу ще раз — цифри не збігаються.
                        </p>
                    )}
                    {remove.isError && (
                        <p role="alert" className="m-0 font-semibold text-danger">
                            {stationErrorText(remove.error)}
                        </p>
                    )}
                </div>
            </Modal>
        </>
    );
}
