import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ListChecks, Trash2 } from 'lucide-react';

import {
    Badge,
    Button,
    Card,
    CardHeader,
    EmptyState,
    Input,
    useConfirm,
    useToast,
} from '@/components/ui';
import { directorApi } from '@/api/director.api';
import { directorKeys, foremanKeys } from '@/api/queryKeys';

interface DefectReasonsPanelProps {
    /** manage_system: the same permission the two write routes require. */
    canManage: boolean;
}

/**
 * The scrap-reason dictionary, built exactly like the post dictionary (D-5).
 *
 * The reasons are data, not code: the plant names its own defects, and adding
 * «Окислені контакти» must not be a deploy. Retiring one takes it out of the
 * foreman's dropdown and leaves it in every record that already carries it —
 * history is not rewritten by a decision made today.
 */
export default function DefectReasonsPanel({ canManage }: DefectReasonsPanelProps) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    const [newName, setNewName] = useState('');

    const { data: reasons = [], isLoading } = useQuery({
        queryKey: directorKeys.defectReasons(),
        // Retired ones included: this is the screen where they are brought back.
        queryFn: () => directorApi.getDefectReasons(true),
    });

    // The tablet caches its own copy for an hour, so a reason added here would
    // otherwise reach the foremen at some unpredictable moment later.
    const refresh = () => {
        void queryClient.invalidateQueries({ queryKey: directorKeys.defectReasons() });
        void queryClient.invalidateQueries({ queryKey: foremanKeys.defectOptions() });
    };

    const createMut = useMutation({
        mutationFn: (name: string) => directorApi.createDefectReason(name),
        onSuccess: () => {
            toast.success(`Причину «${newName.trim()}» додано`);
            setNewName('');
            refresh();
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const retireMut = useMutation({
        mutationFn: ({ id, isRetired }: { id: number; isRetired: boolean }) =>
            directorApi.setDefectReasonRetired(id, isRetired),
        onSuccess: (_res, { isRetired }) => {
            toast.success(isRetired ? 'Причину виведено з ужитку' : 'Причину повернуто в ужиток');
            refresh();
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const deleteMut = useMutation({
        mutationFn: (id: number) => directorApi.deleteDefectReason(id),
        onSuccess: (res) => {
            toast.success(`Причину «${res.data.code}» видалено зі списку`);
            refresh();
        },
        onError: (err: Error) => toast.error(err.message || 'Не вдалося видалити', 6000),
    });

    /**
     * «Вивести» is for a fault the plant stopped seeing; this is for the entry
     * that should never have been typed. The label is retyped because the
     * button next to it does something that looks nearly identical and is
     * entirely undoable.
     */
    const remove = async (id: number, code: string) => {
        const ok = await confirm({
            title: `Видалити причину «${code}»?`,
            message:
                `Зникне зі списку назавжди — бригадир більше її не побачить. ` +
                `Видалити можна лише причину, якої не названо в жодному записі браку; ` +
                `якщо такі записи є, сервер відмовить. ` +
                `Якщо причина просто застаріла — оберіть «Вивести»: її можна повернути.`,
            requireText: code,
            confirmLabel: 'Видалити назавжди',
            danger: true,
        });
        if (ok) deleteMut.mutate(id);
    };

    const submit = (e: React.SyntheticEvent) => {
        e.preventDefault();
        const name = newName.trim();
        if (name.length < 2) {
            toast.error('Вкажіть назву причини');
            return;
        }
        createMut.mutate(name);
    };

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <ListChecks size={16} aria-hidden="true" />
                        Довідник причин браку
                    </span>
                }
                subtitle="Цей список бачить бригадир, коли фіксує брак. Виведена причина зникає з вибору, але лишається в усіх записах, де її вже вказали."
            />

            {canManage && (
                <form onSubmit={submit} className="mb-5 flex flex-col gap-3 sm:flex-row">
                    <div className="min-w-0 flex-1">
                        <Input
                            aria-label="Назва нової причини браку"
                            placeholder="Нова причина, напр. «Окислені контакти»"
                            value={newName}
                            maxLength={64}
                            onChange={(e) => setNewName(e.target.value)}
                        />
                    </div>
                    <Button type="submit" className="shrink-0" isLoading={createMut.isPending}>
                        Додати
                    </Button>
                </form>
            )}

            {isLoading ? (
                <div className="py-4 text-center text-sm font-semibold text-ink-subtle">
                    Завантаження…
                </div>
            ) : reasons.length === 0 ? (
                <EmptyState
                    title="Причин ще немає"
                    description="Бригадир зможе вказати лише кількість браку, поки список порожній."
                />
            ) : (
                <div className="flex max-h-[40vh] flex-col gap-2 overflow-y-auto">
                    {reasons.map((reason) => (
                        <div
                            key={reason.id}
                            className="flex items-center justify-between gap-3 rounded-md border border-line bg-canvas px-3 py-2.5"
                        >
                            <span
                                className={`min-w-0 truncate font-semibold ${
                                    reason.is_retired ? 'text-ink-subtle line-through' : 'text-ink'
                                }`}
                            >
                                {reason.code}
                            </span>
                            <div className="flex shrink-0 items-center gap-3">
                                <Badge tone={reason.is_retired ? 'warning' : 'success'} size="sm">
                                    {reason.is_retired ? 'Виведена' : 'В ужитку'}
                                </Badge>
                                {canManage && (
                                    <>
                                        <Button
                                            type="button"
                                            variant={reason.is_retired ? 'secondary' : 'outline'}
                                            size="sm"
                                            className="whitespace-nowrap"
                                            disabled={retireMut.isPending}
                                            onClick={() =>
                                                retireMut.mutate({
                                                    id: reason.id,
                                                    isRetired: !reason.is_retired,
                                                })
                                            }
                                        >
                                            {reason.is_retired ? 'Повернути' : 'Вивести'}
                                        </Button>
                                        <Button
                                            type="button"
                                            variant="danger"
                                            size="icon"
                                            aria-label={`Видалити причину «${reason.code}»`}
                                            isLoading={
                                                deleteMut.isPending &&
                                                deleteMut.variables === reason.id
                                            }
                                            onClick={() => void remove(reason.id, reason.code)}
                                        >
                                            <Trash2 size={16} aria-hidden="true" />
                                        </Button>
                                    </>
                                )}
                            </div>
                        </div>
                    ))}
                </div>
            )}
        </Card>
    );
}
