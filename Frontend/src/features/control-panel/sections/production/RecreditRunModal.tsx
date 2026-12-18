import { useId, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import {
    productionApi,
    type CreditablePerson,
    type RecreditRunResult,
    type UnattributedRun,
} from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Input, Modal } from '@/components/ui';
import { eventStageLabel } from '@/features/production/stageLabels';
import { stationErrorText } from '@/features/stations/stationErrors';
import { plural } from '@/lib/plural';

import { serialForPeople } from '@/lib/serial';
import CreditablePicker from './CreditablePicker';
import { cleanReason, stagesLine, tradeOfStages } from './creditTrades';
import { kyivClock, kyivDate, kyivISODate } from './kyivClock';
import { REASON_MAX, REASON_MIN } from './RecreditModal';

/** The reason offered for a run: the usual one, which the corrector may rewrite. */
export const RUN_DEFAULT_REASON = 'Людина працювала за столом без входу';

export interface RunTable {
    workplace_id: number;
    workplace_code: string | null;
    workplace_label: string | null;
}

interface RecreditRunModalProps {
    table: RunTable;
    run: UnattributedRun;
    onClose: () => void;
}

const scans = (n: number) => `${n} ${plural(n, 'скан', 'скани', 'сканів')}`;

/** One scan and what happened to it: credited (or would be), or the refusal in the server's words. */
function VerdictList({ result, done }: { result: RecreditRunResult; done: boolean }) {
    return (
        <ol
            aria-label={done ? 'Що зараховано' : 'Що буде зараховано'}
            className="max-h-56 overflow-y-auto rounded-md border border-line text-sm"
        >
            {result.rows.map((row) => (
                <li
                    key={row.event_id}
                    className="flex flex-wrap items-baseline gap-x-3 border-t border-line px-3 py-1.5 first:border-t-0"
                >
                    <span className="tnum text-ink-muted">{kyivClock(row.scanned_at)}</span>
                    <span className="tnum font-mono text-ink">{serialForPeople(row.serial)}</span>
                    <span className="text-ink-muted">{eventStageLabel(row.stage)}</span>
                    {row.refusal === null ? (
                        <span className="ml-auto text-success">
                            {done ? 'зараховано' : 'зарахується'}
                        </span>
                    ) : (
                        <span className="w-full text-danger">{row.refusal}</span>
                    )}
                </li>
            ))}
        </ol>
    );
}

/**
 * «Нічиї скани» → «Зарахувати людині…»: a run of nobody's scans at one table
 * credited to one person («КЯ-13», the owner 28.10.2026: every scan of table
 * w1_0 from 08:51 to 09:56 goes to one person).
 *
 * The run's bounds open as the run and can be moved, minute by minute. The
 * person comes from the same list as «Зарахувати іншому», opened on the run's
 * trade; the reason is offered and may be rewritten. «Переглянути» asks the
 * server for every scan's verdict and writes nothing; «Зарахувати N» is drawn
 * only over a preview of exactly what is on screen — change the person, the
 * reason or a bound and the preview is gone. The commit checks every scan
 * again, so its answer, not the preview, is what the dialog then shows: the
 * scans credited and the refused ones with their reasons, until «Закрити». A
 * refusal of the whole call (too many scans, no right) stays in the dialog in
 * the server's words and nothing is reported done.
 */
export default function RecreditRunModal({ table, run, onClose }: RecreditRunModalProps) {
    const ids = { reason: useId(), count: useId() };
    const queryClient = useQueryClient();
    const day = kyivISODate(run.start);
    const [from, setFrom] = useState(kyivClock(run.start));
    const [to, setTo] = useState(kyivClock(run.end));
    const [chosen, setChosen] = useState<CreditablePerson | null>(null);
    const [reason, setReason] = useState(RUN_DEFAULT_REASON);
    const [preview, setPreview] = useState<{ key: string; result: RecreditRunResult } | null>(null);
    const [done, setDone] = useState<RecreditRunResult | null>(null);

    const label = table.workplace_label ?? table.workplace_code ?? '-';
    const text = cleanReason(reason);
    const length = text.length;
    const reasonOk = length >= REASON_MIN && length <= REASON_MAX;
    const timesOk = /^\d{2}:\d{2}$/.test(from) && /^\d{2}:\d{2}$/.test(to) && from <= to;
    const key = JSON.stringify([from, to, chosen?.worker_id ?? null, text]);
    const fresh = preview !== null && preview.key === key ? preview.result : null;

    const ask = (person: CreditablePerson, isPreview: boolean) =>
        productionApi.recreditRun({
            workplace_id: table.workplace_id,
            // The plant's wall clock; the end takes its whole minute.
            start: `${day}T${from}:00`,
            end: `${day}T${to}:59.999`,
            to_worker_id: person.worker_id,
            reason: text,
            preview: isPreview,
        });

    const look = useMutation({
        mutationFn: ({ person }: { person: CreditablePerson; key: string }) => ask(person, true),
        onSuccess: (result, vars) => setPreview({ key: vars.key, result }),
    });
    const commit = useMutation({
        mutationFn: (person: CreditablePerson) => ask(person, false),
        onSuccess: (result) => {
            setDone(result);
            void queryClient.invalidateQueries({ queryKey: productionKeys.all });
        },
    });

    if (done) {
        return (
            <Modal
                isOpen
                onClose={onClose}
                size="lg"
                title={`Нічиї скани столу «${label}»`}
                description={`${kyivDate(run.start)}, ${from}-${to}`}
                footer={
                    <div className="flex justify-end">
                        <Button onClick={onClose}>Закрити</Button>
                    </div>
                }
            >
                <div className="flex flex-col gap-3">
                    <p className="m-0 text-sm font-semibold text-ink">
                        {done.credited > 0
                            ? `Зараховано ${scans(done.credited)}: ${done.to_worker_name ?? ''}. Запис - у журналі й під кожним скануванням.`
                            : 'Жодного скану не зараховано.'}
                    </p>
                    {done.refused > 0 && (
                        <p className="m-0 text-sm text-warning">
                            {`Не зараховано ${scans(done.refused)} - вони лишилися нічиїми. Причина - біля кожного.`}
                        </p>
                    )}
                    <VerdictList result={done} done />
                </div>
            </Modal>
        );
    }

    return (
        <Modal
            isOpen
            onClose={onClose}
            size="lg"
            title={`Нічиї скани столу «${label}»`}
            description={`${kyivDate(run.start)}: ${scans(run.count)} без людини за столом - ${stagesLine(run.stages)}.`}
            footer={
                <div className="flex flex-wrap justify-end gap-2">
                    <Button variant="ghost" onClick={onClose}>
                        Скасувати
                    </Button>
                    <Button
                        variant="outline"
                        disabled={chosen === null || !reasonOk || !timesOk}
                        isLoading={look.isPending}
                        onClick={() => chosen && look.mutate({ person: chosen, key })}
                    >
                        Переглянути
                    </Button>
                    <Button
                        disabled={chosen === null || fresh === null || fresh.credited === 0}
                        isLoading={commit.isPending}
                        onClick={() => chosen && commit.mutate(chosen)}
                    >
                        {fresh ? `Зарахувати ${fresh.credited}` : 'Зарахувати'}
                    </Button>
                </div>
            }
        >
            <div className="flex flex-col gap-3">
                <div className="flex flex-wrap gap-3">
                    <div className="w-32">
                        <Input
                            inputSize="sm"
                            type="time"
                            label="З"
                            value={from}
                            onChange={(e) => setFrom(e.target.value)}
                        />
                    </div>
                    <div className="w-32">
                        <Input
                            inputSize="sm"
                            type="time"
                            label="До"
                            value={to}
                            error={timesOk ? undefined : 'Кінець - не раніше початку'}
                            onChange={(e) => setTo(e.target.value)}
                        />
                    </div>
                </div>

                <CreditablePicker
                    initialTrade={tradeOfStages(run.stages)}
                    chosen={chosen}
                    onChoose={setChosen}
                />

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

                {fresh && (
                    <div className="flex flex-col gap-2">
                        <p className="m-0 text-sm font-semibold text-ink">
                            {`Зарахується: ${fresh.credited} · Не зарахується: ${fresh.refused}`}
                        </p>
                        {fresh.rows.length === 0 ? (
                            <p className="m-0 text-sm text-ink-muted">
                                У цьому проміжку на столі нічиїх сканів немає.
                            </p>
                        ) : (
                            <VerdictList result={fresh} done={false} />
                        )}
                    </div>
                )}
                {!fresh && chosen && (
                    <p className="m-0 text-sm text-ink-muted">
                        {`«Переглянути» покаже кожен скан: чи зарахується він людині ${chosen.full_name}, а якщо ні - чому.`}
                    </p>
                )}
                {look.isError && (
                    <p role="alert" className="m-0 text-sm text-danger">
                        {stationErrorText(look.error)}
                    </p>
                )}
                {commit.isError && (
                    <p role="alert" className="m-0 text-sm text-danger">
                        {stationErrorText(commit.error)}
                    </p>
                )}
            </div>
        </Modal>
    );
}
