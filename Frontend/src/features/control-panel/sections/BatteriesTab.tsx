import { useState } from 'react';
import { BatteryCharging, Plus, Save } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { directorApi, type BatteryConfig, type BatteryConfigPayload } from '@/api/director.api';
import {
    Badge,
    Button,
    Card,
    EmptyState,
    Input,
    Modal,
    Skeleton,
    Switch,
    useToast,
} from '@/components/ui';
import { directorKeys, foremanKeys } from '@/api/queryKeys';

/** A blank battery, pre-filled with the prefix every model here starts with. */
const emptyDraft = (): BatteryConfigPayload & { id: number | null } => ({
    id: null,
    name: 'PRO-',
    norm: 1,
    weight: '',
    is_active: true,
});

export default function BatteriesTab() {
    const toast = useToast();
    const queryClient = useQueryClient();

    const [modalOpen, setModalOpen] = useState(false);
    const [editData, setEditData] = useState(emptyDraft());

    const { data: batteries = [], isLoading } = useQuery({
        queryKey: directorKeys.batteries(),
        queryFn: () => directorApi.getBatteries(),
    });

    const saveMutation = useMutation({
        mutationFn: () => {
            const payload: BatteryConfigPayload = {
                name: editData.name,
                norm: editData.norm,
                weight: editData.weight || null,
                is_active: editData.is_active,
            };
            return editData.id
                ? directorApi.updateBattery(editData.id, payload)
                : directorApi.createBattery(payload);
        },
        onSuccess: () => {
            setModalOpen(false);
            void queryClient.invalidateQueries({ queryKey: directorKeys.batteries() });
            // Foremen pick from this list, so their cached copy is stale now too.
            void queryClient.invalidateQueries({ queryKey: foremanKeys.activeBatteries() });
        },
        // The old handler awaited the response and ignored it entirely: a
        // duplicate name closed the modal and looked like a success.
        onError: (error: Error) =>
            toast.error(error.message || 'Не вдалося зберегти батарею', 6000),
    });

    const openEdit = (battery: BatteryConfig) => {
        setEditData({ ...battery, weight: battery.weight ?? '' });
        setModalOpen(true);
    };

    return (
        <div className="animate-fade-in">
            <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
                <h2 className="m-0 flex items-center gap-2 text-xl font-semibold tracking-tight text-accent-text">
                    База батарей
                    <span className="rounded-full bg-surface-raised px-2 py-0.5 text-sm font-semibold text-ink-muted">
                        {batteries.length}
                    </span>
                </h2>
                <Button
                    variant="success"
                    size="sm"
                    onClick={() => {
                        setEditData(emptyDraft());
                        setModalOpen(true);
                    }}
                >
                    <Plus size={16} aria-hidden="true" />
                    Нова батарея
                </Button>
            </div>

            {/* On a fresh install this screen was a heading and nothing else —
                no spinner while the list loaded, no word about what to do once
                it came back empty. */}
            {isLoading && <Skeleton lines={3} className="h-[110px]" />}

            {!isLoading && batteries.length === 0 && (
                <EmptyState
                    icon={<BatteryCharging size={20} aria-hidden="true" />}
                    title="Батарей ще немає"
                    description="Додайте першу модель — бригадири обиратимуть її у виробітку."
                />
            )}

            {/* No scrollbar-hide here. The class removes the scrollbar
                outright, so a list capped at 65vh looked like the whole
                list — «простір виділяється, а карток не видно» (owner
                report, 19.08.2026). The count above says how many there
                are; the scrollbar says there are more below. */}
            <div className="-m-2 grid max-h-[65vh] grid-cols-1 gap-3 overflow-y-auto p-2 md:gap-4 md:[grid-template-columns:repeat(auto-fill,minmax(220px,1fr))]">
                {batteries.map((b) => (
                    // A real <button>, not a <div onClick>: the card opens the
                    // editor, so it has to be reachable with Tab and activated
                    // with Enter -- previously that was possible with a mouse only.
                    <button
                        key={b.id}
                        type="button"
                        onClick={() => openEdit(b)}
                        className={`min-w-0 cursor-pointer rounded-lg text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ${b.is_active ? 'opacity-100' : 'opacity-50'}`}
                    >
                        <Card
                            interactive
                            surface="raised"
                            padding="sm"
                            className="flex h-full min-h-[110px] min-w-0 flex-col overflow-hidden"
                        >
                            <span className="w-full truncate text-base font-semibold leading-tight text-ink">
                                {b.name}
                            </span>
                            <span className="mt-auto flex w-full min-w-0 flex-col items-start gap-2 overflow-hidden pt-3">
                                <span className="truncate overline">
                                    Норма: <b className="text-accent-text">{b.norm} шт.</b>
                                </span>
                                <Badge tone={b.is_active ? 'success' : 'danger'} size="sm">
                                    {b.is_active ? 'Активна' : 'Архів'}
                                </Badge>
                            </span>
                        </Card>
                    </button>
                ))}
            </div>

            <Modal
                isOpen={modalOpen}
                onClose={() => setModalOpen(false)}
                title={editData.id ? 'Редагувати батарею' : 'Створити батарею'}
                size="sm"
                footer={
                    <Button
                        variant="success"
                        size="lg"
                        className="w-full"
                        onClick={() => saveMutation.mutate()}
                        isLoading={saveMutation.isPending}
                        disabled={!editData.name.trim()}
                    >
                        <Save size={16} aria-hidden="true" />
                        Зберегти
                    </Button>
                }
            >
                <div className="flex flex-col gap-4">
                    <Input
                        label="Назва (PRO-6S3P…)"
                        value={editData.name}
                        onChange={(e) => setEditData({ ...editData, name: e.target.value })}
                    />

                    <div className="flex gap-3">
                        <Input
                            label="Норма (шт)"
                            type="number"
                            value={editData.norm}
                            onChange={(e) =>
                                setEditData({ ...editData, norm: Number(e.target.value) })
                            }
                        />
                        <Input
                            label="Вага (необов'язково)"
                            value={editData.weight ?? ''}
                            onChange={(e) => setEditData({ ...editData, weight: e.target.value })}
                        />
                    </div>

                    <Switch
                        checked={editData.is_active}
                        onChange={(checked) => setEditData({ ...editData, is_active: checked })}
                        label="Відображати у Бригадирів"
                    />
                </div>
            </Modal>
        </div>
    );
}
