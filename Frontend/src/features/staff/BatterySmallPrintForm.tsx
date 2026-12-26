import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';

import { Button, Input, LabelPreview, Select, useToast } from '@/components/ui';
import { staffApi, type PrintableBattery } from '@/api/staff.api';
import FitWarning from '@/features/production/FitWarning';
import { clampAmount } from '@/features/staff/printTargets';

/**
 * The small battery sticker (65 × 20): the name and the weight from the card,
 * and the month of manufacture typed here.
 *
 * It lived inline in `PrintPanel.tsx` until «Р-19» (20.09.2026) folded the two
 * battery tabs into one «Батареї» tab: the battery is picked there, once, and
 * this form prints the size the person chose for it. The printer and its queue
 * are the same as before — only where the battery is chosen moved.
 */
export default function BatterySmallPrintForm({ battery }: { battery: PrintableBattery }) {
    const toast = useToast();

    const now = new Date();
    const [month, setMonth] = useState(String(now.getMonth() + 1).padStart(2, '0'));
    const [year, setYear] = useState(String(now.getFullYear()));
    const [amount, setAmount] = useState('1');

    const dateStr = `${month}.${year}`;

    const printMut = useMutation({
        networkMode: 'always',
        mutationFn: () => staffApi.printBatteryLabels(battery.id, dateStr, clampAmount(amount)),
        onSuccess: (res) => toast.success(res.message || 'Черга батарей запущена'),
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const submit = (e: React.SyntheticEvent) => {
        e.preventDefault();
        printMut.mutate();
    };

    return (
        <form onSubmit={submit} className="flex flex-col gap-4">
            <div className="flex gap-3">
                <Select
                    label="Місяць"
                    value={month}
                    onChange={(e) => setMonth(e.target.value)}
                    options={Array.from({ length: 12 }, (_, i) => {
                        const m = String(i + 1).padStart(2, '0');
                        return { value: m, label: m };
                    })}
                />
                <Select
                    label="Рік"
                    value={year}
                    onChange={(e) => setYear(e.target.value)}
                    options={Array.from({ length: 6 }, (_, i) => {
                        const y = String(now.getFullYear() - 1 + i);
                        return { value: y, label: y };
                    })}
                />
            </div>

            <Input
                label="Кількість"
                type="tel"
                inputMode="numeric"
                value={amount}
                onChange={(e) => setAmount(e.target.value.replace(/\D/g, ''))}
                onBlur={() => setAmount(String(clampAmount(amount)))}
                hint="1-1000"
            />

            <LabelPreview
                request={{ kind: 'battery_small', batteryId: battery.id, dateStr }}
                placeholder="Оберіть батарею, щоб побачити наклейку"
                caption="Назва і вага - з картки батареї. Порожня вага прибирає рядок."
            />

            <FitWarning text={battery.fit_warnings?.battery_small} />

            <Button type="submit" size="lg" variant="secondary" isLoading={printMut.isPending}>
                Друкувати малі наклейки
            </Button>
        </form>
    );
}
