import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { CloudUpload, Download, FileSpreadsheet, Eraser } from 'lucide-react';

import { Button, Card, CardHeader, Input, Modal, useConfirm, useToast } from '@/components/ui';
import { directorApi } from '@/api/director.api';
import type { ShiftLiveStatus } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { shortenName } from '@/features/control-panel/sections/director.utils';
import { todayLocalISO } from '@/lib/date';

interface ExportPanelProps {
    liveShifts: ShiftLiveStatus[];
    /** Only a manage_system holder may run the final merge (Drive + status flip). */
    canRunFinalMerge: boolean;
}

/**
 * «Зведення та вивантаження»: on-demand day merges.
 *
 * The four download buttons change nothing on the server — the same merge the
 * evening export runs, streamed straight to the PC. The final-merge button IS
 * the evening export, hours early: closed shifts flip to exported and the
 * files go to Google Drive, so it hides behind a typed-date confirmation plus
 * an explicit dialog (owner requirement: «все по подтверждать»).
 */
export default function ExportPanel({ liveShifts, canRunFinalMerge }: ExportPanelProps) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    const [exportDate, setExportDate] = useState<string>(todayLocalISO());
    const [finalModalOpen, setFinalModalOpen] = useState(false);
    const [typedDate, setTypedDate] = useState('');
    const [resetModalOpen, setResetModalOpen] = useState(false);
    const [typedResetDate, setTypedResetDate] = useState('');

    const draftForemen = liveShifts
        .filter((s) => s.status === 'draft')
        .map((s) => shortenName(s.foreman_name));

    const downloadMutation = useMutation({
        mutationFn: ({
            kind,
            mode,
        }: {
            kind: 'attendance' | 'output';
            mode: 'final' | 'preview';
        }) =>
            kind === 'attendance'
                ? directorApi.downloadAttendanceMerge(exportDate, mode)
                : directorApi.downloadOutputMerge(exportDate, mode),
        onError: (error: Error) => toast.error(error.message || 'Помилка вивантаження', 6000),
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

    const closeFinalModal = () => {
        setFinalModalOpen(false);
        setTypedDate('');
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

    const handleFinalMerge = async () => {
        // Step 2 of 3 passed (typed date matches); step 3 is the dialog.
        closeFinalModal();
        const ok = await confirm({
            title: 'Це остаточне зведення',
            message:
                'Зміни буде позначено як вивантажені, файли підуть на Google Drive, ' +
                'вечірній автоекспорт цю дату пропустить. Продовжити?',
            confirmLabel: 'Виконати зведення',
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
                <div className="max-w-[220px]">
                    <Input
                        label="Дата зведення"
                        type="date"
                        value={exportDate}
                        onChange={(e) => setExportDate(e.target.value)}
                    />
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <Button
                        variant="outline"
                        disabled={isBusy}
                        onClick={() =>
                            downloadMutation.mutate({ kind: 'attendance', mode: 'final' })
                        }
                    >
                        <Download size={16} aria-hidden="true" />
                        Звести Явку (Excel)
                    </Button>
                    <Button
                        variant="outline"
                        disabled={isBusy}
                        onClick={() => downloadMutation.mutate({ kind: 'output', mode: 'final' })}
                    >
                        <Download size={16} aria-hidden="true" />
                        Звести Виробіток (Excel)
                    </Button>
                    <Button
                        variant="ghost"
                        disabled={isBusy}
                        onClick={() =>
                            downloadMutation.mutate({ kind: 'attendance', mode: 'preview' })
                        }
                    >
                        <Download size={16} aria-hidden="true" />
                        Проміжна Явка (з чернетками)
                    </Button>
                    <Button
                        variant="ghost"
                        disabled={isBusy}
                        onClick={() =>
                            downloadMutation.mutate({ kind: 'output', mode: 'preview' })
                        }
                    >
                        <Download size={16} aria-hidden="true" />
                        Проміжний Виробіток (з чернетками)
                    </Button>
                </div>

                {canRunFinalMerge && (
                    <div className="border-t border-line pt-4">
                        <Button
                            variant="danger"
                            onClick={() => setFinalModalOpen(true)}
                            isLoading={finalMergeMutation.isPending}
                        >
                            <CloudUpload size={16} aria-hidden="true" />
                            Фінальне зведення дня (Google Drive)
                        </Button>
                        <p className="mt-2 text-xs text-ink-muted">
                            Закриті зміни буде позначено як вивантажені; вечірній автоекспорт о
                            17:40 цю дату пропустить.
                        </p>
                    </div>
                )}

                {canRunFinalMerge && (
                    <div className="border-t border-line pt-4">
                        <Button
                            variant="danger"
                            onClick={() => setResetModalOpen(true)}
                            isLoading={dayResetMutation.isPending}
                        >
                            <Eraser size={16} aria-hidden="true" />
                            Скинути явку всім за день
                        </Button>
                        <p className="mt-2 text-xs text-ink-muted">
                            Усі відмітки за обрану дату буде видалено; кожного працівника доведеться
                            відмітити заново вручну.
                        </p>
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
