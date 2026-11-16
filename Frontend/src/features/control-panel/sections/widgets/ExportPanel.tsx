import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
    ChevronDown,
    ChevronUp,
    CloudUpload,
    Download,
    FileSpreadsheet,
    Eraser,
    LockOpen,
} from 'lucide-react';

import {
    Button,
    Card,
    CardHeader,
    Input,
    Modal,
    Switch,
    useConfirm,
    useToast,
} from '@/components/ui';
import { directorApi } from '@/api/director.api';
import type { DayExportState, ShiftLiveStatus } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import DriveUploadSchedule from '@/features/control-panel/sections/widgets/DriveUploadSchedule';
import { shortenName } from '@/features/control-panel/sections/director.utils';
import { todayLocalISO } from '@/lib/date';
import {
    EMPLOYMENT_FILTER_HINT,
    EMPLOYMENT_FILTER_LABELS,
    EMPLOYMENT_FILTERS,
    periodButtonLabel,
    type EmploymentFilter,
} from '@/lib/employment';

interface ExportPanelProps {
    liveShifts: ShiftLiveStatus[];
    /** Only a manage_system holder may run the final merge (Drive + status flip). */
    canRunFinalMerge: boolean;
    /**
     * export_salary («Ж-9») — the «Оформлення» toggles. «Оформлення» is
     * office information behind that right everywhere; a foreman keeps the
     * plain «Явка». Optional so an older caller draws no toggles.
     */
    canExportSalary?: boolean;
}

type ExportKind = 'attendance' | 'output';

const EXPORT_KINDS: readonly { id: ExportKind; label: string }[] = [
    { id: 'attendance', label: 'Явка' },
    { id: 'output', label: 'Виробіток' },
];

/**
 * «Ж-9»: the four «Оформлення» toggles, the kind switch's own look. Several
 * may be on at once, so each is an `aria-pressed` button; none on is the plain
 * file by the plain route.
 */
function EmploymentToggles({
    label,
    chosen,
    onChange,
}: {
    /** Two groups on one panel, so each says which row it cuts. */
    label: string;
    chosen: readonly EmploymentFilter[];
    onChange: (next: EmploymentFilter[]) => void;
}) {
    return (
        <div
            role="group"
            aria-label={label}
            className="flex shrink-0 flex-wrap gap-1 rounded-md border border-line bg-surface p-1"
        >
            {EMPLOYMENT_FILTERS.map((option) => {
                const on = chosen.includes(option);
                return (
                    <button
                        key={option}
                        type="button"
                        aria-pressed={on}
                        onClick={() =>
                            onChange(
                                on ? chosen.filter((kind) => kind !== option) : [...chosen, option],
                            )
                        }
                        className={`min-h-11 rounded-sm px-3 text-sm font-semibold whitespace-nowrap transition-colors duration-100 ${
                            on
                                ? 'bg-surface-raised text-ink shadow-1'
                                : 'text-ink-muted hover:text-ink'
                        }`}
                    >
                        {EMPLOYMENT_FILTER_LABELS[option]}
                    </button>
                );
            })}
        </div>
    );
}

/** «25.09 о 17:22» from the Kyiv ISO stamp the server ships. */
function mergeStamp(iso: string | null): string | null {
    if (!iso || iso.length < 16) return null;
    return `${iso.slice(8, 10)}.${iso.slice(5, 7)} о ${iso.slice(11, 16)}`;
}

/**
 * The fold's state line («Р-23»): whether this date has been merged, when, by
 * whom and which correction it is — read without opening anything. The list
 * arrives newest revision first.
 */
function mergeStateLine(state: DayExportState | undefined): string | null {
    if (!state) return null;
    const last = state.exports[0];
    if (!last) return 'Не зведено';
    const stamp = mergeStamp(last.created_at);
    const parts = [stamp ? `Зведено ${stamp}` : 'Зведено'];
    parts.push(last.triggered_by_name ? shortenName(last.triggered_by_name) : 'автоматично');
    if (last.revision > 1) parts.push(`корекція №${String(last.revision)}`);
    return parts.join(', ');
}

/**
 * «Зведення та вивантаження»: on-demand day merges.
 *
 * The download changes nothing on the server — the same merge the evening
 * export runs, streamed straight to the PC. The final-merge button IS the
 * evening export, hours early: closed shifts flip to exported and the files go
 * to Google Drive, so it hides behind a typed-date confirmation plus an
 * explicit dialog (owner requirement: «все по подтверждать»).
 *
 * The download used to be four buttons in a grid, one per combination of two
 * decisions — «Звести Явку» and «Звести Виробіток» beside their two
 * «з чернетками» twins — which is one question asked twice, and under them
 * three bordered blocks of day-closing machinery a director opens once a day.
 * The owner, 21.08.2026: «сделай его компактным». So: one line for the
 * download, and everything irreversible behind a header you have to open.
 *
 * The kind switch is not the Tabs primitive: a tab advertises `aria-controls`
 * at a panel, and there is no panel here — the choice feeds the one button
 * beside it. Two buttons carrying `aria-pressed` say exactly that instead.
 */
export default function ExportPanel({
    liveShifts,
    canRunFinalMerge,
    canExportSalary = false,
}: ExportPanelProps) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    const [exportDate, setExportDate] = useState<string>(todayLocalISO());
    const [kind, setKind] = useState<ExportKind>('attendance');
    const [withDrafts, setWithDrafts] = useState(false);
    const [closingOpen, setClosingOpen] = useState(false);
    const [finalModalOpen, setFinalModalOpen] = useState(false);
    const [typedDate, setTypedDate] = useState('');
    const [resetModalOpen, setResetModalOpen] = useState(false);
    const [typedResetDate, setTypedResetDate] = useState('');
    const [unlockModalOpen, setUnlockModalOpen] = useState(false);
    const [typedUnlockDate, setTypedUnlockDate] = useState('');
    const [unlockReason, setUnlockReason] = useState('');
    // «Ж-6»: the same merge over a period. Opens on «this month so far», the
    // span the office used to glue together by hand.
    const [bookStart, setBookStart] = useState<string>(`${todayLocalISO().slice(0, 8)}01`);
    const [bookEnd, setBookEnd] = useState<string>(todayLocalISO());
    const [bookError, setBookError] = useState<string | null>(null);
    // «Ж-9»: the ticked «Оформлення» lists, one set per row.
    const [dayKinds, setDayKinds] = useState<EmploymentFilter[]>([]);
    const [bookKinds, setBookKinds] = useState<EmploymentFilter[]>([]);
    const byDayKind = canExportSalary && kind === 'attendance' && dayKinds.length > 0;
    const byBookKind = canExportSalary && bookKinds.length > 0;

    const draftForemen = liveShifts
        .filter((s) => s.status === 'draft')
        .map((s) => shortenName(s.foreman_name));

    // What this date has already sent to Drive. Before this the answer lived
    // only in a Telegram message, so «чи вивантажено вже цей день» could not be
    // answered from the panel at all.
    const { data: exportState } = useQuery({
        queryKey: directorKeys.dayExports(exportDate),
        queryFn: () => directorApi.getDayExportState(exportDate),
        enabled: canRunFinalMerge,
    });

    // Unlocked for a correction and not re-uploaded yet. Nothing will happen
    // on its own from here: the hourly catch-up skips a reopened date.
    const awaitingCorrection = exportState?.is_reopened ?? false;
    const nextRevision = exportState?.next_revision ?? 1;
    const isCorrection = nextRevision > 1;
    const stateLine = mergeStateLine(exportState);

    const downloadMutation = useMutation({
        mutationFn: ({ kind: which, mode }: { kind: ExportKind; mode: 'final' | 'preview' }) =>
            which === 'output'
                ? directorApi.downloadOutputMerge(exportDate, mode)
                : byDayKind
                  ? directorApi.downloadAttendanceByEmployment(exportDate, mode, dayKinds)
                  : directorApi.downloadAttendanceMerge(exportDate, mode),
        onError: (error: Error) => toast.error(error.message || 'Помилка вивантаження', 6000),
    });

    // A read: nothing to undo. A refusal — past 92 days, or a period with no
    // handed-in statement — is said under the button, in the server's words.
    const dayBookMutation = useMutation({
        mutationFn: () =>
            byBookKind
                ? directorApi.downloadDayBookByEmployment(bookStart, bookEnd, bookKinds)
                : directorApi.downloadDayBook(bookStart, bookEnd),
        onMutate: () => setBookError(null),
        onError: (error: Error) =>
            setBookError(error.message || 'Не вдалося вивантажити явку і виробіток.'),
    });

    const finalMergeMutation = useMutation({
        mutationFn: () => directorApi.runDailyExport(exportDate),
        onSuccess: (res) => {
            toast.success(res.message || 'Фінальне зведення виконано');
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
        },
        onError: (error: Error) =>
            toast.error(error.message || 'Не вдалося виконати фінальне зведення', 8000),
    });

    const dayResetMutation = useMutation({
        mutationFn: () => directorApi.resetDayAttendance(exportDate),
        onSuccess: (res) => {
            toast.success(res.message || 'Явку скинуто всім за день');
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
        },
        onError: (error: Error) => toast.error(error.message || 'Не вдалося скинути явку', 8000),
    });

    const unlockMutation = useMutation({
        // The reason travels as a mutation variable, not through the closure:
        // the modal closes before the confirmation dialog opens, and closing it
        // clears the field — so by the time this ran, the closure had an empty
        // string and the server answered 422.
        mutationFn: (reason: string) => directorApi.reopenExportedDay(exportDate, reason),
        onSuccess: (res) => {
            toast.success(res.message || 'Табель розблоковано');
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
        },
        onError: (error: Error) =>
            toast.error(error.message || 'Не вдалося розблокувати табель', 8000),
    });

    const closeFinalModal = () => {
        setFinalModalOpen(false);
        setTypedDate('');
    };

    const closeUnlockModal = () => {
        setUnlockModalOpen(false);
        setTypedUnlockDate('');
        setUnlockReason('');
    };

    const closeResetModal = () => {
        setResetModalOpen(false);
        setTypedResetDate('');
    };

    const handleDayReset = async () => {
        // The same three-step guard as the final merge: button → typed date →
        // dialog. Erasing a whole day's timesheet deserves nothing less.
        closeResetModal();
        const ok = await confirm({
            title: 'Скинути явку всім за день?',
            message:
                'Усі відмітки всіх бригадирів за цю дату буде видалено. ' +
                'Кожен працівник стане невідміченим, доки бригадир не відмітить його заново. ' +
                'Авто-явка не повернеться сама.',
            confirmLabel: 'Скинути явку',
            danger: true,
        });
        if (!ok) return;
        dayResetMutation.mutate();
    };

    const handleUnlock = async () => {
        // The same three-step guard as the final merge, plus a written reason:
        // this reopens a day the plant has already been paid from.
        const reason = unlockReason.trim();
        closeUnlockModal();
        const ok = await confirm({
            title: 'Розблокувати вивантажений табель?',
            message:
                'Зміни за цю дату повернуться у стан «здано», і табель знову можна буде правити. ' +
                'Файл на Google Drive залишиться на місці — після виправлень треба сформувати ' +
                'корекцію, і тоді старий файл буде позначено застарілим.',
            confirmLabel: 'Розблокувати',
            danger: true,
        });
        if (!ok) return;
        unlockMutation.mutate(reason);
    };

    const handleFinalMerge = async () => {
        // Step 2 of 3 passed (typed date matches); step 3 is the dialog.
        closeFinalModal();
        const ok = await confirm({
            title: isCorrection
                ? `Сформувати корекцію №${String(nextRevision)}?`
                : 'Це остаточне зведення',
            message: isCorrection
                ? 'На Google Drive з’явиться НОВИЙ файл із номером корекції, а попередній ' +
                  'буде перейменовано на «(застаріло)». Паперову копію буде надруковано. Продовжити?'
                : 'Зміни буде позначено як вивантажені, файли підуть на Google Drive, ' +
                  'вечірній автоекспорт цю дату пропустить. Продовжити?',
            confirmLabel: isCorrection ? 'Сформувати корекцію' : 'Виконати зведення',
            danger: true,
        });
        if (!ok) return;
        finalMergeMutation.mutate();
    };

    const isBusy = downloadMutation.isPending;

    return (
        <Card padding="lg">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <FileSpreadsheet size={16} aria-hidden="true" />
                        Зведення та вивантаження
                    </span>
                }
                subtitle="Миттєве злиття звітів дня — файл одразу на комп'ютер, без Google Drive."
            />

            <div className="flex flex-col gap-5">
                <div className="flex flex-wrap items-end gap-3">
                    <div className="w-full max-w-[170px]">
                        <Input
                            label="Дата"
                            type="date"
                            value={exportDate}
                            onChange={(e) => setExportDate(e.target.value)}
                        />
                    </div>

                    <div
                        role="group"
                        aria-label="Що звести"
                        className="flex shrink-0 gap-1 rounded-md border border-line bg-surface p-1"
                    >
                        {EXPORT_KINDS.map((option) => (
                            <button
                                key={option.id}
                                type="button"
                                aria-pressed={kind === option.id}
                                onClick={() => setKind(option.id)}
                                className={`min-h-11 rounded-sm px-4 text-sm font-semibold whitespace-nowrap transition-colors duration-100 ${
                                    kind === option.id
                                        ? 'bg-surface-raised text-ink shadow-1'
                                        : 'text-ink-muted hover:text-ink'
                                }`}
                            >
                                {option.label}
                            </button>
                        ))}
                    </div>

                    {canExportSalary && kind === 'attendance' && (
                        <EmploymentToggles
                            label="Оформлення за день"
                            chosen={dayKinds}
                            onChange={setDayKinds}
                        />
                    )}

                    <Switch
                        checked={withDrafts}
                        onChange={setWithDrafts}
                        label="З чернетками"
                        className="min-h-11 shrink-0"
                    />

                    <Button
                        disabled={isBusy}
                        isLoading={isBusy}
                        onClick={() =>
                            downloadMutation.mutate({
                                kind,
                                mode: withDrafts ? 'preview' : 'final',
                            })
                        }
                    >
                        <Download size={16} aria-hidden="true" />
                        Завантажити
                    </Button>
                </div>

                <p className="text-xs text-ink-muted">
                    {withDrafts
                        ? 'Проміжний файл: у нього потраплять і незакриті зміни бригадирів.'
                        : 'У зведення потраплять лише здані зміни — незакриті ні.'}
                </p>
                {byDayKind && (
                    <p className="-mt-3 text-xs text-ink-muted">{EMPLOYMENT_FILTER_HINT}</p>
                )}

                <div className="flex flex-col gap-2 border-t border-line pt-4">
                    <div className="flex flex-wrap items-end gap-3">
                        <div className="w-full max-w-[170px]">
                            <Input
                                label="Від"
                                type="date"
                                value={bookStart}
                                onChange={(e) => setBookStart(e.target.value)}
                            />
                        </div>
                        <div className="w-full max-w-[170px]">
                            <Input
                                label="До"
                                type="date"
                                value={bookEnd}
                                onChange={(e) => setBookEnd(e.target.value)}
                            />
                        </div>
                        {canExportSalary && (
                            <EmploymentToggles
                                label="Оформлення за період"
                                chosen={bookKinds}
                                onChange={setBookKinds}
                            />
                        )}
                        <Button
                            variant="secondary"
                            disabled={dayBookMutation.isPending || !bookStart || !bookEnd}
                            isLoading={dayBookMutation.isPending}
                            onClick={() => dayBookMutation.mutate()}
                        >
                            <Download size={16} aria-hidden="true" />
                            {periodButtonLabel(byBookKind ? bookKinds : [])}
                        </Button>
                    </div>
                    <p className="text-xs text-ink-muted">
                        {byBookKind
                            ? 'До 92 днів, лише здані зміни: один аркуш «Явка», кожен день — під своєю датою.'
                            : 'До 92 днів, лише здані зміни: два аркуші, кожен день — під своєю датою.'}
                    </p>
                    {byBookKind && (
                        <p className="text-xs text-ink-muted">{EMPLOYMENT_FILTER_HINT}</p>
                    )}
                    {bookError && (
                        <p role="alert" className="text-sm font-semibold text-danger">
                            {bookError}
                        </p>
                    )}
                </div>

                {/* A status, not an action, so it stays outside the fold: a day
                    reopened for a correction moves on its own for nobody, and
                    the hourly catch-up skips the date until somebody merges. */}
                {canRunFinalMerge && awaitingCorrection && (
                    <div className="rounded-lg border border-warning/40 bg-warning/10 px-4 py-3">
                        <p className="text-sm font-semibold text-warning">
                            Табель розблоковано для виправлення.
                        </p>
                        <p className="mt-1 text-xs text-ink-muted">
                            {exportState && exportState.closed_shifts > 0
                                ? 'Автоекспорт цю дату більше не чіпає. Після правок сформуйте ' +
                                  `корекцію №${String(nextRevision)} — на Google Drive ляже новий ` +
                                  'файл, а попередній буде позначено застарілим.'
                                : 'Автоекспорт цю дату більше не чіпає. Зведення стане можливим, ' +
                                  'коли бригадир здасть зміну заново.'}
                        </p>
                    </div>
                )}

                {canRunFinalMerge && (
                    <div className="border-t border-line pt-4">
                        <button
                            type="button"
                            onClick={() => setClosingOpen((prev) => !prev)}
                            aria-expanded={closingOpen}
                            className="flex w-full cursor-pointer items-center justify-between gap-3 rounded-md text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                        >
                            <span className="flex min-w-0 items-center gap-2">
                                <CloudUpload
                                    size={18}
                                    aria-hidden="true"
                                    className="shrink-0 text-ink-muted"
                                />
                                <span className="flex min-w-0 flex-col">
                                    <span className="truncate text-base font-semibold tracking-tight text-ink">
                                        Закриття дня
                                    </span>
                                    {stateLine && (
                                        <span className="truncate text-xs text-ink-muted">
                                            {stateLine}
                                        </span>
                                    )}
                                </span>
                            </span>
                            {closingOpen ? (
                                <ChevronUp
                                    size={18}
                                    aria-hidden="true"
                                    className="shrink-0 text-ink-muted"
                                />
                            ) : (
                                <ChevronDown
                                    size={18}
                                    aria-hidden="true"
                                    className="shrink-0 text-ink-muted"
                                />
                            )}
                        </button>

                        {closingOpen && (
                            <div className="mt-4 flex flex-col gap-5">
                                {exportState && exportState.exports.length > 0 && (
                                    <div>
                                        <p className="text-xs font-semibold text-ink-muted mb-2">
                                            Вивантажено на Google Drive
                                        </p>
                                        <ul className="flex flex-col gap-1.5">
                                            {exportState.exports.map((item) => (
                                                <li
                                                    key={item.revision}
                                                    className="flex flex-wrap items-baseline gap-x-2 text-sm"
                                                >
                                                    <span className="font-semibold text-ink">
                                                        {item.revision === 1
                                                            ? 'Основний звіт'
                                                            : `Корекція №${String(item.revision)}`}
                                                    </span>
                                                    {item.drive_link ? (
                                                        <a
                                                            href={item.drive_link}
                                                            target="_blank"
                                                            rel="noreferrer"
                                                            className="text-accent-text underline"
                                                        >
                                                            {item.file_name ?? 'Файл'}
                                                        </a>
                                                    ) : (
                                                        <span className="text-ink-subtle">
                                                            {item.file_name ??
                                                                'Посилання не збережено'}
                                                        </span>
                                                    )}
                                                    {item.worklog_link && (
                                                        <a
                                                            href={item.worklog_link}
                                                            target="_blank"
                                                            rel="noreferrer"
                                                            className="text-accent-text underline"
                                                        >
                                                            Виробіток
                                                        </a>
                                                    )}
                                                    {item.created_at && (
                                                        <span className="text-xs text-ink-subtle">
                                                            {item.created_at
                                                                .slice(0, 16)
                                                                .replace('T', ' ')}
                                                        </span>
                                                    )}
                                                    <span className="text-xs text-ink-muted">
                                                        {item.triggered_by_name ?? 'автоматично'}
                                                    </span>
                                                </li>
                                            ))}
                                        </ul>
                                    </div>
                                )}

                                <DriveUploadSchedule />

                                <div>
                                    <Button
                                        variant="danger"
                                        onClick={() => setFinalModalOpen(true)}
                                        isLoading={finalMergeMutation.isPending}
                                    >
                                        <CloudUpload size={16} aria-hidden="true" />
                                        {isCorrection
                                            ? `Сформувати корекцію №${String(nextRevision)} (Google Drive)`
                                            : 'Фінальне зведення дня (Google Drive)'}
                                    </Button>
                                    <p className="mt-2 text-xs text-ink-muted">
                                        {isCorrection
                                            ? 'Новий файл поряд зі старим: попередній буде перейменовано на ' +
                                              '«(застаріло)».'
                                            : 'Закриті зміни буде позначено як вивантажені; вечірній автоекспорт о 17:40 цю дату пропустить.'}
                                    </p>
                                </div>

                                {exportState?.is_exported && (
                                    <div>
                                        <Button
                                            variant="outline"
                                            onClick={() => setUnlockModalOpen(true)}
                                            isLoading={unlockMutation.isPending}
                                        >
                                            <LockOpen size={16} aria-hidden="true" />
                                            Розблокувати табель для виправлення
                                        </Button>
                                        <p className="mt-2 text-xs text-ink-muted">
                                            Табель за цю дату вивантажено, і правки заблоковано.
                                            Розблокування повертає зміни у стан «здано» — файл на
                                            Диску залишається до корекції.
                                        </p>
                                    </div>
                                )}

                                <div>
                                    <Button
                                        variant="danger"
                                        onClick={() => setResetModalOpen(true)}
                                        isLoading={dayResetMutation.isPending}
                                    >
                                        <Eraser size={16} aria-hidden="true" />
                                        Скинути явку всім за день
                                    </Button>
                                    <p className="mt-2 text-xs text-ink-muted">
                                        Усі відмітки за обрану дату буде видалено; кожного
                                        працівника доведеться відмітити заново вручну.
                                    </p>
                                </div>
                            </div>
                        )}
                    </div>
                )}
            </div>

            <Modal
                isOpen={finalModalOpen}
                onClose={closeFinalModal}
                title="Фінальне зведення дня"
                description="Це незворотна операція: після неї зміни за день вважаються вивантаженими."
                footer={
                    <>
                        <Button variant="ghost" onClick={closeFinalModal}>
                            Скасувати
                        </Button>
                        <Button
                            variant="danger"
                            disabled={typedDate.trim() !== exportDate}
                            onClick={() => void handleFinalMerge()}
                        >
                            Продовжити
                        </Button>
                    </>
                }
            >
                <div className="flex flex-col gap-4">
                    {draftForemen.length > 0 ? (
                        <p className="text-sm text-warning">
                            Ще в процесі (звіти НЕ потраплять у зведення):{' '}
                            <span className="font-semibold">{draftForemen.join(', ')}</span>
                        </p>
                    ) : (
                        <p className="text-sm text-ink-muted">
                            Всі бригадири здали звіти — чернеток немає.
                        </p>
                    )}
                    <Input
                        label={`Щоб підтвердити, введіть дату зведення (${exportDate})`}
                        placeholder={exportDate}
                        value={typedDate}
                        onChange={(e) => setTypedDate(e.target.value)}
                    />
                </div>
            </Modal>

            <Modal
                isOpen={unlockModalOpen}
                onClose={closeUnlockModal}
                title="Розблокувати вивантажений табель"
                description="Причину буде записано в журнал дій і надіслано керівництву."
                footer={
                    <>
                        <Button variant="ghost" onClick={closeUnlockModal}>
                            Скасувати
                        </Button>
                        <Button
                            variant="danger"
                            disabled={
                                typedUnlockDate.trim() !== exportDate ||
                                unlockReason.trim().length < 3
                            }
                            onClick={() => void handleUnlock()}
                        >
                            Продовжити
                        </Button>
                    </>
                }
            >
                <div className="flex flex-col gap-4">
                    {/* «Р-23» (b): what happens after the press, said where it is
                        pressed — the unlock alone changes no figure. */}
                    <p className="text-sm text-ink-muted">
                        Після розблокування бригадир може повернути свою зміну в чернетку й здати
                        заново, або ви перепишете явку з картки людини. Потім сформуйте корекцію №
                        {nextRevision} — інакше автоекспорт цю дату більше не чіпає.
                    </p>
                    <Input
                        label="Причина розблокування"
                        placeholder="Наприклад: помилка в годинах у двох працівників"
                        maxLength={300}
                        value={unlockReason}
                        onChange={(e) => setUnlockReason(e.target.value)}
                    />
                    <Input
                        label={`Щоб підтвердити, введіть дату (${exportDate})`}
                        placeholder={exportDate}
                        value={typedUnlockDate}
                        onChange={(e) => setTypedUnlockDate(e.target.value)}
                    />
                </div>
            </Modal>

            <Modal
                isOpen={resetModalOpen}
                onClose={closeResetModal}
                title="Скинути явку всім за день"
                description="Усі відмітки всіх бригадирів за обрану дату буде видалено."
                footer={
                    <>
                        <Button variant="ghost" onClick={closeResetModal}>
                            Скасувати
                        </Button>
                        <Button
                            variant="danger"
                            disabled={typedResetDate.trim() !== exportDate}
                            onClick={() => void handleDayReset()}
                        >
                            Продовжити
                        </Button>
                    </>
                }
            >
                <Input
                    label={`Щоб підтвердити, введіть дату (${exportDate})`}
                    placeholder={exportDate}
                    value={typedResetDate}
                    onChange={(e) => setTypedResetDate(e.target.value)}
                />
            </Modal>
        </Card>
    );
}
