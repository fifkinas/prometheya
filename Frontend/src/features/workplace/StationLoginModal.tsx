import { useEffect, useEffectEvent, useId, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import { authApi } from '@/api/authService';
import type { BoundWorker, StationView } from '@/api/production.api';
import { authKeys, productionKeys } from '@/api/queryKeys';
import { Avatar, Button, Input, Modal } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import { OCCUPIED_COPY } from './occupiedCopy';

/**
 * How long the modal may sit with anything typed, or on the occupied step,
 * before it forgets it all and closes. A station is a shared PC: a number and
 * a PIN left waiting behind «Пересісти сюди» would let the next passer-by seat
 * an absent person and displace whoever works there (review of 11.09.2026).
 */
export const STATION_LOGIN_IDLE_MS = 60_000;

interface StationLoginModalProps {
    isOpen: boolean;
    onClose: () => void;
    /** The station's workplace code: the table this login takes. */
    code: string;
    tableLabel: string;
}

/**
 * «Увійти паролем» at a station (batch «З», «З-5b»): a payroll number and the
 * table PIN take this table, for a person whose phone is in a locker.
 *
 * Signing in IS taking the table — the plan's «the worker profile opens at the
 * table» (K2) read as the binding the station's header already draws. So the
 * answer is `/production/bind`'s own, and an occupied table is handled exactly
 * as the phone handles it: the person at the table is named, with since when,
 * before «Пересісти сюди» exists on screen, and the displacing request carries
 * that person's id so nobody else is released by it.
 *
 * The same credentials are sent again for the displacing request; the server
 * opened no session on the first, occupied, answer. Every refusal is the
 * server's sentence, word for word — for a wrong number, a missing PIN, a
 * wrong PIN and an archived person it is one sentence on purpose, and the
 * screen must not add a hint the server withheld.
 *
 * Initials only in the occupied step, never the photograph: the photo route
 * answers a signed-in worker, and a station holds the kiosk cookie alone.
 */
export function StationLoginModal({ isOpen, onClose, code, tableLabel }: StationLoginModalProps) {
    const queryClient = useQueryClient();
    const formId = useId();
    const [payroll, setPayroll] = useState('');
    const [pin, setPin] = useState('');
    const [error, setError] = useState<string | null>(null);
    /** Who holds the table, once the server said so. Set = the occupied step. */
    const [occupant, setOccupant] = useState<BoundWorker | null>(null);
    /** Somebody else sat down between the occupied answer and «Пересісти сюди». */
    const [occupantChanged, setOccupantChanged] = useState(false);

    const forget = () => {
        setPayroll('');
        setPin('');
        setError(null);
        setOccupant(null);
        setOccupantChanged(false);
    };

    const login = useMutation({
        /** `null`: take a free table. A worker id: displace that person, and only them. */
        mutationFn: (displaceFor: number | null) =>
            authApi.stationLogin({
                payroll_number: payroll.trim(),
                pin,
                workplace_code: code,
                ...(displaceFor === null
                    ? {}
                    : { displace: true, expected_occupant_id: displaceFor }),
            }),
        onMutate: () => setError(null),
        onSuccess: (result, displaceFor) => {
            if (result.result === 'occupied' && result.occupant) {
                setOccupantChanged(
                    displaceFor !== null && result.occupant.worker_id !== displaceFor,
                );
                setOccupant(result.occupant);
                return;
            }
            // The header draws whoever the station query says is bound; put
            // the answer there at once, then read the table again for the rest.
            queryClient.setQueryData<StationView>(productionKeys.station(code), (prev) =>
                prev ? { ...prev, binding: result.binding } : prev,
            );
            void queryClient.invalidateQueries({ queryKey: productionKeys.station(code) });
            // The session this login opened in the station's browser is what
            // turns the cabinet panel's read half into the table's controls
            // («Т-2a»), so the panel reads it again now rather than in 30 s.
            void queryClient.invalidateQueries({ queryKey: authKeys.myTable() });
            forget();
            onClose();
        },
        onError: (refusal) => {
            // Back to the form with the sentence, and the digits gone: a PIN
            // left in a field on a shared screen is a PIN for the next person.
            setOccupant(null);
            setOccupantChanged(false);
            setPin('');
            setError(stationErrorText(refusal));
        },
    });

    const cancel = () => {
        forget();
        onClose();
    };

    // An Effect Event, so the station's own re-renders (a scan, a socket
    // update) hand it a new onClose without restarting the countdown; only
    // what the person does restarts it.
    const forgetWhenIdle = useEffectEvent(() => cancel());
    const holdsCredentials = payroll !== '' || pin !== '' || occupant !== null;
    useEffect(() => {
        if (!isOpen || !holdsCredentials || login.isPending) return;
        const timer = window.setTimeout(() => forgetWhenIdle(), STATION_LOGIN_IDLE_MS);
        return () => window.clearTimeout(timer);
    }, [isOpen, holdsCredentials, login.isPending, payroll, pin, occupant, occupantChanged]);

    const canSubmit = payroll.trim() !== '' && pin !== '' && !login.isPending;

    const submit = (event: { preventDefault: () => void }) => {
        event.preventDefault();
        if (canSubmit) login.mutate(null);
    };

    const refusal = error && (
        <p
            role="alert"
            className="mt-4 rounded-md border border-danger/30 bg-danger/15 p-3 text-sm font-semibold text-danger"
        >
            {error}
        </p>
    );

    if (occupant) {
        return (
            <Modal
                isOpen={isOpen}
                onClose={cancel}
                dismissible={!login.isPending}
                title={OCCUPIED_COPY.title(tableLabel)}
                footer={
                    <>
                        <Button
                            variant="secondary"
                            size="lg"
                            onClick={cancel}
                            disabled={login.isPending}
                        >
                            Скасувати
                        </Button>
                        <Button
                            size="lg"
                            onClick={() => login.mutate(occupant.worker_id)}
                            isLoading={login.isPending}
                        >
                            {OCCUPIED_COPY.displace}
                        </Button>
                    </>
                }
            >
                {occupantChanged && (
                    // Above the name, so it is read before the new face.
                    <p
                        role="alert"
                        className="mb-4 rounded-md border border-warning/40 bg-warning/15 p-3 text-sm font-semibold text-warning"
                    >
                        {OCCUPIED_COPY.occupantChanged}
                    </p>
                )}
                <div className="flex items-center gap-4">
                    <Avatar name={occupant.full_name} size="lg" />
                    <div className="min-w-0">
                        <p className="text-lg font-semibold text-ink">{occupant.full_name}</p>
                        {occupant.post_label && (
                            <p className="text-sm text-ink-muted">{occupant.post_label}</p>
                        )}
                        <p className="text-sm text-ink-muted">
                            {OCCUPIED_COPY.since(occupant.bound_at)}
                        </p>
                    </div>
                </div>
                <p className="mt-5 text-base leading-relaxed text-ink-muted">
                    {OCCUPIED_COPY.consequence}
                </p>
            </Modal>
        );
    }

    return (
        <Modal
            isOpen={isOpen}
            onClose={cancel}
            dismissible={!login.isPending}
            title="Увійти паролем"
            description={`Стіл «${tableLabel}»`}
            footer={
                <>
                    <Button
                        variant="secondary"
                        size="lg"
                        onClick={cancel}
                        disabled={login.isPending}
                    >
                        Скасувати
                    </Button>
                    <Button
                        type="submit"
                        form={formId}
                        size="lg"
                        disabled={!canSubmit}
                        isLoading={login.isPending}
                    >
                        Увійти і зайняти стіл
                    </Button>
                </>
            }
        >
            <form id={formId} onSubmit={submit} noValidate className="flex flex-col gap-4">
                <Input
                    label="Табельний номер"
                    inputMode="numeric"
                    autoComplete="off"
                    inputSize="lg"
                    value={payroll}
                    disabled={login.isPending}
                    onChange={(e) => setPayroll(e.target.value)}
                />
                <Input
                    label="Пароль для столу"
                    type="password"
                    inputMode="numeric"
                    autoComplete="off"
                    maxLength={6}
                    inputSize="lg"
                    value={pin}
                    disabled={login.isPending}
                    onChange={(e) => setPin(e.target.value.replace(/[^0-9]/g, '').slice(0, 6))}
                />
            </form>
            {refusal}
        </Modal>
    );
}
