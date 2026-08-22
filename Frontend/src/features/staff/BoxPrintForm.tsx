import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';

import { Button, Input, LabelPreview, Select, useToast } from '@/components/ui';
import { staffApi, type PrintableBattery } from '@/api/staff.api';

/**
 * Box labels for a run.
 *
 * The arithmetic is shown before anything is printed, because it is what
 * somebody then counts against a pallet: 100 batteries at 9 to a box is eleven
 * boxes of nine and one of one, and finding that out from the stack coming off
 * the printer is finding it out too late. The owner's example, twice.
 *
 * No numbering — «там нуберация не надо». Two identical boxes carry two
 * identical labels, which is also why they ride one bitmap and a copy count
 * instead of a hundred trips down the USB cable.
 */

const MAX_TOTAL = 100000;
const MAX_BOXES = 1000;
const MAX_PER_BOX = 10000;

const clamp = (raw: string, max: number): number => {
    const digits = raw.replace(/\D/g, '');
    if (!digits) return 1;
    return Math.min(max, Math.max(1, parseInt(digits, 10)));
};

/** «08.2026» — the month this is being printed in. */
const currentMonth = (): string => {
    const now = new Date();
    return `${String(now.getMonth() + 1).padStart(2, '0')}.${now.getFullYear()}`;
};

interface BoxRun {
    units: number;
    labels: number;
}

/**
 * «1 наклейка», «2 наклейки», «5 наклейок».
 *
 * The line above the button counted in one form for every number, so a run of
 * a single box announced itself as «1 наклейок».
 */
const plural = (n: number, one: string, few: string, many: string): string => {
    const teens = n % 100;
    if (teens >= 11 && teens <= 14) return many;
    const last = n % 10;
    if (last === 1) return one;
    if (last >= 2 && last <= 4) return few;
    return many;
};

// The same split the backend makes, shown before the button is pressed. Neither
// this nor `plural` is exported: a second export from a component file costs
// fast refresh, and the arithmetic is asserted through what the form renders.
const boxRuns = (totalUnits: number, unitsPerBox: number): BoxRun[] => {
    if (totalUnits < 1 || unitsPerBox < 1) return [];
    const full = Math.floor(totalUnits / unitsPerBox);
    const remainder = totalUnits % unitsPerBox;
    const runs: BoxRun[] = [];
    if (full) runs.push({ units: unitsPerBox, labels: full });
    if (remainder) runs.push({ units: remainder, labels: 1 });
    return runs;
};

export default function BoxPrintForm({ batteries }: { batteries: PrintableBattery[] }) {
    const toast = useToast();

    const [batteryId, setBatteryId] = useState('');
    const [byTotal, setByTotal] = useState(true);
    const [totalUnits, setTotalUnits] = useState('');
    const [boxes, setBoxes] = useState('1');
    const [perBox, setPerBox] = useState('');
    const [dateStr, setDateStr] = useState(currentMonth);

    const battery = batteries.find((b) => String(b.id) === batteryId);

    const pickBattery = (value: string) => {
        setBatteryId(value);
        // The card's number is a default, not a rule: a run may be packed
        // differently, and the field stays editable afterwards.
        const picked = batteries.find((b) => String(b.id) === value);
        setPerBox(picked?.units_per_box ? String(picked.units_per_box) : '');
    };

    const perBoxNumber = perBox ? clamp(perBox, MAX_PER_BOX) : 0;
    const totalNumber = totalUnits ? clamp(totalUnits, MAX_TOTAL) : 0;
    const runs = byTotal && perBoxNumber ? boxRuns(totalNumber, perBoxNumber) : [];
    const labelCount = byTotal
        ? runs.reduce((sum, run) => sum + run.labels, 0)
        : clamp(boxes, MAX_BOXES);

    // The picture is ONE label, and a run is often two different labels: 100 at
    // 9 to a box is eleven boxes of nine and one box of one. Drawing the number
    // from the field made the preview disagree with the split shown right above
    // it — «1 × У коробці: 5 шт» in the list and «У коробці: 6 шт» in the
    // picture, for an order of 5 that will never fill a box.
    const previewUnits = runs[0]?.units ?? perBoxNumber;
    const lastRun = runs.length > 1 ? runs[runs.length - 1] : undefined;

    const previewRequest =
        battery && previewUnits
            ? {
                  kind: 'box' as const,
                  batteryId: battery.id,
                  unitsPerBox: previewUnits,
                  dateStr,
              }
            : null;

    const printMut = useMutation({
        mutationFn: () =>
            staffApi.printBoxLabels({
                batteryId: Number(batteryId),
                unitsPerBox: perBoxNumber,
                ...(byTotal ? { totalUnits: totalNumber } : { boxes: clamp(boxes, MAX_BOXES) }),
                dateStr,
            }),
        onSuccess: (res) => toast.success(res.message || 'Відправлено на принтер'),
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const submit = (e: React.SyntheticEvent) => {
        e.preventDefault();
        if (!battery) {
            toast.error('Оберіть батарею');
            return;
        }
        if (!perBoxNumber) {
            toast.error('Вкажіть, скільки батарей у коробці');
            return;
        }
        if (byTotal && !totalNumber) {
            toast.error('Вкажіть, скільки всього батарей');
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
                onChange={(e) => pickBattery(e.target.value)}
                options={batteries.map((b) => ({ value: String(b.id), label: b.name }))}
            />

            <div>
                <span className="mb-2 block text-sm font-medium text-ink-muted">Як рахувати</span>
                <div className="flex gap-2">
                    <Button
                        type="button"
                        size="sm"
                        variant={byTotal ? 'primary' : 'outline'}
                        aria-pressed={byTotal}
                        onClick={() => setByTotal(true)}
                    >
                        Всього батарей
                    </Button>
                    <Button
                        type="button"
                        size="sm"
                        variant={byTotal ? 'outline' : 'primary'}
                        aria-pressed={!byTotal}
                        onClick={() => setByTotal(false)}
                    >
                        Однакові коробки
                    </Button>
                </div>
            </div>

            <div className="flex gap-3">
                {byTotal ? (
                    <Input
                        label="Всього батарей"
                        type="tel"
                        inputMode="numeric"
                        value={totalUnits}
                        onChange={(e) => setTotalUnits(e.target.value.replace(/\D/g, ''))}
                        placeholder="100"
                        hint="Скільки зроблено"
                    />
                ) : (
                    <Input
                        label="Коробок"
                        type="tel"
                        inputMode="numeric"
                        value={boxes}
                        onChange={(e) => setBoxes(e.target.value.replace(/\D/g, ''))}
                        onBlur={() => setBoxes(String(clamp(boxes, MAX_BOXES)))}
                        hint="1–1000"
                    />
                )}
                <Input
                    label="У коробці"
                    type="tel"
                    inputMode="numeric"
                    value={perBox}
                    onChange={(e) => setPerBox(e.target.value.replace(/\D/g, ''))}
                    placeholder="9"
                    hint="З картки батареї"
                />
            </div>

            <Input
                label="Дата виробництва"
                value={dateStr}
                onChange={(e) => setDateStr(e.target.value)}
                hint="Місяць і рік, можна змінити"
            />

            {/* The stack, before it is a stack. */}
            {byTotal && runs.length > 0 && (
                <div className="rounded-lg border border-line bg-surface-raised p-3 text-sm">
                    <p className="font-semibold text-ink">
                        {totalNumber} {plural(totalNumber, 'батарея', 'батареї', 'батарей')} по{' '}
                        {perBoxNumber} у коробці — {labelCount}{' '}
                        {plural(labelCount, 'наклейка', 'наклейки', 'наклейок')}
                    </p>
                    <ul className="mt-1 flex flex-col gap-0.5 text-ink-muted">
                        {runs.map((run) => (
                            <li key={run.units}>
                                {run.labels} × «У коробці: {run.units} шт»
                            </li>
                        ))}
                    </ul>
                </div>
            )}

            <LabelPreview
                request={previewRequest}
                placeholder="Оберіть батарею і вкажіть, скільки в коробці"
                caption={
                    lastRun
                        ? `Показано першу коробку. Остання, неповна, буде з написом «У коробці: ${lastRun.units} шт».`
                        : 'Усі коробки отримають однакову наклейку.'
                }
            />

            <Button
                type="submit"
                size="lg"
                variant="secondary"
                isLoading={printMut.isPending}
                disabled={labelCount < 1}
            >
                Друкувати наклейки на коробки
            </Button>
        </form>
    );
}
