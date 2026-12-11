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
    Select,
    Switch,
    useToast,
} from '@/components/ui';
import {
    staffApi,
    type CreatePostOptions,
    type ManagedSpecialization,
    type PostDeletionRequest,
    type PostDictionary,
    type PostRateOption,
    type SystemRole,
} from '@/api/staff.api';
import { staffKeys } from '@/api/queryKeys';
import { useStaffQuery } from '@/features/staff/api/staffQueries';
import { postDictionaryQuery } from '@/features/panel/queries/staff';
import { perHour } from '@/lib/money';
import { plural } from '@/lib/plural';
import { BUNDLE_KIND_LABEL } from '@/lib/roles';
import { RATES_LOCKED_REASON } from '@/features/control-panel/sections/payments/payments.utils';
import PostRequestBand from './PostRequestBand';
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

/**
 * The two kinds of row this panel draws, said in one word each («Л-2d», fix 3).
 *
 * Both lists below are named after the same things: since D1 a post's bundle
 * carries the post's own label, so «Директор» the post and «Директор» the
 * bundle sit on one screen under one word. The badge is what tells them apart
 * on the row itself, where the heading above is out of sight.
 */
function KindBadge({ kind }: { kind: keyof typeof BUNDLE_KIND_LABEL }) {
    return (
        <Badge tone="neutral" size="sm">
            {BUNDLE_KIND_LABEL[kind]}
        </Badge>
    );
}

// The management group: nobody leaves an internship into it, so it has no
// «типова посада» and the switch says why instead of offering one.
const MANAGEMENT_GROUP = 'management';

/** «Права як у» — the Select's value for «a specific person». */
const FROM_PERSON = 'person';
const FROM_POST_PREFIX = 'post:';

/** Why a post cannot be its group's default, or null when it can. */
function defaultRefusal(spec: ManagedSpecialization): string | null {
    if (!spec.group_code) return 'Спершу оберіть групу — типовою буває лише посада з групою.';
    if (spec.group_code === MANAGEMENT_GROUP) {
        return 'У керівництва немає типової посади: стажування завершується посадою з ділянки.';
    }
    if (spec.is_retired) return 'Виведена з ужитку посада не може бути типовою.';
    return null;
}

/** «Висока — 180 ₴/год»: one rate as a Select offers it. */
function rateOptionLabel(label: string, amount: number | null): string {
    return amount === null ? label : `${label} — ${perHour(amount)}`;
}

/**
 * The row's «Ставка» options: the live rates, plus the post's own when it is
 * not among them — the server refuses to retire a rate a post is on, so that
 * is a stale list, and the Select must still name what the post is paid at.
 */
function rateOptions(payRates: PostRateOption[], spec: ManagedSpecialization) {
    const options = payRates.map((rate) => ({
        value: rate.id,
        label: rateOptionLabel(rate.label, rate.amount),
    }));
    if (!payRates.some((rate) => rate.id === spec.pay_rate_id)) {
        options.push({
            value: spec.pay_rate_id,
            label: rateOptionLabel(spec.pay_rate_label ?? 'Ставка', spec.pay_rate_amount),
        });
    }
    return options;
}

// The bounds `ck_specializations_trainee_days` holds the column to («Э-1»).
const TRAINEE_DAYS_MIN = 1;
const TRAINEE_DAYS_MAX = 60;

/**
 * «Днів стажування» on a trainee post («Э-1»): how many marked days a trial on
 * it lasts. Saved when the field is left or Enter is pressed, like the rate
 * Select beside it saves on change — one fact about the post, not a form. A
 * number outside 1…60 is named under the field and never sent.
 */
function TraineeDaysField({
    spec,
    pending,
    disabled,
    onSave,
}: {
    spec: ManagedSpecialization;
    pending: boolean;
    disabled: boolean;
    onSave: (spec: ManagedSpecialization, days: number) => void;
}) {
    const saved = spec.trainee_days ?? 5;
    const [text, setText] = useState(String(saved));
    const days = Number(text);
    const valid = Number.isInteger(days) && days >= TRAINEE_DAYS_MIN && days <= TRAINEE_DAYS_MAX;
    const commit = () => {
        if (valid && days !== saved) onSave(spec, days);
    };
    return (
        // The unit stands beside the number: once a value is in the field its
        // placeholder is gone, and a bare «3» on a row says nothing (the review).
        <div className="flex shrink-0 items-start gap-2">
            <div className="w-16">
                <Input
                    inputSize="sm"
                    type="number"
                    inputMode="numeric"
                    min={TRAINEE_DAYS_MIN}
                    max={TRAINEE_DAYS_MAX}
                    step={1}
                    aria-label={`Днів стажування: ${spec.label}`}
                    placeholder="Днів стажування"
                    value={text}
                    disabled={pending || disabled}
                    error={valid ? undefined : `Від ${TRAINEE_DAYS_MIN} до ${TRAINEE_DAYS_MAX}`}
                    onChange={(e) => setText(e.target.value)}
                    onBlur={commit}
                    onKeyDown={(e) => {
                        if (e.key === 'Enter') commit();
                    }}
                />
            </div>
            <span aria-hidden="true" className="whitespace-nowrap pt-1.5 text-sm text-ink-muted">
                {plural(valid ? days : saved, 'день', 'дні', 'днів')} стажування
            </span>
        </div>
    );
}

function SortableSpecRow({
    spec,
    groupLabel,
    onInfo,
    onRights,
    retirePending,
    ratePending,
    onRetire,
    onRate,
    traineeDaysPending,
    onTraineeDays,
    payRates,
    mayRate,
    mayRetire,
    openRequest,
    decidedRequest,
    onAsk,
    askPending,
    onDecide,
    decidePending,
}: {
    spec: ManagedSpecialization;
    /** The group's name, or null for a post filed under none («Р-20»). */
    groupLabel: string | null;
    onInfo: (spec: ManagedSpecialization) => void;
    /**
     * Opens «Права посади». Drawn for every reader of this panel since
     * «Л-2d», fix 1: MANAGE_POSTS reads the post's rights and MANAGE_SYSTEM
     * edits them, and the dialog itself says which of the two this is. It
     * stays optional so a caller that has no editor to open may leave it out.
     */
    onRights?: (spec: ManagedSpecialization) => void;
    retirePending: boolean;
    ratePending: boolean;
    onRetire: (spec: ManagedSpecialization) => void;
    onRate: (spec: ManagedSpecialization, payRateId: number) => void;
    /** «Э-1»: «Днів стажування», drawn on a trainee post only. */
    traineeDaysPending: boolean;
    onTraineeDays: (spec: ManagedSpecialization, days: number) => void;
    /** «Щ»: the live rates of the list, which the row's «Ставка» offers. */
    payRates: PostRateOption[];
    /**
     * «БХ-2c»: whether the viewer holds `manage_pay_rates`. Moving a post to
     * another rate reprices everybody on it, so without the right the Select
     * is drawn disabled with the reason, never hidden: the keeper of posts
     * still sees which rate a post is on.
     */
    mayRate: boolean;
    /** Rank 5 and above retire directly; everybody else asks («Р-16»). */
    mayRetire: boolean;
    openRequest: PostDeletionRequest | undefined;
    decidedRequest: PostDeletionRequest | undefined;
    /** `done` runs once the ask is saved; a refusal keeps the typed reason. */
    onAsk: (spec: ManagedSpecialization, reason: string, done: () => void) => void;
    askPending: boolean;
    onDecide: (request: PostDeletionRequest, accept: boolean, note: string | null) => void;
    decidePending: boolean;
}) {
    const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
        id: spec.id,
    });
    const [asking, setAsking] = useState(false);
    // The ladder («Р-16»): a post at or above the viewer's rank is not theirs
    // to change. Yesterday's server sent nothing — then everything, as before.
    const mayEdit = spec.may_edit ?? true;

    return (
        <div
            ref={setNodeRef}
            style={{ transform: CSS.Transform.toString(transform), transition }}
            className={`flex flex-col gap-2 rounded-md border border-line bg-canvas px-2 py-2.5 ${
                isDragging ? 'z-10 opacity-80 shadow-2' : ''
            }`}
        >
            {/* Two storeys below `sm`, one line from `sm` up. Six zones on one
                line — handle, name, info, switch, badge, button — needed over
                400px of fixed width, so on a phone the post name was the one
                thing squeezed to nothing. */}
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between sm:gap-3">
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
                        <span className="truncate text-xs text-ink-muted">
                            {groupLabel ?? 'Група не задана'}
                            {spec.is_group_default && ' · типова посада групи'}
                        </span>
                        {!mayEdit && (
                            <span className="truncate text-xs text-ink-subtle">
                                Змінює той, хто стоїть вище за рівнем
                            </span>
                        )}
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
                    {spec.is_trainee && (
                        <TraineeDaysField
                            // Remounted when the saved number moves, so the
                            // field shows what the server holds after a save.
                            key={spec.trainee_days ?? 5}
                            spec={spec}
                            pending={traineeDaysPending}
                            disabled={!mayEdit}
                            onSave={onTraineeDays}
                        />
                    )}
                    {/* «Щ»: the rate of the list the post is paid at — a link,
                    not a name match, so «Стажер паяльщик» can stay on another
                    rate. Moving it reprices the post's unpaid days. */}
                    <div className="w-56 shrink-0">
                        <Select
                            selectSize="sm"
                            aria-label={`Ставка посади: ${spec.label}`}
                            value={spec.pay_rate_id}
                            disabled={ratePending || !mayEdit || !mayRate}
                            onChange={(e) => onRate(spec, Number(e.target.value))}
                            options={rateOptions(payRates, spec)}
                            {...(mayRate ? {} : { hint: RATES_LOCKED_REASON })}
                        />
                    </div>
                    <Badge tone={spec.is_retired ? 'warning' : 'success'} size="sm">
                        {spec.is_retired ? 'Виведена' : 'В ужитку'}
                    </Badge>
                    {mayRetire && mayEdit && (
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
                    )}
                    {/* Below rank 5 the retire is an ask («Р-16», owner 25.09.2026).
                    One open ask per post: the band below says it is waiting. */}
                    {!mayRetire && !spec.is_retired && !openRequest && !asking && (
                        <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            className="shrink-0 whitespace-nowrap"
                            onClick={() => setAsking(true)}
                        >
                            Запросити видалення
                        </Button>
                    )}
                </div>
            </div>
            <PostRequestBand
                // A fresh band per request: a decline half-typed under one ask
                // must not reappear under the next.
                key={openRequest?.id ?? 'none'}
                label={spec.label}
                mayRetire={mayRetire}
                mayEdit={mayEdit}
                open={openRequest}
                decided={openRequest ? undefined : decidedRequest}
                asking={asking && !openRequest && !spec.is_retired}
                onCancelAsk={() => setAsking(false)}
                onAsk={(reason) => onAsk(spec, reason, () => setAsking(false))}
                askPending={askPending}
                onDecide={onDecide}
                decidePending={decidePending}
            />
        </div>
    );
}

export default function SpecializationsPanel({
    canEditBundles = true,
    canManageSystem = false,
    canManageRates,
}: {
    canEditBundles?: boolean;
    /**
     * Whether the viewer holds `manage_system` («Л-2d», fix 2).
     *
     * Passed in rather than read off the roles payload, because it decides how
     * that payload is ASKED for: the server refuses `include_posts=true` to
     * anybody else, and a request made out of optimism would lose the whole
     * list to a 403 instead of losing one group.
     */
    canManageSystem?: boolean;
    /**
     * Whether the viewer holds `manage_pay_rates` («БХ-2c»). A post's rate is
     * a pay rule: the server refuses a moved rate without it, so the row's and
     * the new-post form's «Ставка» are drawn disabled with the reason and the
     * form sends no rate (the post lands on the default one). Required, so a
     * caller cannot forget to say it.
     */
    canManageRates: boolean;
}) {
    const toast = useToast();
    const queryClient = useQueryClient();
    const [newName, setNewName] = useState('');
    const [newGroup, setNewGroup] = useState('');
    /** «Щ»: '' — the plant's default rate. */
    const [newRate, setNewRate] = useState('');
    /** «Права як у»: '' = «Працівник», `post:<code>` or FROM_PERSON. */
    const [newSource, setNewSource] = useState('');
    const [newPerson, setNewPerson] = useState('');
    const [infoSpec, setInfoSpec] = useState<ManagedSpecialization | null>(null);
    /**
     * «Права посади» for one post — a row of the list, or the post just
     * created, whose rights a MANAGE_SYSTEM holder adjusts straight away.
     */
    const [rightsSpec, setRightsSpec] = useState<{ id: number; label: string } | null>(null);
    // `null` in the tuple is create-mode; the outer null means the dialog is
    // shut. A bare `SystemRole | null` could not tell those two apart.
    const [bundleEdit, setBundleEdit] = useState<{ bundle: SystemRole | null } | null>(null);

    const { data: dictionaryData, isLoading } = useQuery(postDictionaryQuery());
    const dictionary = dictionaryData?.rows ?? [];
    const groups = dictionaryData?.groups ?? [];
    const mayRetire = dictionaryData?.mayRetire ?? true;
    const payRates = dictionaryData?.payRates ?? [];
    const defaultRate = payRates.find((rate) => rate.is_default);

    // «Запросити видалення» («Р-16»): the open ask and the latest answer per
    // post, matched by the post's code — the request keeps a copy of it.
    const { data: requestsData } = useQuery({
        queryKey: staffKeys.postRequests(),
        queryFn: staffApi.getPostRequests,
    });
    const openByCode = new Map((requestsData?.open ?? []).map((r) => [r.spec_code, r]));
    const decidedByCode = new Map<string, PostDeletionRequest>();
    // Newest first from the server, so the first seen per post is the latest.
    for (const r of requestsData?.decided ?? []) {
        if (!decidedByCode.has(r.spec_code)) decidedByCode.set(r.spec_code, r);
    }
    const groupName = (code: string | null | undefined) =>
        code ? (groups.find((g) => g.code === code)?.label ?? code) : null;
    // The info dialog reads the row from the list, not the snapshot it was
    // opened with: its group and default switches save at once, and the
    // dialog must show what was just saved.
    const infoRow = infoSpec ? (dictionary.find((s) => s.id === infoSpec.id) ?? infoSpec) : null;

    // Only asked for once somebody picks «Конкретна людина»: the roster is not
    // a cheap call, and most posts are copied from a post or from nothing.
    const { data: staff = [] } = useStaffQuery(newSource === FROM_PERSON);

    // Short staleTime, not the hour it used to be: since batch 10 the bundles
    // are editable from this very screen, and a stale matrix would offer a
    // right the director has just taken away.
    // Post bundles ride along for a MANAGE_SYSTEM reader, under a key of their
    // own so the dossier's shorter copy of this list is never served the
    // longer one («Л-2d», fix 2).
    const withPosts = canEditBundles && canManageSystem;
    const { data: rolesPayload } = useQuery({
        queryKey: withPosts ? staffKeys.systemRolesWithPosts() : staffKeys.systemRoles(),
        queryFn: () => staffApi.getSystemRoles({ includePosts: withPosts }),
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
    // Two lists, not one sorted list with badges in it: a post's bundle is
    // edited from its own row above and nowhere else, so mixing it into the
    // editable list would be offering a click that ends in a refusal.
    const systemBundles = rolesInOrder.filter((role) => !role.is_post_base);
    const postBundles = rolesInOrder.filter((role) => role.is_post_base);

    // The prefix covers both the dictionary view and the assignable dropdowns.
    const refresh = () =>
        void queryClient.invalidateQueries({ queryKey: staffKeys.specializations() });

    const createMut = useMutation({
        mutationFn: ({ name, options }: { name: string; options: CreatePostOptions }) =>
            staffApi.createSpecialization(name, options),
        onSuccess: (res) => {
            toast.success(`Посаду «${res.data.label}» додано`);
            setNewName('');
            setNewGroup('');
            setNewRate('');
            setNewSource('');
            setNewPerson('');
            refresh();
            // The copy is a starting point: whoever may edit a post's rights
            // is taken straight to the grid to adjust it. Everybody else has
            // the row's own «Права посади» button to read what was copied.
            if (canEditBundles && canManageSystem) {
                setRightsSpec({ id: res.data.id, label: res.data.label });
            }
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const groupMut = useMutation({
        mutationFn: ({ id, groupCode }: { id: number; groupCode: string | null }) =>
            staffApi.setSpecializationGroup(id, groupCode),
        onSuccess: (_res, { groupCode }) => {
            toast.success(groupCode ? `Групу змінено: ${groupName(groupCode)}` : 'Групу знято');
            refresh();
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const defaultMut = useMutation({
        mutationFn: ({ id, isDefault }: { id: number; isDefault: boolean }) =>
            staffApi.setSpecializationGroupDefault(id, isDefault),
        onSuccess: (_res, { isDefault }) => {
            toast.success(
                isDefault
                    ? 'Посаду зроблено типовою для групи'
                    : 'Посада більше не типова для групи',
            );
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
        mutationFn: ({ id, payRateId }: { id: number; label: string; payRateId: number }) =>
            staffApi.setSpecializationRate(id, payRateId),
        onSuccess: (_res, { label, payRateId }) => {
            const rate = payRates.find((r) => r.id === payRateId);
            toast.success(
                `Посаду «${label}» переведено на ставку «${rate?.label ?? payRateId}» — неоплачені дні перераховано`,
            );
            refresh();
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const traineeDaysMut = useMutation({
        mutationFn: ({ id, days }: { id: number; label: string; days: number }) =>
            staffApi.setSpecializationTraineeDays(id, days),
        onSuccess: (_res, { label, days }) => {
            toast.success(
                `Стажування на посаді «${label}» тепер ${days} ${plural(days, 'відмічений день', 'відмічені дні', 'відмічених днів')}`,
            );
            refresh();
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const askMut = useMutation({
        mutationFn: ({ id, reason }: { id: number; reason: string }) =>
            staffApi.requestPostDeletion(id, reason),
        onSuccess: () => {
            toast.success('Запит на видалення надіслано керівнику зміни й директору');
            refresh();
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const decideMut = useMutation({
        mutationFn: ({
            request,
            accept,
            note,
        }: {
            request: PostDeletionRequest;
            accept: boolean;
            note: string | null;
        }) => staffApi.decidePostRequest(request.id, accept, note),
        onSuccess: (_res, { request, accept }) => {
            toast.success(
                accept
                    ? `Запит прийнято: посаду «${request.spec_label}» виведено з ужитку`
                    : `Запит щодо посади «${request.spec_label}» відхилено`,
            );
            refresh();
        },
        onError: (err: Error) => {
            toast.error(err.message, 6000);
            refresh();
        },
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
        queryClient.setQueryData<PostDictionary>(staffKeys.postDictionary(), {
            rows: next,
            groups,
            mayRetire,
            payRates,
        });
        reorderMut.mutate(next.map((s) => s.id));
    };

    const submit = (e: React.SyntheticEvent) => {
        e.preventDefault();
        const name = newName.trim();
        if (name.length < 2) {
            toast.error('Вкажіть назву посади');
            return;
        }
        const options: CreatePostOptions = {};
        if (newGroup) options.groupCode = newGroup;
        // «БХ-2c»: without the rules' right no rate is sent at all.
        if (newRate && canManageRates) options.payRateId = Number(newRate);
        if (newSource.startsWith(FROM_POST_PREFIX)) {
            options.rightsFromPost = newSource.slice(FROM_POST_PREFIX.length);
        } else if (newSource === FROM_PERSON) {
            if (!newPerson) {
                toast.error('Оберіть людину, чиї права скопіювати');
                return;
            }
            options.rightsFromWorker = Number(newPerson);
        }
        createMut.mutate({ name, options });
    };

    const sourcePost = newSource.startsWith(FROM_POST_PREFIX)
        ? dictionary.find((s) => s.value === newSource.slice(FROM_POST_PREFIX.length))
        : undefined;
    const sourceHint =
        newSource === FROM_PERSON
            ? 'Посада отримає всі права цієї людини разом з її особистими винятками; рівень і вхід за паролем — як у її набору.'
            : sourcePost
              ? `Посада отримає рівень і всі права посади «${sourcePost.label}».`
              : 'Посада отримає два базові права «Працівника»; решту додають у «Права посади».';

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

            {/* Name, group, and where the rights come from («Р-20»). The copy
                is bounded by the server — a source above the creator, or one
                holding a right the creator lacks, is refused with the reason —
                so MANAGE_POSTS alone still cannot assemble authority. */}
            <form onSubmit={submit} className="mb-5 flex flex-col gap-3">
                <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                    <Input
                        label="Назва нової посади"
                        placeholder="Напр. «Фрезерувальник»"
                        value={newName}
                        maxLength={60}
                        onChange={(e) => setNewName(e.target.value)}
                    />
                    <Select
                        label="Група"
                        value={newGroup}
                        onChange={(e) => setNewGroup(e.target.value)}
                        options={[
                            { value: '', label: 'Не задана' },
                            ...groups.map((g) => ({ value: g.code, label: g.label })),
                        ]}
                    />
                    <Select
                        label="Ставка"
                        value={canManageRates ? newRate : ''}
                        onChange={(e) => setNewRate(e.target.value)}
                        disabled={!canManageRates}
                        {...(canManageRates ? {} : { hint: RATES_LOCKED_REASON })}
                        options={[
                            {
                                value: '',
                                label: defaultRate
                                    ? `${rateOptionLabel(defaultRate.label, defaultRate.amount)} (типова)`
                                    : 'Типова',
                            },
                            ...payRates
                                .filter((rate) => !rate.is_default)
                                .map((rate) => ({
                                    value: rate.id,
                                    label: rateOptionLabel(rate.label, rate.amount),
                                })),
                        ]}
                    />
                    <Select
                        label="Права як у"
                        value={newSource}
                        onChange={(e) => {
                            setNewSource(e.target.value);
                            setNewPerson('');
                        }}
                        options={[
                            { value: '', label: 'Працівник — базові права' },
                            ...dictionary
                                .filter((s) => !s.is_retired)
                                .map((s) => ({
                                    value: `${FROM_POST_PREFIX}${s.value}`,
                                    label: s.label,
                                    group: 'Посада',
                                })),
                            { value: FROM_PERSON, label: 'Конкретна людина…' },
                        ]}
                    />
                </div>
                {newSource === FROM_PERSON && (
                    <Select
                        label="Людина"
                        value={newPerson}
                        placeholder="Оберіть людину"
                        onChange={(e) => setNewPerson(e.target.value)}
                        options={staff.map((w) => ({
                            value: w.id,
                            label: `${w.full_name} · №${w.unique_code}`,
                        }))}
                    />
                )}
                <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                    <p className="text-xs text-ink-muted">{sourceHint}</p>
                    <Button type="submit" className="shrink-0" isLoading={createMut.isPending}>
                        Додати
                    </Button>
                </div>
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
                                    groupLabel={groupName(spec.group_code)}
                                    onInfo={setInfoSpec}
                                    // Offered to every reader of this screen
                                    // since «Л-2d» fix 1: the post's rights are
                                    // READ on `manage_posts` — the right this
                                    // whole panel opens on — and the dialog
                                    // itself greys out for anybody who may not
                                    // save them.
                                    onRights={setRightsSpec}
                                    retirePending={retireMut.isPending}
                                    ratePending={rateMut.isPending}
                                    mayRate={canManageRates}
                                    onRetire={(s) =>
                                        retireMut.mutate({ id: s.id, isRetired: !s.is_retired })
                                    }
                                    onRate={(s, payRateId) =>
                                        rateMut.mutate({ id: s.id, label: s.label, payRateId })
                                    }
                                    traineeDaysPending={traineeDaysMut.isPending}
                                    onTraineeDays={(s, days) =>
                                        traineeDaysMut.mutate({ id: s.id, label: s.label, days })
                                    }
                                    payRates={payRates}
                                    mayRetire={mayRetire}
                                    openRequest={openByCode.get(spec.value)}
                                    decidedRequest={decidedByCode.get(spec.value)}
                                    onAsk={(s, reason, done) =>
                                        askMut.mutate({ id: s.id, reason }, { onSuccess: done })
                                    }
                                    askPending={askMut.isPending}
                                    onDecide={(request, accept, note) =>
                                        decideMut.mutate({ request, accept, note })
                                    }
                                    decidePending={decideMut.isPending}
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
                        {systemBundles.map((role) => (
                            <button
                                key={role.role}
                                type="button"
                                className="flex w-full flex-col gap-1 rounded-md border border-line bg-canvas px-3 py-2.5 text-left transition-colors hover:border-accent/50"
                                onClick={() => setBundleEdit({ bundle: role })}
                            >
                                <span className="flex flex-wrap items-center gap-2">
                                    <span className="font-semibold text-ink">{role.label}</span>
                                    <KindBadge kind="bundle" />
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
                        {systemBundles.length === 0 && (
                            <EmptyState
                                title="Набори прав не завантажилися"
                                description="Оновіть сторінку — система працює на зашитій карті прав."
                            />
                        )}
                    </div>

                    {/* THE POSTS' OWN BUNDLES — read-only here («Л-2d», fix 2).
                        Since D1 almost everybody on the plant wears one of
                        these rather than a named bundle, so a list of seven
                        system roles with «Бригадир» empty in it, while every
                        foreman stands on a bundle this screen did not mention,
                        is a map missing the roads people drive on. They are
                        edited from the post's own row above — the button with
                        the shield — and pressing one here says so. */}
                    {postBundles.length > 0 && (
                        <div className="mt-6 border-t border-line pt-5">
                            <h3 className="mb-1 flex items-center gap-2 text-base font-semibold text-ink">
                                <Briefcase size={16} aria-hidden="true" />
                                Набори посад (лише перегляд)
                            </h3>
                            <p className="mb-4 text-xs text-ink-muted">
                                Кожна посада має власний набір прав і зветься так само, як вона.
                                Змінюють його у рядку посади вище, кнопкою «Права посади».
                            </p>
                            <div className="flex flex-col gap-2">
                                {postBundles.map((role) => (
                                    <button
                                        key={role.role}
                                        type="button"
                                        className="flex w-full flex-col gap-1 rounded-md border border-line bg-canvas px-3 py-2.5 text-left transition-colors hover:border-accent/50"
                                        onClick={() => setBundleEdit({ bundle: role })}
                                    >
                                        <span className="flex flex-wrap items-center gap-2">
                                            <span className="font-semibold text-ink">
                                                {role.label}
                                            </span>
                                            <KindBadge kind="post" />
                                            {role.long_session && (
                                                <Badge tone="info" size="sm">
                                                    Вхід із паролем
                                                </Badge>
                                            )}
                                        </span>
                                        <span className="text-xs text-ink-muted">
                                            Рівень: {role.rank} · Прав: {role.permissions.length} ·
                                            Носять: {role.holders}
                                        </span>
                                    </button>
                                ))}
                            </div>
                        </div>
                    )}
                </div>
            )}

            {/* INFO MODAL — one «посада» in detail. */}
            {infoRow && (
                <Modal
                    isOpen
                    onClose={() => setInfoSpec(null)}
                    size="sm"
                    title={`Посада: ${infoRow.label}`}
                >
                    {/* gap-3 + shrink-0: «Ставка у зарплатному звіті» is long
                        enough that on a phone-width modal it pushed its own
                        value off the row. The label wraps, the value doesn't. */}
                    <div className="flex flex-col gap-3 text-sm">
                        <div className="flex items-center justify-between gap-3">
                            <span className="text-ink-muted">Статус</span>
                            <Badge tone={infoRow.is_retired ? 'warning' : 'success'} size="sm">
                                {infoRow.is_retired ? 'Виведена з ужитку' : 'В ужитку'}
                            </Badge>
                        </div>
                        <div className="flex items-center justify-between gap-3">
                            <span className="text-ink-muted">Ставка</span>
                            <span className="shrink-0 font-semibold">
                                {rateOptionLabel(
                                    infoRow.pay_rate_label ?? '—',
                                    infoRow.pay_rate_amount,
                                )}
                            </span>
                        </div>
                        {infoRow.is_trainee && (
                            <div className="flex items-center justify-between gap-3">
                                <span className="text-ink-muted">Днів стажування</span>
                                <span className="shrink-0 font-semibold">
                                    {infoRow.trainee_days ?? 5}
                                </span>
                            </div>
                        )}
                        <div className="flex items-center justify-between gap-3">
                            <span className="text-ink-muted">Осіб на посаді</span>
                            <span className="shrink-0 font-semibold">{infoRow.holders ?? 0}</span>
                        </div>
                        {/* The group and its default save at once, like the
                            two controls on the row: each is one fact about
                            the post, not a form to fill in («Р-20»). */}
                        <div className="flex flex-col gap-3 border-t border-line pt-3">
                            <Select
                                label="Група посади"
                                hint="Група визначає ділянку старшого: посада з групою веде всі посади групи, що стоять нижче за неї."
                                selectSize="sm"
                                value={infoRow.group_code ?? ''}
                                disabled={groupMut.isPending || infoRow.may_edit === false}
                                onChange={(e) =>
                                    groupMut.mutate({
                                        id: infoRow.id,
                                        groupCode: e.target.value || null,
                                    })
                                }
                                options={[
                                    { value: '', label: 'Не задана' },
                                    ...groups.map((g) => ({ value: g.code, label: g.label })),
                                ]}
                            />
                            <Switch
                                label="Типова посада групи"
                                description={
                                    defaultRefusal(infoRow) ??
                                    'Стажування, для якого обрали лише групу, завершується на цій посаді.'
                                }
                                checked={Boolean(infoRow.is_group_default)}
                                disabled={
                                    defaultMut.isPending ||
                                    infoRow.may_edit === false ||
                                    (!infoRow.is_group_default && defaultRefusal(infoRow) !== null)
                                }
                                onChange={(next) =>
                                    defaultMut.mutate({ id: infoRow.id, isDefault: next })
                                }
                            />
                        </div>
                        {/* The same button for a reader and for a writer: the
                            dialog behind it opens read-only when the person
                            may not save, and says whose right that is. A hint
                            here INSTEAD of the button hid the rights of a post
                            from the one person whose whole job is posts. */}
                        <div className="border-t border-line pt-3">
                            <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                onClick={() => {
                                    setRightsSpec(infoRow);
                                    setInfoSpec(null);
                                }}
                            >
                                <ShieldCheck size={14} aria-hidden="true" />
                                Права посади
                            </Button>
                        </div>
                    </div>
                </Modal>
            )}

            {/* «ПРАВА ПОСАДИ» — the post's own bundle. Editable for a
                MANAGE_SYSTEM holder, read-only for everybody else; the payload
                is what the rank Select names its steps after, and a reader who
                never asked for the bundle list simply gets the level as a
                line. */}
            {rightsSpec && (
                <PostRightsModal
                    specId={rightsSpec.id}
                    specLabel={rightsSpec.label}
                    {...(rolesPayload && { payload: rolesPayload })}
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
