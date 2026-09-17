import { useState } from 'react';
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
import PrintTargetList from '@/features/staff/PrintTargetList';
import {
    ROLES,
    clampAmount,
    printRoleOf,
    roleHint,
    type PrintFor,
} from '@/features/staff/printTargets';
import { useWorkersQuery } from '@/features/foreman/api/foremanQueries';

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

/** The label kinds, in the order the tab strip shows them. */
type PrintTab = 'worker' | 'trainee' | 'battery' | 'spec' | 'box';

// The two refusals `submit_mobile_print_job` would answer with, said here
// before the request rather than after it («Л-1»). The tab stays in the strip
// — it is the tab this screen is named after, and a hole in a strip reads as a
// broken build — but its body is a sentence and no form, so nothing on screen
// can offer a name the printer would then refuse. Word for word from
// `printer_service.py`: one rule, said the same way wherever it is said.
const NO_RIGHT =
    'Друк за іншого працівника: у вас немає права «Друкує етикетки за інших». ' +
    'Попросіть директора додати його вашій посаді.';
const NO_TRADE =
    "Друк за іншого працівника: ваша посада не прив'язана до жодної ділянки, " +
    'а без права «Бачить явку і виробіток усіх» друк за інших можливий лише ' +
    'для своєї ділянки. Попросіть директора додати це право вашій посаді.';
const SELF_PRINT = 'Етикетку собі друкують у кабінеті: вкладка «Друк» → «Друк етикетки».';

export default function PrintPanel({
    foremanCode,
    permissions = [],
    printFor = 'nobody',
}: {
    foremanCode: string;
    // From the session, never from a role name on the client: gating on roles
    // here is what once locked the director out of a panel built for them.
    permissions?: string[];
    /**
     * How far this session may print for other people, as the server computed
     * it once in `GET /foreman/check-session` («Л-1»).
     *
     * Not recomputed here from `permissions`: the answer is a right AND a
     * post's trade, and the client holds only half of that. The default is the
     * closed one — a caller that has not been taught to thread the flag offers
     * nothing rather than offering a list of names the print route refuses.
     */
    printFor?: PrintFor;
}) {
    const toast = useToast();
    const canPrintForOthers = printFor !== 'nobody';
    // No roster request at all when nobody may be printed for: the route is
    // gated on `submit_reports`, which such a bundle may well hold, so it
    // would answer with the plant's names and payroll numbers for a screen
    // that can do nothing with them.
    const workersQuery = useWorkersQuery(canPrintForOthers ? foremanCode : null);

    // Nothing is remembered between visits on purpose: whoever opens «Друк»
    // is holding a roll of worker labels far more often than anything else.
    const [tab, setTab] = useState<PrintTab>('worker');

    // --- Worker labels ---
    const [targetCode, setTargetCode] = useState('');
    const [role, setRole] = useState<PrintRole>('solderer');
    const [amount, setAmount] = useState('1');
    const [startFrom, setStartFrom] = useState('1');
    const [targetError, setTargetError] = useState<string | null>(null);

    const picked = targetCode
        ? workersQuery.data?.find((w) => w.unique_code === targetCode)
        : undefined;
    const hintedRole = printRoleOf(picked);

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
            {/* Five tabs on a senior's phone, and this is the strip he
                actually meets after tapping «Друк» in the dock. */}
            <Tabs
                tabs={tabs}
                active={tab}
                onChange={(id) => setTab(id as PrintTab)}
                label="Що друкуємо"
                scrollHint
            />

            <TabPanel id="worker" active={tab}>
                <Card padding="lg">
                    <h2 className="mb-1 text-lg font-semibold tracking-tight text-ink">
                        Етикетки працівника
                    </h2>

                    {!canPrintForOthers ? (
                        <div className="flex flex-col gap-3">
                            <p className="m-0 text-sm font-semibold text-ink">
                                {permissions.includes('print_for_others') ? NO_TRADE : NO_RIGHT}
                            </p>
                            <p className="m-0 text-sm text-ink-muted">{SELF_PRINT}</p>
                        </div>
                    ) : (
                        <>
                            <p className="mb-5 text-sm text-ink-muted">
                                Друк за працівника — без сканування QR-коду на планшеті.
                            </p>

                            <form onSubmit={submitWorker} className="flex flex-col gap-4">
                                <PrintTargetList
                                    workers={workersQuery.data}
                                    loadError={workersQuery.error ?? null}
                                    onRetry={() => void workersQuery.refetch()}
                                    selectedCode={targetCode}
                                    onSelect={(code) => {
                                        setTargetCode(code);
                                        setTargetError(null);
                                        // Re-read on every pick: tapping
                                        // through three welders must not carry
                                        // the second man's hand-changed role
                                        // onto the third.
                                        const hinted = printRoleOf(
                                            workersQuery.data?.find((w) => w.unique_code === code),
                                        );
                                        if (hinted) setRole(hinted);
                                    }}
                                    error={targetError}
                                />

                                {/* The hint is the plan's own sentence: this
                                    dropdown wears the two post names, and it
                                    decides the sticker, not the job. Since
                                    «Л-1» it also says where the value on
                                    screen came from. */}
                                <Select
                                    label="Роль"
                                    value={role}
                                    onChange={(e) => setRole(e.target.value as PrintRole)}
                                    options={ROLES}
                                    hint={roleHint(hintedRole, !!picked)}
                                />

                                <div className="flex gap-3">
                                    <Input
                                        label="Кількість"
                                        type="tel"
                                        inputMode="numeric"
                                        value={amount}
                                        onChange={(e) =>
                                            setAmount(e.target.value.replace(/\D/g, ''))
                                        }
                                        onBlur={() => setAmount(String(clampAmount(amount)))}
                                        hint="1–1000"
                                    />
                                    <Input
                                        label="Почати з №"
                                        type="tel"
                                        inputMode="numeric"
                                        value={startFrom}
                                        onChange={(e) =>
                                            setStartFrom(e.target.value.replace(/\D/g, ''))
                                        }
                                        onBlur={() => setStartFrom(String(clampAmount(startFrom)))}
                                        hint="Наскрізна нумерація"
                                    />
                                </div>

                                <LabelPreview
                                    request={workerPreview}
                                    placeholder="Оберіть працівника, щоб побачити етикетку"
                                    caption={workerRunCaption}
                                />

                                <Button
                                    type="submit"
                                    size="lg"
                                    isLoading={workerPrintMut.isPending}
                                >
                                    Друкувати етикетки
                                </Button>
                            </form>
                        </>
                    )}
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
