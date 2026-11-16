import { useState } from 'react';
import { BookOpen, Plus } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { directorApi } from '@/api/director.api';
import { instructionsApi, type InstructionSummary } from '@/api/instructions.api';
import { directorKeys, instructionKeys, staffKeys } from '@/api/queryKeys';
import { staffApi } from '@/api/staff.api';
import { instructionsListQuery } from '@/features/panel/queries/instructions';
import {
    Button,
    Card,
    CardHeader,
    EmptyState,
    Select,
    Skeleton,
    useToast,
    type SelectOption,
} from '@/components/ui';
import {
    batteriesIn,
    batteryLabel,
    postLabel,
    postsIn,
} from '@/features/instructions/instructionLabels';
import { SPECIALIZATIONS } from '@/lib/roles';

import { InstructionEditor } from './instructions/InstructionEditor';
import { InstructionList } from './instructions/InstructionList';

/**
 * Which list is on screen: '' is every instruction, `spec:<code>` one post's,
 * `battery:<id>` one article's. A string, because it is a `<select>` value.
 */
type Scope = string;

function inScope(items: readonly InstructionSummary[], scope: Scope): InstructionSummary[] {
    if (scope.startsWith('spec:')) {
        const code = scope.slice('spec:'.length);
        return items.filter((item) => item.spec_code === code);
    }
    if (scope.startsWith('battery:')) {
        const id = Number(scope.slice('battery:'.length));
        return items.filter((item) => item.battery_id === id);
    }
    return [...items];
}

/**
 * «Інструкції» in the control panel («З-11»): the director's side of the
 * knowledge base. MANAGE_SYSTEM, the right every write route checks, and the
 * nav entry is behind the same right.
 *
 * The list is the server's whole list, drafts included (this reader may see
 * them). An order belongs to one list — a post's or an article's, the two
 * ways the floor looks things up — so dragging is offered once one of them is
 * chosen, and a drop sends that list's ids in one PUT /order, the way
 * «Довідник посад» does.
 */
export default function InstructionsTab() {
    const toast = useToast();
    const queryClient = useQueryClient();
    const [scope, setScope] = useState<Scope>('');
    // null: no editor; `{ id: null }`: a new instruction; `{ id }`: that one.
    const [editing, setEditing] = useState<{ id: number | null } | null>(null);

    const list = useQuery(instructionsListQuery());
    // The names to file under. Both lists are behind rights a director holds;
    // a reader missing one still gets a working editor — the shipped post map
    // and card numbers — rather than an empty select.
    const specs = useQuery({
        queryKey: staffKeys.specializations(),
        queryFn: () => staffApi.getSpecializations(),
    });
    const batteries = useQuery({
        queryKey: directorKeys.batteries(),
        queryFn: () => directorApi.getBatteries(),
    });

    const postNames = new Map<string, string>(
        (specs.data?.posts ?? []).map((post) => [post.value, post.label]),
    );
    const batteryNames = new Map<number, string>(
        (batteries.data ?? []).map((battery) => [battery.id, battery.name]),
    );
    // The list's own names, which the server sends with every row: a reader
    // missing one of the two dictionaries above still reads names, not post
    // codes and card numbers.
    const listedPosts = new Map<string, string>();
    const listedBatteries = new Map<number, string>();
    for (const item of list.data ?? []) {
        if (item.spec_code !== null && item.spec_label) {
            listedPosts.set(item.spec_code, item.spec_label);
        }
        if (item.battery_id !== null && item.battery_name) {
            listedBatteries.set(item.battery_id, item.battery_name);
        }
    }
    const postName = (code: string) =>
        postNames.get(code) ?? postLabel(code, listedPosts.get(code));
    const batteryName = (id: number) => batteryLabel(id, listedBatteries.get(id), batteryNames);

    const postOptions: SelectOption[] = specs.data
        ? specs.data.posts.map((post) => ({ value: post.value, label: post.label }))
        : SPECIALIZATIONS.filter((spec) => spec.value !== '').map((spec) => ({
              value: spec.value,
              label: spec.label,
          }));
    const batteryOptions: SelectOption[] = (batteries.data ?? []).map((battery) => ({
        value: battery.id,
        label: battery.name,
    }));

    const reorderMut = useMutation({
        mutationFn: (orderedIds: number[]) => instructionsApi.reorder(orderedIds),
        // The optimistic cache write happened in `reorder`; success only
        // reconciles with the server, failure rolls back via the refetch.
        onSuccess: () => void queryClient.invalidateQueries({ queryKey: instructionKeys.all }),
        onError: (err: Error) => {
            toast.error(err.message, 6000);
            void queryClient.invalidateQueries({ queryKey: instructionKeys.all });
        },
    });

    const items = list.data ?? [];
    const scoped = inScope(items, scope);

    const scopeOptions: SelectOption[] = [
        { value: '', label: 'Усі інструкції' },
        ...postsIn(items).map((post) => ({
            value: `spec:${post.code}`,
            label: postName(post.code),
            group: 'Посади',
        })),
        ...batteriesIn(items, batteryNames).map((battery) => ({
            value: `battery:${battery.id}`,
            label: battery.label,
            group: 'Вироби',
        })),
    ];

    const reorder = (next: InstructionSummary[]) => {
        // Optimistic: the rows land where they were dropped, written back into
        // the slots this list holds in the whole list.
        const moved = new Set(next.map((item) => item.id));
        let slot = 0;
        const whole = items.map((item) => (moved.has(item.id) ? (next[slot++] ?? item) : item));
        queryClient.setQueryData(instructionKeys.list(), whole);
        reorderMut.mutate(next.map((item) => item.id));
    };

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <BookOpen size={16} aria-hidden="true" />
                        Інструкції
                    </span>
                }
                subtitle="Текст, фото, відео й 3D-моделі для посад і виробів. Працівники бачать лише опубліковані."
                action={
                    <Button onClick={() => setEditing({ id: null })}>
                        <Plus size={16} aria-hidden="true" />
                        Нова інструкція
                    </Button>
                }
            />

            <div className="mb-4 flex flex-col gap-2 sm:max-w-md">
                <Select
                    label="Список"
                    value={scope}
                    options={scopeOptions}
                    onChange={(e) => setScope(e.target.value)}
                />
                {scope === '' && items.length > 1 && (
                    <p className="text-xs text-ink-muted">
                        Порядок задається в межах одного списку: виберіть посаду або виріб, щоб
                        перетягувати.
                    </p>
                )}
            </div>

            {list.isPending ? (
                <Skeleton lines={4} />
            ) : list.isError ? (
                <div className="flex flex-col items-start gap-3">
                    <p role="alert" className="text-sm font-semibold text-danger">
                        {list.error.message}
                    </p>
                    <Button variant="secondary" size="sm" onClick={() => void list.refetch()}>
                        Спробувати ще раз
                    </Button>
                </div>
            ) : scoped.length === 0 ? (
                <EmptyState
                    title="Інструкцій ще немає"
                    description="Додайте першу кнопкою «Нова інструкція»."
                />
            ) : (
                <InstructionList
                    items={scoped}
                    sortable={scope !== ''}
                    postName={postName}
                    batteryName={batteryName}
                    onOpen={(id) => setEditing({ id })}
                    onReorder={reorder}
                />
            )}

            {editing !== null && (
                <InstructionEditor
                    key={editing.id ?? 'new'}
                    instructionId={editing.id}
                    postOptions={postOptions}
                    batteryOptions={batteryOptions}
                    onClose={() => setEditing(null)}
                    onCreated={(id) => setEditing({ id })}
                />
            )}
        </Card>
    );
}
