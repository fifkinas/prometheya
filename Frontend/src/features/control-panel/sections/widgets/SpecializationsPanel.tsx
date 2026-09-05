import { useState } from 'react';
import { Briefcase, GripVertical, Info, Plus, ShieldCheck } from 'lucide-react';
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
import PostRightsModal from './PostRightsModal';
import RoleBundleModal from './RoleBundleModal';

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
 *
 * Since 21.08.2026 the dictionary is behind MANAGE_POSTS rather than
 * MANAGE_SYSTEM, so the HR manager keeps it too. `canEditBundles` is what she
 * does NOT get: the rights matrix is every permission in the system, and it
 * has nothing to do with typing «Фрезерувальник» into a list of posts. With
 * the flag off the panel does not even ASK for /admin/roles — a matrix
 * fetched and then hidden is a matrix in somebody's browser.
 */

function SortableSpecRow({
    spec,
    onInfo,
    onRights,
    retirePending,
    ratePending,
    onRetire,
    onRate,
}: {
    spec: ManagedSpecialization;
    onInfo: (spec: ManagedSpecialization) => void;
    /** Opens «Права посади» — absent for a viewer without MANAGE_SYSTEM. */
    onRights?: (spec: ManagedSpecialization) => void;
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
                <span className="flex min-w-0 flex-1 flex-col">
                    <span
                        className={`truncate font-semibold ${spec.is_retired ? 'text-ink-subtle line-through' : 'text-ink'}`}
                    >
                        {spec.label}
                    </span>
                </span>
                {/* The post's own bundle: what everybody on this post may do,
                    and what a move onto it resets a person's rights to. */}
                {onRights && (
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="shrink-0"
                        aria-label={`Права посади: ${spec.label}`}
                        onClick={() => onRights(spec)}
                    >
                        <ShieldCheck size={16} aria-hidden="true" />
                    </Button>
                )}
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

export default function SpecializationsPanel({
    canEditBundles = true,
}: {
    canEditBundles?: boolean;
}) {
    const toast = useToast();
    const queryClient = useQueryClient();
    const [newName, setNewName] = useState('');
    const [infoSpec, setInfoSpec] = useState<ManagedSpecialization | null>(null);
    /** «Права посади» for one row — the post whose bundle is being edited. */
    const [rightsSpec, setRightsSpec] = useState<ManagedSpecialization | null>(null);
    // `null` in the tuple is create-mode; the outer null means the dialog is
    // shut. A bare `SystemRole | null` could not tell those two apart.
    const [bundleEdit, setBundleEdit] = useState<{ bundle: SystemRole | null } | null>(null);

    const { data: dictionary = [], isLoading } = useQuery({
        queryKey: staffKeys.specializationDictionary(),
        queryFn: staffApi.getSpecializationDictionary,
    });

    // Short staleTime, not the hour it used to be: since batch 10 the bundles
    // are editable from this very screen, and a stale matrix would offer a
    // right the director has just taken away.
    const { data: rolesPayload } = useQuery({
        queryKey: staffKeys.systemRoles(),
        queryFn: staffApi.getSystemRoles,
        staleTime: 1000 * 60,
        enabled: canEditBundles,
    });
    // By the server's display_order, not by rank: «Директор» and «Програміст»
    // are level with each other (rank 6 both), so a rank sort is a tie the
    // array's own order silently decided — and it decided wrong. Since «Ж-1b»
    // this list is read as the plant's org chart, top to bottom, which makes
    // the order the point rather than a detail.
    const rolesInOrder = [...(rolesPayload?.data ?? [])].sort(
        (a, b) => a.display_order - b.display_order,
    );

    // The prefix covers both the dictionary view and the assignable dropdowns.
    const refresh = () =>
        void queryClient.invalidateQueries({ queryKey: staffKeys.specializations() });

    const createMut = useMutation({
        mutationFn: (name: string) => staffApi.createSpecialization(name),
        onSuccess: () => {
            // The new post starts on a clone of «Працівник»; its rights are
            // raised afterwards from the row's own «Права посади» button.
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

            {/* One field: a new post starts on a clone of «Працівник» — the
                least privileged thing in the system — and its rights are
                raised afterwards from the row's «Права посади». Creating and
                empowering are two acts on purpose: MANAGE_POSTS alone must
                not assemble authority. */}
            <form onSubmit={submit} className="mb-5 flex flex-col gap-3 sm:flex-row sm:items-end">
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
                                    {...(canEditBundles && { onRights: setRightsSpec })}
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

            {/* SYSTEM ROLES — the rights matrix itself. Read-only until batch
                10: a role was a dictionary in the backend code, so adding one
                meant a deploy and the plant could not describe a job the seven
                hardcoded roles did not already describe. Who WEARS a bundle is
                still decided in the dossier; what a bundle GRANTS is decided
                here.

                Gone rather than hidden without the right: the query above is
                disabled, so a `hidden` wrapper would be hiding an empty list
                under «Набори прав не завантажилися». Nothing to hide is better
                than something to hide. */}
            {canEditBundles && (
                <div className="mt-8 border-t border-line pt-6">
                    <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
                        <h3 className="flex items-center gap-2 text-base font-semibold text-ink">
                            <ShieldCheck size={16} aria-hidden="true" />
                            Системні ролі (набори прав)
                        </h3>
                        <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            disabled={!rolesPayload}
                            onClick={() => setBundleEdit({ bundle: null })}
                        >
                            <Plus size={14} aria-hidden="true" />
                            Додати набір прав
                        </Button>
                    </div>
                    <p className="mb-4 text-xs text-ink-muted">
                        Права доступу, не посади. Натисніть набір, щоб побачити і змінити його
                        права. Кому саме дати набір — вирішується у досьє працівника.
                    </p>
                    <div className="flex flex-col gap-2">
                        {rolesInOrder.map((role) => (
                            <button
                                key={role.role}
                                type="button"
                                className="flex w-full flex-col gap-1 rounded-md border border-line bg-canvas px-3 py-2.5 text-left transition-colors hover:border-accent/50"
                                onClick={() => setBundleEdit({ bundle: role })}
                            >
                                <span className="flex flex-wrap items-center gap-2">
                                    <span className="font-semibold text-ink">{role.label}</span>
                                    {role.is_protected && (
                                        <Badge tone="warning" size="sm">
                                            Аварійний доступ
                                        </Badge>
                                    )}
                                    {role.long_session && (
                                        <Badge tone="info" size="sm">
                                            Вхід із паролем
                                        </Badge>
                                    )}
                                    {!role.is_builtin && (
                                        <Badge tone="accent" size="sm">
                                            Створений вручну
                                        </Badge>
                                    )}
                                </span>
                                <span className="text-xs text-ink-muted">
                                    Прав: {role.permissions.length} · Носять: {role.holders} ·
                                    Посад: {role.posts}
                                </span>
                            </button>
                        ))}
                        {rolesInOrder.length === 0 && (
                            <EmptyState
                                title="Набори прав не завантажилися"
                                description="Оновіть сторінку — система працює на зашитій карті прав."
                            />
                        )}
                    </div>
                </div>
            )}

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
                        <div className="border-t border-line pt-3">
                            {canEditBundles ? (
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="outline"
                                    onClick={() => {
                                        setRightsSpec(infoSpec);
                                        setInfoSpec(null);
                                    }}
                                >
                                    <ShieldCheck size={14} aria-hidden="true" />
                                    Права посади
                                </Button>
                            ) : (
                                <p className="text-xs text-ink-muted">
                                    Посада сама несе базові права кожного, хто її обіймає. Змінює їх
                                    «Директор» у «Правах посади».
                                </p>
                            )}
                        </div>
                    </div>
                </Modal>
            )}

            {/* «ПРАВА ПОСАДИ» — the post's own bundle, editable. */}
            {rightsSpec && rolesPayload && (
                <PostRightsModal
                    specId={rightsSpec.id}
                    specLabel={rightsSpec.label}
                    payload={rolesPayload}
                    onClose={() => setRightsSpec(null)}
                />
            )}

            {/* RIGHTS MATRIX — one «набір прав» in full, editable. */}
            {bundleEdit && rolesPayload && (
                <RoleBundleModal
                    bundle={bundleEdit.bundle}
                    payload={rolesPayload}
                    onClose={() => setBundleEdit(null)}
                />
            )}
        </Card>
    );
}
