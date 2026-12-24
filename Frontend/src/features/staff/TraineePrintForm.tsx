import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';

import { Button, Input, LabelPreview, useToast } from '@/components/ui';
import { staffApi } from '@/api/staff.api';

/**
 * Labels for a trainee — a print that belongs to nobody.
 *
 * A trainee turns up for a trial day and has no worker card, so there is no
 * one to pick from a list: the number is typed. The first five are buttons
 * because that is the everyday case (the senior is handed one or two people at
 * a time), and «Інший» opens the field for the rest of the series — the plant
 * counts trainees straight through, so «21» is an ordinary Tuesday.
 *
 * The same form serves the foreman's panel and the phone cabinet; the right to
 * see it at all (`print_trainee_labels`) is checked by whoever renders it, and
 * again by the backend.
 */

const QUICK_NUMBERS = [1, 2, 3, 4, 5];

const MAX_TRAINEE = 999;
const MAX_AMOUNT = 1000;

/** Keeps a typed value inside what the backend will accept. */
const clamp = (raw: string, max: number): number => {
    const digits = raw.replace(/\D/g, '');
    if (!digits) return 1;
    return Math.min(max, Math.max(1, parseInt(digits, 10)));
};

// «21» on the screen is «Ст_021» on the label. Not exported: a second export
// from a component file costs fast refresh, and the padding rule is asserted
// through what the form renders anyway.
const traineeLabelText = (n: number): string => `Ст_${String(n).padStart(3, '0')}`;

export default function TraineePrintForm({ onPrinted }: { onPrinted?: () => void }) {
    const toast = useToast();

    const [number, setNumber] = useState(1);
    // The field is separate state, not a number: it has to be able to be empty
    // while a person is typing, and `0` is not empty.
    const [customOpen, setCustomOpen] = useState(false);
    const [custom, setCustom] = useState('');
    const [amount, setAmount] = useState('1');
    const [startFrom, setStartFrom] = useState('1');

    const printMut = useMutation({
        networkMode: 'always',
        mutationFn: () =>
            staffApi.printTraineeLabels(number, clamp(amount, MAX_AMOUNT), clamp(startFrom, 999)),
        onSuccess: (res) => {
            toast.success(res.message || 'Відправлено на принтер');
            onPrinted?.();
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const pickQuick = (n: number) => {
        setNumber(n);
        setCustomOpen(false);
        setCustom('');
    };

    const openCustom = () => {
        setCustomOpen(true);
        // Carry the current choice into the field, so «Інший» after «Стажер 3»
        // starts from 3 instead of blanking what was already selected.
        setCustom(String(number));
    };

    const startNumber = clamp(startFrom, 999);
    const sheetCount = clamp(amount, MAX_AMOUNT);

    // Never null here: unlike the worker tab there is nobody to choose, the
    // number always has a value, and so there is always a sticker to draw.
    const previewRequest = {
        kind: 'people' as const,
        traineeNumber: number,
        role: 'trainee' as const,
        startFrom: startNumber,
    };

    const submit = (e: React.SyntheticEvent) => {
        e.preventDefault();
        printMut.mutate();
    };

    return (
        <form onSubmit={submit} className="flex flex-col gap-4">
            <div>
                <span className="mb-2 block text-sm font-medium text-ink-muted">Стажер</span>
                <div className="flex flex-wrap gap-2">
                    {QUICK_NUMBERS.map((n) => (
                        <Button
                            key={n}
                            type="button"
                            size="sm"
                            variant={!customOpen && number === n ? 'primary' : 'outline'}
                            aria-pressed={!customOpen && number === n}
                            onClick={() => pickQuick(n)}
                        >
                            {n}
                        </Button>
                    ))}
                    <Button
                        type="button"
                        size="sm"
                        variant={customOpen ? 'primary' : 'outline'}
                        aria-pressed={customOpen}
                        onClick={openCustom}
                    >
                        Інший
                    </Button>
                </div>
            </div>

            {customOpen && (
                <Input
                    label="Номер стажера"
                    type="tel"
                    inputMode="numeric"
                    autoFocus
                    value={custom}
                    onChange={(e) => {
                        const digits = e.target.value.replace(/\D/g, '');
                        setCustom(digits);
                        if (digits) setNumber(clamp(digits, MAX_TRAINEE));
                    }}
                    onBlur={() => {
                        const n = clamp(custom, MAX_TRAINEE);
                        setNumber(n);
                        setCustom(String(n));
                    }}
                    hint="1-999"
                />
            )}

            <div className="flex gap-3">
                <Input
                    label="Кількість наліпок"
                    type="tel"
                    inputMode="numeric"
                    value={amount}
                    onChange={(e) => setAmount(e.target.value.replace(/\D/g, ''))}
                    onBlur={() => setAmount(String(clamp(amount, MAX_AMOUNT)))}
                    hint="1-1000"
                />
                <Input
                    label="Почати з №"
                    type="tel"
                    inputMode="numeric"
                    value={startFrom}
                    onChange={(e) => setStartFrom(e.target.value.replace(/\D/g, ''))}
                    onBlur={() => setStartFrom(String(clamp(startFrom, 999)))}
                    hint="Наскрізна нумерація"
                />
            </div>

            {/* What will actually come out of the printer, before it comes out
                of the printer: a mistyped number is otherwise found on a rack.
                The line stays above the picture because it is instant and the
                picture is a round trip — on a tablet with a bad connection the
                sentence is still the answer. */}
            <p className="text-sm text-ink-muted">
                На наліпці буде:{' '}
                <span className="font-semibold text-ink">{traineeLabelText(number)}</span>
            </p>

            <LabelPreview
                request={previewRequest}
                caption={
                    sheetCount === 1
                        ? `Одна наліпка, № ${startNumber}.`
                        : `Показано першу з ${sheetCount}. Номери ${startNumber}-${startNumber + sheetCount - 1}.`
                }
            />

            <Button type="submit" size="lg" isLoading={printMut.isPending}>
                Друкувати для стажера
            </Button>
        </form>
    );
}
