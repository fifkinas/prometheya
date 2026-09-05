import { useMemo, useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';

import {
    Button,
    Card,
    Input,
    LabelPreview,
    Select,
    TabPanel,
    Tabs,
    useToast,
} from '@/components/ui';
import { staffApi, type PrintRole } from '@/api/staff.api';
import { staffKeys } from '@/api/queryKeys';
import BatterySpecPrintForm from '@/features/staff/BatterySpecPrintForm';
import BoxPrintForm from '@/features/staff/BoxPrintForm';
import TraineePrintForm from '@/features/staff/TraineePrintForm';
import { useWorkersQuery } from '@/features/foreman/api/foremanQueries';
import type { WorkerInfo } from '@/types';

/**
 * Label printing from a management dashboard.
 *
 * All three printers were previously reachable only from the wall kiosk: worker
 * labels required the worker to scan the QR themselves, and battery labels
 * broke outright once /print/battery started demanding a session, since the
 * kiosk's battery screen is anonymous. A foreman with a signed-in session can
 * do all of it from here — and only from here: the tablet in the shop shows a
 * QR code and nothing else.
 *
 * The battery list is the plant's own catalogue, not `['6s3p', '3s9p']` as it
 * was until the third printer arrived; every battery added after that literal
 * was written simply could not be printed.
 *
 * Five stickers, one tab each. They used to be five cards stacked in a 560px
 * column -- fine on the tablet it was drawn for, and about a metre of scrolling
 * on the desktop where the director actually prints, the owner on 21.08.2026:
 * «на компе вниз листать не удобно».
 *
 * Every tab shows the label before it prints. The two here were the last two
 * without a preview, and they are the two the plant prints most often -- the
 * only reason they were left out is that nothing could draw them until their
 * generators started describing a layout instead of formatting a string.
 */

const ROLES: { value: PrintRole; label: string }[] = [
    { value: 'solderer', label: 'Паяльник' },
    { value: 'welder', label: 'Зварник' },
];

const clampAmount = (raw: string): number => {
    const digits = raw.replace(/\D/g, '');
    if (!digits) return 1;
    return Math.min(1000, Math.max(1, parseInt(digits, 10)));
};

/** The label kinds, in the order the tab strip shows them. */
type PrintTab = 'worker' | 'trainee' | 'battery' | 'spec' | 'box';

export default function PrintPanel({
    foremanCode,
    permissions = [],
}: {
    foremanCode: string;
    // From the session, never from a role name on the client: gating on roles
    // here is what once locked the director out of a panel built for them.
    permissions?: string[];
}) {
    const toast = useToast();
    const { data: workers = [] } = useWorkersQuery(foremanCode);

    // Nothing is remembered between visits on purpose: whoever opens «Друк»
    // is holding a roll of worker labels far more often than anything else.
    const [tab, setTab] = useState<PrintTab>('worker');

    // --- Worker labels ---
    const [targetCode, setTargetCode] = useState('');
    const [role, setRole] = useState<PrintRole>('solderer');
    const [amount, setAmount] = useState('1');
    const [startFrom, setStartFrom] = useState('1');
    const [targetError, setTargetError] = useState<string | null>(null);

    // --- Battery labels ---
    const now = new Date();
    const [batteryId, setBatteryId] = useState('');
    const [month, setMonth] = useState(String(now.getMonth() + 1).padStart(2, '0'));
    const [year, setYear] = useState(String(now.getFullYear()));
    const [batteryAmount, setBatteryAmount] = useState('1');

    // One request for all three battery forms. Its own route under
    // `print_labels`, not the director's catalogue — that one asks for
    // `view_all_logs`, which a foreman holds only by accident of their bundle.
    const { data: batteries = [] } = useQuery({
        queryKey: staffKeys.printableBatteries(),
        queryFn: staffApi.getPrintableBatteries,
        staleTime: 5 * 60 * 1000,
    });

    const workerOptions = useMemo(
        () =>
            (Array.isArray(workers) ? workers : [])
                .filter((w: WorkerInfo) => w && !w.is_hidden && w.unique_code)
                .sort((a: WorkerInfo, b: WorkerInfo) =>
                    (a.full_name || '').localeCompare(b.full_name || ''),
                )
                .map((w: WorkerInfo) => ({
                    value: w.unique_code,
                    label: `${w.full_name} — № ${w.unique_code}`,
                })),
        [workers],
    );

    const workerPrintMut = useMutation({
        mutationFn: () =>
            staffApi.printWorkerLabels(
                targetCode,
                role,
                clampAmount(amount),
                clampAmount(startFrom),
            ),
        onSuccess: (res) => toast.success(res.message || 'Відправлено на принтер'),
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const batteryPrintMut = useMutation({
        mutationFn: () =>
            staffApi.printBatteryLabels(
                Number(batteryId),
                `${month}.${year}`,
                clampAmount(batteryAmount),
            ),
        onSuccess: (res) => toast.success(res.message || 'Черга батарей запущена'),
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    // Null until somebody is chosen: the hook does not fire, and the card shows
    // its placeholder rather than an error about a code that is simply not
    // typed yet. `startFrom` is in here because it is printed on the sticker —
    // the picture is the first of the run, and getting the first number wrong
    // is the mistake that ruins a whole stack.
    const workerPreview = targetCode
        ? {
              kind: 'people' as const,
              workerCode: targetCode,
              role,
              startFrom: clampAmount(startFrom),
          }
        : null;

    const batteryPreview = batteryId
        ? {
              kind: 'battery_small' as const,
              batteryId: Number(batteryId),
              dateStr: `${month}.${year}`,
          }
        : null;

    const workerRunCaption = (() => {
        const count = clampAmount(amount);
        const first = clampAmount(startFrom);
        if (count === 1) return `Одна етикетка, № ${first}.`;
        return `Показано першу з ${count}. Номери ${first}–${first + count - 1}.`;
    })();

    const submitWorker = (e: React.SyntheticEvent) => {
        e.preventDefault();
        if (!targetCode) {
            setTargetError('Оберіть працівника');
            return;
        }
        setTargetError(null);
        workerPrintMut.mutate();
    };

    const submitBattery = (e: React.SyntheticEvent) => {
        e.preventDefault();
        if (!batteryId) {
            toast.error('Оберіть батарею');
            return;
        }
        batteryPrintMut.mutate();
    };

    const batteryOptions = batteries.map((b) => ({ value: String(b.id), label: b.name }));

    // Built here rather than as a module constant: «Стажери» is a permission
    // away, and a tab strip that draws a tab nobody may open is a strip with a
    // hole in it.
    const tabs = [
        { id: 'worker', label: 'Працівники' },
        ...(permissions.includes('print_trainee_labels')
            ? [{ id: 'trainee', label: 'Стажери' }]
            : []),
        { id: 'battery', label: 'Батареї' },
        { id: 'spec', label: 'Великі наклейки' },
        { id: 'box', label: 'Коробки' },
    ];

    // The three battery tabs all need the catalogue, so all three say the same
    // thing when it is empty -- and it says where the batteries come from,
    // because the person reading it is not the person who enters them.
    const noBatteries = (
        <p className="m-0 text-sm text-ink-muted">
            Жодної батареї не заведено. Картки батарей створює «Директор» у розділі «Батареї» — там
            же вказують вагу, кількість у коробці та рядки наклейки.
        </p>
    );

    return (
        <div className="mx-auto flex w-full max-w-[560px] flex-col gap-4">
            <Tabs tabs={tabs} active={tab} onChange={(id) => setTab(id as PrintTab)} />

            <TabPanel id="worker" active={tab}>
                <Card padding="lg">
                    <h2 className="mb-1 text-lg font-semibold tracking-tight text-ink">
                        Етикетки працівника
                    </h2>
                    <p className="mb-5 text-sm text-ink-muted">
                        Друк за працівника — без сканування QR-коду на планшеті.
                    </p>

                    <form onSubmit={submitWorker} className="flex flex-col gap-4">
                        <Select
                            label="Працівник"
                            placeholder="Оберіть працівника"
                            value={targetCode}
                            onChange={(e) => {
                                setTargetCode(e.target.value);
                                setTargetError(null);
                            }}
                            options={workerOptions}
                            error={targetError || undefined}
                        />

                        <Select
                            label="Роль"
                            value={role}
                            onChange={(e) => setRole(e.target.value as PrintRole)}
                            options={ROLES}
                        />

                        <div className="flex gap-3">
                            <Input
                                label="Кількість"
                                type="tel"
                                inputMode="numeric"
                                value={amount}
                                onChange={(e) => setAmount(e.target.value.replace(/\D/g, ''))}
                                onBlur={() => setAmount(String(clampAmount(amount)))}
                                hint="1–1000"
                            />
                            <Input
                                label="Почати з №"
                                type="tel"
                                inputMode="numeric"
                                value={startFrom}
                                onChange={(e) => setStartFrom(e.target.value.replace(/\D/g, ''))}
                                onBlur={() => setStartFrom(String(clampAmount(startFrom)))}
                                hint="Наскрізна нумерація"
                            />
                        </div>

                        <LabelPreview
                            request={workerPreview}
                            placeholder="Оберіть працівника, щоб побачити етикетку"
                            caption={workerRunCaption}
                        />

                        <Button type="submit" size="lg" isLoading={workerPrintMut.isPending}>
                            Друкувати етикетки
                        </Button>
                    </form>
                </Card>
            </TabPanel>

            <TabPanel id="trainee" active={tab}>
                <Card padding="lg">
                    <h2 className="mb-1 text-lg font-semibold tracking-tight text-ink">
                        Етикетки для стажерів
                    </h2>
                    <p className="mb-5 text-sm text-ink-muted">
                        Для того, хто ще не оформлений — номер вписують від руки.
                    </p>
                    <TraineePrintForm />
                </Card>
            </TabPanel>

            <TabPanel id="battery" active={tab}>
                <Card padding="lg">
                    <h2 className="mb-1 text-lg font-semibold tracking-tight text-ink">
                        Маленькі етикетки батарей
                    </h2>
                    <p className="mb-5 text-sm text-ink-muted">
                        Назва і вага — з картки батареї. Окремий принтер, окрема черга.
                    </p>

                    {batteries.length === 0 ? (
                        noBatteries
                    ) : (
                        <form onSubmit={submitBattery} className="flex flex-col gap-4">
                            <Select
                                label="Батарея"
                                placeholder="Оберіть батарею"
                                value={batteryId}
                                onChange={(e) => setBatteryId(e.target.value)}
                                options={batteryOptions}
                            />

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
                                value={batteryAmount}
                                onChange={(e) =>
                                    setBatteryAmount(e.target.value.replace(/\D/g, ''))
                                }
                                onBlur={() => setBatteryAmount(String(clampAmount(batteryAmount)))}
                                hint="1–1000"
                            />

                            <LabelPreview
                                request={batteryPreview}
                                placeholder="Оберіть батарею, щоб побачити наклейку"
                                caption="Назва і вага — з картки батареї. Порожня вага прибирає рядок."
                            />

                            <Button
                                type="submit"
                                size="lg"
                                variant="secondary"
                                isLoading={batteryPrintMut.isPending}
                            >
                                Друкувати батареї
                            </Button>
                        </form>
                    )}
                </Card>
            </TabPanel>

            <TabPanel id="spec" active={tab}>
                <Card padding="lg">
                    <h2 className="mb-1 text-lg font-semibold tracking-tight text-ink">
                        Великі наклейки на батарею
                    </h2>
                    <p className="mb-5 text-sm text-ink-muted">
                        Усе, що заповнено в картці батареї. Порожній рядок не друкується.
                    </p>
                    {batteries.length === 0 ? (
                        noBatteries
                    ) : (
                        <BatterySpecPrintForm batteries={batteries} />
                    )}
                </Card>
            </TabPanel>

            <TabPanel id="box" active={tab}>
                <Card padding="lg">
                    <h2 className="mb-1 text-lg font-semibold tracking-tight text-ink">
                        Наклейки на коробки
                    </h2>
                    <p className="mb-5 text-sm text-ink-muted">
                        Назва, кількість у коробці та дата виробництва.
                    </p>
                    {batteries.length === 0 ? noBatteries : <BoxPrintForm batteries={batteries} />}
                </Card>
            </TabPanel>
        </div>
    );
}
