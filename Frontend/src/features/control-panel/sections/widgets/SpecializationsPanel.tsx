import { useState } from 'react';
import { Briefcase, GripVertical, Info, ShieldCheck } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
    DndContext,
    PointerSensor,
    closestCenter,
    useSensor,
    useSensors,
    type DragEndEvent,
} from '@dnd-kit/core';
import {
    SortableContext,
    arrayMove,
    useSortable,
    verticalListSortingStrategy,
} from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';

import {
    Badge,
    Button,
    Card,
    CardHeader,
    EmptyState,
    Input,
    Modal,
    Switch,
    useToast,
} from '@/components/ui';
import { staffApi, type ManagedSpecialization, type SystemRole } from '@/api/staff.api';
import { staffKeys } from '@/api/queryKeys';
import { SYSTEM_ROLE_LABELS } from '@/lib/roles';

/**
 * The dictionary of assignable posts (owner decision D-5).
 *
 * The list used to live in the backend code, so adding a post for the plant
 * meant a deploy. The director manages it here: a new post becomes assignable
 * everywhere at once, and retiring one blocks NEW assignment only — the
 * workers holding it keep it, and every report keeps showing it.
 *
 * The drag-order IS the sort order of every roster and report (backend
 * services/spec_order.py) — that is why the rows have handles.
 */

function SortableSpecRow({
    spec,
    onInfo,
    retirePending,
    ratePending,
    onRetire,
    onRate,
}: {
    spec: ManagedSpecialization;
    onInfo: (spec: ManagedSpecialization) => void;
    retirePending: boolean;
    ratePending: boolean;
    onRetire: (spec: ManagedSpecialization) => void;
    onRate: (spec: ManagedSpecialization, next: boolean) => void;
}) {
    const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
        id: spec.id,
    });

    return (
        <div
            ref={setNodeRef}
            style={{ transform: CSS.Transform.toString(transform), transition }}
            // Two storeys below `sm`, one line from `sm` up. Six zones on one
            // line — handle, name, info, switch, badge, button — needed over
            // 400px of fixed width, so on a phone the post name was the one
            // thing squeezed to nothing.
            className={`flex flex-col gap-2 rounded-md border border-line bg-canvas px-2 py-2.5 sm:flex-row sm:items-center sm:justify-between sm:gap-3 ${
                isDragging ? 'z-10 opacity-80 shadow-2' : ''
            }`}
        >
            <div className="flex min-w-0 items-center gap-2 sm:flex-1 sm:gap-3">
                {/* The handle takes the listeners, not the row: the row still
                    holds buttons and a switch that must stay clickable. */}
                <button
                    type="button"
                    aria-label={`Перетягнути: ${spec.label}`}
                    className="shrink-0 cursor-grab touch-none rounded p-1.5 text-ink-subtle hover:text-ink active:cursor-grabbing"
                    {...attributes}
                    {...listeners}
                >
                    <GripVertical size={16} aria-hidden="true" />
                </button>
                <span
                    className={`min-w-0 flex-1 truncate font-semibold ${spec.is_retired ? 'text-ink-subtle line-through' : 'text-ink'}`}
                >
                    {spec.label}
                </span>
                <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="shrink-0"
                    aria-label={`Про посаду: ${spec.label}`}
                    onClick={() => onInfo(spec)}
                >
                    <Info size={16} aria-hidden="true" />
                </Button>
            </div>
            {/* Lower storey on a phone, the tail of the line from `sm` up. */}
            <div className="flex shrink-0 flex-wrap items-center justify-end gap-2 pl-9 sm:gap-3 sm:pl-0">
                {/* The pay tier the salary report uses — a dictionary flag, not
                    a name match, so «Стажер паяльщик» can stay on the low rate. */}
                <Switch
                    label={<span className="whitespace-nowrap text-xs">Висока ставка</span>}
                    checked={spec.is_high_rate}
                    disabled={ratePending}
                    onChange={(next) => onRate(spec, next)}
                    className="shrink-0"
                />
                <Badge tone={spec.is_retired ? 'warning' : 'success'} size="sm">
                    {spec.is_retired ? 'Виведена' : 'В ужитку'}
                </Badge>
                <Button
                    type="button"
                    variant={spec.is_retired ? 'secondary' : 'outline'}
                    size="sm"
                    className="shrink-0 whitespace-nowrap"
                    disabled={retirePending}
                    onClick={() => onRetire(spec)}
                >
                    {spec.is_retired ? 'Повернути' : 'Вивести'}
                </Button>
            </div>
        </div>
    );
}

export default function SpecializationsPanel() {
    const toast = useToast();
    const queryClient = useQueryClient();
    const [newName, setNewName] = useState('');
    const [infoSpec, setInfoSpec] = useState<ManagedSpecialization | null>(null);
    const [rightsRole, setRightsRole] = useState<SystemRole | null>(null);

    const { data: dictionary = [], isLoading } = useQuery({
        queryKey: staffKeys.specializationDictionary(),
        queryFn: staffApi.getSpecializationDictionary,
    });

    // The rights viewer is read-only reference data — it changes only with a
    // deploy, so a long staleTime spares the endpoint.
    const { data: systemRoles = [] } = useQuery({
        queryKey: staffKeys.systemRoles(),
        queryFn: staffApi.getSystemRoles,
        staleTime: 1000 * 60 * 60,
    });
    // By the server's display_order, not by rank: «Директор» and «Керівник» are
    // level with each other (rank 6 both), so a rank sort is a tie the array's
    // own order silently decided — and it decided wrong.
    const rolesInOrder = [...systemRoles].sort((a, b) => a.display_order - b.display_order);

    // The prefix covers both the dictionary view and the assignable dropdowns.
    const refresh = () =>
        void queryClient.invalidateQueries({ queryKey: staffKeys.specializations() });

    const createMut = useMutation({
        mutationFn: staffApi.createSpecialization,
        onSuccess: () => {
            toast.success(`Посаду «${newName.trim()}» додано`);
            setNewName('');
            refresh();
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const retireMut = useMutation({
        mutationFn: ({ id, isRetired }: { id: number; isRetired: boolean }) =>
            staffApi.setSpecializationRetired(id, isRetired),
        onSuccess: (_res, { isRetired }) => {
            toast.success(isRetired ? 'Посаду виведено з ужитку' : 'Посаду повернуто в ужиток');
            refresh();
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const rateMut = useMutation({
        mutationFn: ({ id, isHighRate }: { id: number; isHighRate: boolean }) =>
            staffApi.setSpecializationHighRate(id, isHighRate),
        onSuccess: (_res, { isHighRate }) => {
            toast.success(
                isHighRate
                    ? 'Посаду переведено на високу ставку'
                    : 'Посаду переведено на звичайну ставку',
            );
            refresh();
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const reorderMut = useMutation({
        mutationFn: staffApi.reorderSpecializations,
        // The optimistic cache write happened in onDragEnd; success only
        // reconciles with the server, failure rolls back via refetch.
        onSuccess: refresh,
        onError: (err: Error) => {
            toast.error(err.message, 6000);
            refresh();
        },
    });

    // distance 5: a plain click must stay a click (info button, switch) —
    // only an actual drag past 5px lifts the row.
    const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 5 } }));

    const onDragEnd = (event: DragEndEvent) => {
        const { active, over } = event;
        if (!over || active.id === over.id) return;
        const oldIndex = dictionary.findIndex((s) => s.id === active.id);
        const newIndex = dictionary.findIndex((s) => s.id === over.id);
        if (oldIndex < 0 || newIndex < 0) return;
        const next = arrayMove(dictionary, oldIndex, newIndex);
        // Optimistic: the row lands where the director dropped it, instantly.
        queryClient.setQueryData(staffKeys.specializationDictionary(), next);
        reorderMut.mutate(next.map((s) => s.id));
    };

    const submit = (e: React.SyntheticEvent) => {
        e.preventDefault();
        const name = newName.trim();
        if (name.length < 2) {
            toast.error('Вкажіть назву посади');
            return;
        }
        createMut.mutate(name);
    };

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Briefcase size={16} aria-hidden="true" />
                        Довідник посад
                    </span>
                }
                subtitle="Перетягніть посади у потрібному порядку — саме так вони сортуються у табелях, звітах і списках. Виведена з ужитку посада лишається в людей, які її мають."
            />

            <form onSubmit={submit} className="mb-5 flex gap-3">
                <div className="min-w-0 flex-1">
                    <Input
                        aria-label="Назва нової посади"
                        placeholder="Нова посада, напр. «Фрезерувальник»"
                        value={newName}
                        maxLength={60}
                        onChange={(e) => setNewName(e.target.value)}
                    />
                </div>
                <Button type="submit" className="shrink-0" isLoading={createMut.isPending}>
                    Додати
                </Button>
            </form>

            {isLoading ? (
                <div className="py-4 text-center text-sm font-semibold text-ink-subtle">
                    Завантаження…
                </div>
            ) : (
                <DndContext
                    sensors={sensors}
                    collisionDetection={closestCenter}
                    onDragEnd={onDragEnd}
                >
                    <SortableContext
                        items={dictionary.map((s) => s.id)}
                        strategy={verticalListSortingStrategy}
                    >
                        <div className="flex max-h-[50vh] flex-col gap-2 overflow-y-auto">
                            {/* A dictionary that has been emptied out rendered
                                as a bare gap under the form, with nothing to
                                say the list was empty rather than broken. */}
                            {dictionary.length === 0 && (
                                <EmptyState
                                    title="Посад ще немає"
                                    description="Додайте першу посаду у формі вище."
                                />
                            )}
                            {dictionary.map((spec) => (
                                <SortableSpecRow
                                    key={spec.id}
                                    spec={spec}
                                    onInfo={setInfoSpec}
                                    retirePending={retireMut.isPending}
                                    ratePending={rateMut.isPending}
                                    onRetire={(s) =>
                                        retireMut.mutate({ id: s.id, isRetired: !s.is_retired })
                                    }
                                    onRate={(s, next) =>
                                        rateMut.mutate({ id: s.id, isHighRate: next })
                                    }
                                />
                            ))}
                        </div>
                    </SortableContext>
                </DndContext>
            )}

            {/* SYSTEM ROLES — read-only rights viewer. Roles are granted in the
                dossier; this block only answers «а що ця роль може?». */}
            <div className="mt-8 border-t border-line pt-6">
                <h3 className="mb-1 flex items-center gap-2 text-base font-semibold text-ink">
                    <ShieldCheck size={16} aria-hidden="true" />
                    Системні ролі
                </h3>
                <p className="mb-4 text-xs text-ink-muted">
                    Права доступу, не посади. Натисніть роль, щоб побачити її права; змінюються ролі
                    у досьє працівника.
                </p>
                <div className="flex flex-wrap gap-2">
                    {rolesInOrder.map((role) => (
                        <Button
                            key={role.role}
                            type="button"
                            variant="outline"
                            size="sm"
                            onClick={() => setRightsRole(role)}
                        >
                            {SYSTEM_ROLE_LABELS[role.role] ?? role.role}
                        </Button>
                    ))}
                </div>
            </div>

            {/* INFO MODAL — one «посада» in detail. */}
            {infoSpec && (
                <Modal
                    isOpen
                    onClose={() => setInfoSpec(null)}
                    size="sm"
                    title={`Посада: ${infoSpec.label}`}
                >
                    {/* gap-3 + shrink-0: «Ставка у зарплатному звіті» is long
                        enough that on a phone-width modal it pushed its own
                        value off the row. The label wraps, the value doesn't. */}
                    <div className="flex flex-col gap-3 text-sm">
                        <div className="flex items-center justify-between gap-3">
                            <span className="text-ink-muted">Статус</span>
                            <Badge tone={infoSpec.is_retired ? 'warning' : 'success'} size="sm">
                                {infoSpec.is_retired ? 'Виведена з ужитку' : 'В ужитку'}
                            </Badge>
                        </div>
                        <div className="flex items-center justify-between gap-3">
                            <span className="text-ink-muted">Ставка у зарплатному звіті</span>
                            <span className="shrink-0 font-semibold">
                                {infoSpec.is_high_rate ? 'Висока' : 'Звичайна'}
                            </span>
                        </div>
                        <div className="flex items-center justify-between gap-3">
                            <span className="text-ink-muted">Осіб на посаді</span>
                            <span className="shrink-0 font-semibold">{infoSpec.holders ?? 0}</span>
                        </div>
                    </div>
                </Modal>
            )}

            {/* RIGHTS MODAL — what one system role may do. */}
            {rightsRole && (
                <Modal
                    isOpen
                    onClose={() => setRightsRole(null)}
                    size="sm"
                    title={`Права: ${SYSTEM_ROLE_LABELS[rightsRole.role] ?? rightsRole.role}`}
                >
                    {rightsRole.permissions.length === 0 ? (
                        <p className="text-sm text-ink-muted">Роль не має окремих прав.</p>
                    ) : (
                        <ul className="flex list-none flex-col gap-2">
                            {rightsRole.permissions.map((p) => (
                                <li
                                    key={p.code}
                                    className="rounded-md bg-surface-raised px-3 py-2 text-sm text-ink"
                                >
                                    {p.label}
                                </li>
                            ))}
                        </ul>
                    )}
                </Modal>
            )}
        </Card>
    );
}
