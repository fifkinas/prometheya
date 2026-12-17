import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import { productionApi, type MyTableDefectBody } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Input, Modal } from '@/components/ui';
import { padSerial } from '@/lib/serial';
import { stationErrorText } from './stationErrors';
import {
    FLOOR_DEFECT_DEFAULT,
    FLOOR_DEFECT_STAGES,
    reasonsAt,
    type FloorDefectKind,
} from './floorDefect';
import { CHOICE_BASE, CHOICE_OFF, CHOICE_ON } from './stationStyles';

interface FloorDefectDialogProps {
    kind: FloorDefectKind;
    /** The serial in the field: the last scan when opened, a scan while open replaces it. */
    serial: string;
    onSerialChange: (serial: string) => void;
    onClose: () => void;
    onSubmit: (body: MyTableDefectBody) => void;
    isPending: boolean;
    /** A failure that is not the server's answer (no network): said inside, the form kept. */
    error?: string | null | undefined;
    /**
     * Who is asking for the reasons («КЯ-10»): the station behind its kiosk
     * cookie, or the holder's phone behind its own — the station's route
     * answers a phone 401, and that threw the worker out of the cabinet.
     */
    source?: 'station' | 'phone';
}

/**
 * «Брак» at a work table («КЯ-1», 25.10.2026): the pack, the reason, the stage.
 *
 * Mounted only while open, so a new open starts with no reason and the
 * table's default stage. The serial is the caller's: it arrives pre-filled
 * with the last scan, stays editable for a label that will not scan, and a
 * scan while the dialog is open fills it rather than recording a stage.
 *
 * As at the testing bench, a reason is optional and a tap on it never writes
 * anything — only the red button does.
 */
export default function FloorDefectDialog({
    kind,
    serial,
    onSerialChange,
    onClose,
    onSubmit,
    isPending,
    error = null,
    source = 'station',
}: FloorDefectDialogProps) {
    const [reason, setReason] = useState<string | null>(null);
    const [stage, setStage] = useState<string>(FLOOR_DEFECT_DEFAULT[kind]);

    const options = useQuery({
        queryKey:
            source === 'phone'
                ? productionKeys.myTableDefectReasons()
                : productionKeys.defectReasons(),
        queryFn: () =>
            source === 'phone'
                ? productionApi.getMyTableDefectReasons()
                : productionApi.getDefectReasons(),
        staleTime: 5 * 60_000,
    });
    const reasons = reasonsAt(kind, options.data?.reasons ?? []);
    const trimmed = serial.trim();

    // «З-12»: a person types the short form («2808», «№ 2808»); the server
    // takes the ten digits. Text that is not a pack number goes as typed,
    // and the server's refusal names the repair. A run that starts with a
    // zero and is not ten digits long is no person's typing — it is a wedge
    // read that lost digits — and is never padded into another pack's number.
    const lostDigits = trimmed.startsWith('0') && trimmed.length !== 10;
    const submit = () => {
        if (trimmed === '') return;
        onSubmit({
            serial: lostDigits ? trimmed : (padSerial(trimmed) ?? trimmed),
            defect_stage: stage,
            ...(reason === null ? {} : { defect_reason: reason }),
        });
    };

    return (
        <Modal
            isOpen
            onClose={onClose}
            title="Брак"
            size="lg"
            footer={
                <div className="flex flex-col-reverse gap-3 sm:flex-row sm:justify-end">
                    <Button variant="secondary" size="lg" onClick={onClose}>
                        Скасувати
                    </Button>
                    <Button
                        variant="danger"
                        size="lg"
                        onClick={submit}
                        disabled={trimmed === ''}
                        isLoading={isPending}
                    >
                        {reason === null ? 'Записати брак без причини' : 'Записати брак'}
                    </Button>
                </div>
            }
        >
            <div className="flex flex-col gap-6">
                <Input
                    label="Серійний номер"
                    inputMode="numeric"
                    autoComplete="off"
                    inputSize="lg"
                    className="tnum"
                    value={serial}
                    onChange={(e) => onSerialChange(e.target.value)}
                    hint="Можна відсканувати етикетку - номер стане сюди."
                />

                <fieldset className="flex flex-col gap-3">
                    <legend className="overline mb-3">Причина</legend>
                    {options.isPending ? (
                        <p className="text-lg text-ink-muted">Завантаження причин браку…</p>
                    ) : options.isError ? (
                        <p role="alert" className="text-lg font-semibold text-danger">
                            {stationErrorText(options.error)}
                        </p>
                    ) : reasons.length === 0 ? (
                        <p className="text-lg text-ink-muted">
                            Довідник причин браку порожній. Брак запишеться без причини.
                        </p>
                    ) : (
                        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                            {reasons.map((r) => (
                                <button
                                    key={r.id}
                                    type="button"
                                    aria-pressed={reason === r.code}
                                    className={`${CHOICE_BASE} ${reason === r.code ? CHOICE_ON : CHOICE_OFF}`}
                                    // A second tap takes the reason back: the
                                    // field is optional, so emptying it has to
                                    // stay possible.
                                    onClick={() => setReason(reason === r.code ? null : r.code)}
                                >
                                    {r.code}
                                </button>
                            ))}
                        </div>
                    )}
                </fieldset>

                <fieldset className="flex flex-col gap-3">
                    <legend className="overline mb-3">Де зіпсували</legend>
                    <div className="flex flex-wrap gap-3">
                        {FLOOR_DEFECT_STAGES[kind].map((s) => (
                            <button
                                key={s}
                                type="button"
                                aria-pressed={stage === s}
                                className={`${CHOICE_BASE} ${stage === s ? CHOICE_ON : CHOICE_OFF}`}
                                onClick={() => setStage(s)}
                            >
                                {s}
                            </button>
                        ))}
                    </div>
                </fieldset>

                {error && (
                    <p role="alert" className="text-lg font-semibold text-danger">
                        {error}
                    </p>
                )}
            </div>
        </Modal>
    );
}
