import { useMemo, useState } from 'react';
import { useMutation } from '@tanstack/react-query';

import { Button, Input, LabelPreview, Select, Switch, useToast } from '@/components/ui';
import { staffApi, type PrintableBattery } from '@/api/staff.api';

/**
 * The big battery label — everything the card has filled in.
 *
 * Two things make this form different from the small one above it. The wording
 * is not in the code at all: it is the lines of the battery card, so a new item
 * is added in «Батареї» and appears here. And the label is drawn rather than
 * spelled in printer commands, so the picture on the right is the sticker —
 * the same function draws both.
 *
 * The switches leave a line off THIS run without touching the card. Printing a
 * batch without «Елементи» is a decision about one batch, and it must not clear
 * a value somebody typed.
 */

const MAX_AMOUNT = 1000;

const clampAmount = (raw: string): number => {
    const digits = raw.replace(/\D/g, '');
    if (!digits) return 1;
    return Math.min(MAX_AMOUNT, Math.max(1, parseInt(digits, 10)));
};

export default function BatterySpecPrintForm({ batteries }: { batteries: PrintableBattery[] }) {
    const toast = useToast();

    const [batteryId, setBatteryId] = useState('');
    const [skipped, setSkipped] = useState<number[]>([]);
    const [amount, setAmount] = useState('1');

    const battery = batteries.find((b) => String(b.id) === batteryId);

    // A line with no value is not printed — that is the whole of the owner's
    // «автоматически», and the server applies the same rule. Offering a switch
    // for a row that cannot appear would be a switch that does nothing.
    const printable = useMemo(
        () => (battery?.label_lines ?? []).filter((line) => line.value.trim()),
        [battery],
    );

    const kept = printable.filter((line) => !skipped.includes(line.position));
    // `null` means «everything the card has», which is not the same list as
    // «the positions that happen to be filled in today» — the card may change
    // between this render and the print.
    const includePositions = kept.length === printable.length ? null : kept.map((l) => l.position);

    const previewRequest = battery
        ? {
              kind: 'battery_spec' as const,
              batteryId: battery.id,
              ...(includePositions ? { includePositions } : {}),
          }
        : null;

    const printMut = useMutation({
        mutationFn: () =>
            staffApi.printBatterySpecLabels(
                Number(batteryId),
                clampAmount(amount),
                includePositions,
            ),
        onSuccess: (res) => toast.success(res.message || 'Відправлено на принтер'),
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const submit = (e: React.SyntheticEvent) => {
        e.preventDefault();
        if (!battery) {
            toast.error('Оберіть батарею');
            return;
        }
        if (kept.length === 0) {
            toast.error('Не залишилось жодного рядка — друкувати нічого');
            return;
        }
        printMut.mutate();
    };

    return (
        <form onSubmit={submit} className="flex flex-col gap-4">
            <Select
                label="Батарея"
                placeholder="Оберіть батарею"
                value={batteryId}
                onChange={(e) => {
                    setBatteryId(e.target.value);
                    // The positions belong to the card that was open: keeping
                    // them would silently drop line 3 of a different battery.
                    setSkipped([]);
                }}
                options={batteries.map((b) => ({ value: String(b.id), label: b.name }))}
            />

            {battery && printable.length === 0 && (
                <p className="text-sm text-warning">
                    У картці цієї батареї не заповнено жодного рядка. Заповніть їх у розділі
                    «Батареї» — порожні рядки не друкуються.
                </p>
            )}

            {printable.length > 0 && (
                <div className="flex flex-col gap-2">
                    <span className="text-sm font-medium text-ink-muted">Рядки на наклейці</span>
                    {printable.map((line) => (
                        <Switch
                            key={line.position}
                            label={line.label}
                            description={line.value}
                            checked={!skipped.includes(line.position)}
                            onChange={(on) =>
                                setSkipped((prev) =>
                                    on
                                        ? prev.filter((p) => p !== line.position)
                                        : [...prev, line.position],
                                )
                            }
                        />
                    ))}
                </div>
            )}

            <LabelPreview
                request={previewRequest}
                placeholder="Оберіть батарею"
                caption="Малюнок такого ж розміру, як рулон у принтері."
            />

            <Input
                label="Кількість"
                type="tel"
                inputMode="numeric"
                value={amount}
                onChange={(e) => setAmount(e.target.value.replace(/\D/g, ''))}
                onBlur={() => setAmount(String(clampAmount(amount)))}
                hint="1–1000"
            />

            <Button type="submit" size="lg" isLoading={printMut.isPending}>
                Друкувати великі наклейки
            </Button>
        </form>
    );
}
