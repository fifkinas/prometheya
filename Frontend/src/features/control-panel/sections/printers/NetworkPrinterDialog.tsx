import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';

import { staffApi } from '@/api/staff.api';
import { Button, Input, Modal, Select } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import { isPhoneWidth, ROLL_OPTIONS } from '../devices/words';

interface NetworkPrinterDialogProps {
    isOpen: boolean;
    onClose: () => void;
    /** The new card's name, for the line the tab writes after it. */
    onAdded: (label: string) => void;
}

/**
 * «Додати мережевий принтер» («Т-3», 03.10.2026).
 *
 * A Godex with Ethernet, written to by the server on port 9100 — the printer
 * at a table whose screen is a tablet, because a tablet cannot drive a USB
 * one. Three fields and no discovery: a Godex answers no broadcast, so the
 * address is read off the printer's self-test page and fixed on the router.
 *
 * Whether anything answers at that address is not asked here: the card says
 * it within twenty seconds (the poller), and «Тестовий друк» proves it on
 * paper. The server refuses an address outside the plant's own network with a
 * sentence that names the ranges, and that sentence is shown here, in place.
 */
export default function NetworkPrinterDialog({
    isOpen,
    onClose,
    onAdded,
}: NetworkPrinterDialogProps) {
    const [label, setLabel] = useState('');
    const [address, setAddress] = useState('');
    const [roll, setRoll] = useState('30x20');
    const [error, setError] = useState<string | null>(null);

    const reset = () => {
        setLabel('');
        setAddress('');
        setRoll('30x20');
        setError(null);
    };

    const close = () => {
        reset();
        onClose();
    };

    const add = useMutation({
        mutationFn: () =>
            staffApi.createNetworkPrinter({
                label_uk: label.trim(),
                address: address.trim(),
                roll,
            }),
        onSuccess: () => {
            const named = label.trim() || `Мережевий принтер ${address.trim()}`;
            reset();
            onAdded(named);
        },
        onError: (caught) => setError(stationErrorText(caught)),
    });

    return (
        <Modal
            isOpen={isOpen}
            onClose={close}
            title="Додати мережевий принтер"
            size="md"
            placement={isPhoneWidth() ? 'bottom' : 'center'}
        >
            <div className="flex flex-col gap-4">
                <p className="m-0 text-sm text-ink-muted">
                    Принтер з Ethernet, у який сервер друкує напряму, — для стола, де замість ПК
                    стоїть планшет. Адресу видно на самотесті принтера; закріпіть її за принтером на
                    роутері, інакше після перезапуску він може отримати іншу.
                </p>
                <Input
                    label="Назва"
                    value={label}
                    onChange={(e) => setLabel(e.target.value)}
                    placeholder="Принтер столу «Збирання 2»"
                    hint="Порожня — назвемо за адресою."
                />
                <Input
                    label="Адреса в мережі"
                    value={address}
                    inputMode="decimal"
                    autoComplete="off"
                    onChange={(e) => {
                        setAddress(e.target.value);
                        setError(null);
                    }}
                    placeholder="192.168.0.60"
                />
                <Select
                    label="Рулон"
                    options={ROLL_OPTIONS}
                    value={roll}
                    onChange={(e) => setRoll(e.target.value)}
                    hint="Рулон можна змінити потім у картці принтера."
                />

                {error && (
                    <p role="alert" className="m-0 text-sm font-semibold text-danger">
                        {error}
                    </p>
                )}

                <div className="flex flex-wrap justify-end gap-2">
                    <Button variant="ghost" onClick={close}>
                        Скасувати
                    </Button>
                    <Button
                        variant="primary"
                        isLoading={add.isPending}
                        disabled={address.trim() === ''}
                        onClick={() => add.mutate()}
                    >
                        Додати принтер
                    </Button>
                </div>
            </div>
        </Modal>
    );
}
