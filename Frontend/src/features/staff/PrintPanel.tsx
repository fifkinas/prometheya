import { useId, useMemo, useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';

import {
    Avatar,
    Button,
    Card,
    Input,
    LabelPreview,
    Select,
    Skeleton,
    TabPanel,
    Tabs,
    useToast,
} from '@/components/ui';
import { staffApi, type PrintRole } from '@/api/staff.api';
import { staffKeys } from '@/api/queryKeys';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import BatterySpecPrintForm from '@/features/staff/BatterySpecPrintForm';
import BoxPrintForm from '@/features/staff/BoxPrintForm';
import TraineePrintForm from '@/features/staff/TraineePrintForm';
import { useWorkersQuery } from '@/features/foreman/api/foremanQueries';
import { compareWorkers } from '@/lib/roles';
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

/**
 * Whom the worker labels are printed for: a face, the full name and «№ {code}»
 * per row, found by either of the last two.
 *
 * It was a `<Select>` of «ПІБ — № код» until «К-N8» (owner, 11.09.2026,
 * question 13 (a)): faces, names and numbers, searchable, and picking one is
 * all it does. The rows are the roster `GET /foreman/workers` already sends —
 * for a senior, the same list `print_for_others` lets him print for (his
 * trade, its trainees, management) — so no row is a person the printer route
 * will refuse him.
 *
 * Choosing only, never editing. A post is changed by the foreman or HR from
 * the dossier (`register_workers`), and nothing here suggests otherwise: the
 * row opens nothing and there is no pencil on it. The «Роль» dropdown under
 * the list says it in words too (review of «К-N8», 11.09.2026): its two
 * options are the post labels of `solderer` and `welder` letter for letter,
 * so a senior who has just tapped a face can read «Роль: Зварник» as setting
 * that man's post, when all it picks is which of the two stickers comes out.
 *
 * Ordered by `compareWorkers`, like every list of people (invariant 28). The
 * dropdown sorted by the name alone and without the 'uk' locale.
 *
 * Three states before the rows, and they are told apart (review of «К-N8»,
 * 11.09.2026): no answer yet is a skeleton, a failed load says so with the
 * server's sentence and a way to ask again, and only a roster that came back
 * empty says nobody has been added. The panel used to show that last line for
 * all three, sending a senior whose request had failed to HR for people who
 * were already there. A roster already on screen stays when a later refetch
 * fails, since it is still the list he was choosing from.
 */
function PrintTargetList({
    workers,
    loadError,
    onRetry,
    selectedCode,
    onSelect,
    error,
}: {
    /** `undefined` until the roster has arrived. */
    workers: WorkerInfo[] | undefined;
    loadError: Error | null;
    onRetry: () => void;
    selectedCode: string;
    onSelect: (code: string) => void;
    error: string | null;
}) {
    const [query, setQuery] = useState('');
    const labelId = useId();
    const errorId = useId();

    // Hidden people and rows without a code are nobody a label can carry.
    const roster = useMemo(
        () =>
            (Array.isArray(workers) ? workers : []).filter(
                (w: WorkerInfo) => w && !w.is_hidden && w.unique_code,
            ),
        [workers],
    );

    // Whom the labels will go to, looked up in the whole roster rather than
    // the filtered rows: a search can hide the picked card, and a pick can be
    // scrolled out of the list box, while the print button still prints for
    // him.
    const picked = selectedCode ? roster.find((w) => w.unique_code === selectedCode) : undefined;

    const found = useMemo(() => {
        // «№ 014» is how the number is printed, so it is also how somebody may
        // type it.
        const needle = query.trim().toLowerCase().replace(/^№\s*/, '');
        const matched = needle
            ? roster.filter(
                  (w) =>
                      w.full_name.toLowerCase().includes(needle) ||
                      w.unique_code.toLowerCase().includes(needle),
              )
            : roster;
        // A copy: with no needle `matched` is the memo above, and sorting it in
        // place would reorder the list the filter reads next time.
        return [...matched].sort(compareWorkers);
    }, [roster, query]);

    return (
        <div
            role="group"
            aria-labelledby={labelId}
            aria-describedby={error ? errorId : undefined}
            className="flex w-full min-w-0 flex-col gap-2"
        >
            <span id={labelId} className="pl-2 overline">
                Працівник
            </span>

            {/* No autofocus: on a phone the keyboard would open over the list
                this field exists to narrow down. */}
            <Input
                type="search"
                inputMode="search"
                aria-label="Пошук працівника за прізвищем або табельним номером"
                placeholder="Пошук: прізвище або номер…"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => {
                    // Enter in a field inside a form submits the form, which
                    // here would print for whoever was picked before the
                    // search. It picks the only match instead, and with more
                    // than one on screen it leaves the choice to a tap.
                    if (e.key !== 'Enter') return;
                    e.preventDefault();
                    const only = found.length === 1 ? found[0] : undefined;
                    if (only) onSelect(only.unique_code);
                }}
            />

            {workers === undefined && loadError ? (
                // The server's own sentence, word for word (invariant 29), with
                // the way to ask again directly under it. `type="button"`: a
                // kit button inside the print form would otherwise submit it.
                <div className="flex flex-col items-start gap-2 px-2 py-2">
                    <p className="m-0 text-sm font-semibold text-danger">
                        Список працівників не завантажився: {loadError.message}
                    </p>
                    <Button type="button" variant="secondary" size="sm" onClick={onRetry}>
                        Спробувати ще раз
                    </Button>
                </div>
            ) : workers === undefined ? (
                <Skeleton lines={3} className="h-14 w-full" />
            ) : roster.length === 0 ? (
                <p className="m-0 px-2 py-4 text-sm text-ink-muted">
                    У списку ще нікого немає. Працівників додає бригадир або відділ кадрів.
                </p>
            ) : found.length === 0 ? (
                <p className="m-0 px-2 py-4 text-sm text-ink-muted">
                    Нікого не знайдено. Спробуйте частину прізвища або табельний номер.
                </p>
            ) : (
                // Its own scroll box: the director's roster is the whole plant,
                // and the role, the run and the preview below have to stay a
                // short scroll away on a phone. The padding keeps the focus
                // ring of the first and last row inside the clipped box.
                <ul
                    aria-labelledby={labelId}
                    className="m-0 flex max-h-[50vh] list-none flex-col gap-2 overflow-y-auto p-1"
                >
                    {found.map((w) => {
                        const isSelected = w.unique_code === selectedCode;
                        return (
                            <li key={w.id}>
                                {/* A 56px row with a 48px face: tapped with a
                                    thumb, often in a glove. No `fullSrc` on
                                    the avatar — the row is the button, and a
                                    button inside it is markup the keyboard
                                    cannot resolve. */}
                                <button
                                    type="button"
                                    aria-pressed={isSelected}
                                    onClick={() => onSelect(w.unique_code)}
                                    className={`flex min-h-14 w-full items-center gap-3 rounded-md border px-3 py-2 text-left transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ${
                                        isSelected
                                            ? 'border-accent bg-accent/10'
                                            : 'border-line hover:border-line-strong hover:bg-surface-raised'
                                    }`}
                                >
                                    <Avatar
                                        name={w.full_name}
                                        src={workerPhotoUrl(w.id, 'thumb', w.photo_version)}
                                        size="md"
                                    />
                                    <span className="min-w-0 flex-1">
                                        <span className="block truncate text-base font-semibold text-ink">
                                            {w.full_name}
                                        </span>
                                        <span className="tnum block text-sm text-ink-muted">
                                            № {w.unique_code}
                                        </span>
                                    </span>
                                </button>
                            </li>
                        );
                    })}
                </ul>
            )}

            {/* Always mounted, only the sentence inside it conditional: a live
                region inserted in the same commit as its text is routinely not
                announced, and this line exists to be heard exactly when a
                search has hidden the picked card (review of «К-N8»,
                11.09.2026). Empty, it is a flex item of no height. */}
            <p aria-live="polite" className="m-0 pl-2 text-sm text-ink">
                {picked && (
                    <>
                        Обрано: <span className="font-semibold">{picked.full_name}</span>,{' '}
                        <span className="tnum">№ {picked.unique_code}</span>
                    </>
                )}
            </p>

            {error && (
                <p id={errorId} role="alert" className="pl-2 text-xs font-semibold text-danger">
                    {error}
                </p>
            )}
        </div>
    );
}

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
    const workersQuery = useWorkersQuery(foremanCode);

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
                        <PrintTargetList
                            workers={workersQuery.data}
                            loadError={workersQuery.error ?? null}
                            onRetry={() => void workersQuery.refetch()}
                            selectedCode={targetCode}
                            onSelect={(code) => {
                                setTargetCode(code);
                                setTargetError(null);
                            }}
                            error={targetError}
                        />

                        {/* The hint is the plan's own sentence: this dropdown
                            wears the two post names, and it decides the
                            sticker, not the job. */}
                        <Select
                            label="Роль"
                            value={role}
                            onChange={(e) => setRole(e.target.value as PrintRole)}
                            options={ROLES}
                            hint="Посаду змінює бригадир або відділ кадрів."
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
