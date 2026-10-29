import { useState } from 'react';
import { Palette, Plus, Trash2 } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { batteryColorsApi, type ColorGroup } from '@/api/batteryColors.api';
import { directorKeys } from '@/api/queryKeys';
import BatteryName from '@/components/BatteryName';
import { Button, Card, CardHeader, EmptyState, Input, useConfirm, useToast } from '@/components/ui';
import { HEX, effectiveColor } from '@/lib/batteryColor';
import { plural } from '@/lib/plural';
import { refreshBatteryColors } from '@/features/control-panel/sections/batteries/colorRefresh';

interface ColorsPanelProps {
    /** manage_system: every write behind this section asks for it. */
    canManage: boolean;
}

/** What a new group starts with: the hall palette's sky, the first free tint. */
const NEW_GROUP_COLOR = '#1f62a8';

const cardsWord = (count: number) => `${count} ${plural(count, 'картка', 'картки', 'карток')}`;

/** A typed hex, lower-cased, with the «#» a person tends to leave out. */
const normaliseHex = (value: string) => {
    const trimmed = value.trim().toLowerCase();
    return trimmed.startsWith('#') ? trimmed : `#${trimmed}`;
};

/**
 * One colour as two controls: the browser's picker and the hex it holds.
 *
 * Both edit the same draft, so the hex can be pasted from a palette and the
 * picker dragged by eye; the draft is only sent when it is a valid `#rrggbb`.
 */
function ColorInput({
    value,
    onChange,
    disabled,
    label,
}: {
    value: string;
    onChange: (next: string) => void;
    disabled: boolean;
    label: string;
}) {
    const valid = HEX.test(value);
    return (
        <span className="flex items-center gap-2">
            <input
                type="color"
                aria-label={`${label}: вибрати на палітрі`}
                value={valid ? value : '#000000'}
                disabled={disabled}
                onChange={(e) => onChange(e.target.value)}
                className="h-9 w-11 shrink-0 cursor-pointer rounded-md border border-line bg-canvas p-0.5 disabled:cursor-not-allowed"
            />
            <Input
                aria-label={`${label}: код #rrggbb`}
                inputSize="sm"
                value={value}
                disabled={disabled}
                maxLength={7}
                onChange={(e) => onChange(normaliseHex(e.target.value))}
                error={valid ? undefined : 'Колір задається як #rrggbb'}
                className="w-28 font-mono"
            />
        </span>
    );
}

function GroupRow({ group, canManage }: { group: ColorGroup; canManage: boolean }) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    const [name, setName] = useState(group.name);
    const [color, setColor] = useState(group.color);

    const changed = name.trim() !== group.name || color !== group.color;
    const valid = name.trim() !== '' && HEX.test(color);

    const save = useMutation({
        mutationFn: () =>
            batteryColorsApi.updateGroup(group.id, {
                ...(name.trim() !== group.name ? { name: name.trim() } : {}),
                ...(color !== group.color ? { color } : {}),
            }),
        onSuccess: (saved) => {
            toast.success(`Групу «${saved.name}» збережено: ${saved.color}`);
            refreshBatteryColors(queryClient);
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const remove = useMutation({
        mutationFn: () => batteryColorsApi.deleteGroup(group.id),
        onSuccess: (gone) => {
            toast.success(
                gone.cards > 0
                    ? `Групу «${gone.name}» видалено — ${cardsWord(gone.cards)} тепер без кольору`
                    : `Групу «${gone.name}» видалено`,
            );
            refreshBatteryColors(queryClient);
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const askRemove = async () => {
        const count = group.cards.length;
        const ok = await confirm({
            title: `Видалити колірну групу «${group.name}»?`,
            message:
                count > 0
                    ? `${cardsWord(count)} цієї групи стануть без кольору на всіх екранах вибору. Самі картки батарей не зміняться.`
                    : 'У групі немає жодної картки.',
            confirmLabel: 'Видалити групу',
            danger: true,
        });
        if (ok) remove.mutate();
    };

    return (
        <li className="flex flex-col gap-3 border-b border-line px-3 py-3 last:border-b-0">
            <div className="flex flex-wrap items-center gap-3">
                <Input
                    aria-label={`Назва групи «${group.name}»`}
                    inputSize="sm"
                    value={name}
                    maxLength={40}
                    disabled={!canManage}
                    onChange={(e) => setName(e.target.value)}
                    onKeyDown={(e) => {
                        if (e.key === 'Enter' && changed && valid) save.mutate();
                    }}
                    className="w-48"
                />
                <ColorInput
                    value={color}
                    onChange={setColor}
                    disabled={!canManage}
                    label={`Колір групи «${group.name}»`}
                />
                {canManage && (
                    <span className="ml-auto flex items-center gap-2">
                        {changed && (
                            <Button
                                size="sm"
                                variant="primary"
                                disabled={!valid}
                                isLoading={save.isPending}
                                onClick={() => save.mutate()}
                            >
                                Зберегти групу
                            </Button>
                        )}
                        <Button
                            size="sm"
                            variant="danger"
                            isLoading={remove.isPending}
                            onClick={() => void askRemove()}
                            aria-label={`Видалити групу «${group.name}»`}
                        >
                            <Trash2 size={16} aria-hidden="true" />
                            Видалити
                        </Button>
                    </span>
                )}
            </div>
            {group.cards.length === 0 ? (
                <p className="m-0 text-sm text-ink-muted">
                    Жодна картка ще не в цій групі — групу вибирають у картці батареї.
                </p>
            ) : (
                <ul className="m-0 flex list-none flex-wrap gap-2 p-0" aria-label="Картки групи">
                    {group.cards.map((card) => {
                        // A card with its own colour keeps it; the rest follow the
                        // draft, so the shades of every revision move while the
                        // picker is dragged, before anything is saved.
                        const follows =
                            card.color?.bg === effectiveColor(group.color, null, card.revision)?.bg;
                        const shown =
                            follows && HEX.test(color)
                                ? effectiveColor(color, null, card.revision)
                                : card.color;
                        return (
                            <li key={card.id} className={card.is_active ? '' : 'opacity-60'}>
                                <BatteryName
                                    name={card.name}
                                    color={shown}
                                    variant="pill"
                                    className="text-sm"
                                />
                            </li>
                        );
                    })}
                </ul>
            )}
        </li>
    );
}

/**
 * «Кольори» — the colour groups batteries are drawn in on every picker («Ж-8»).
 *
 * The owner, 29.10.2026: at the assembly table and everywhere a battery is
 * picked, Samsung is green and EVE grey, and two revisions of one model are
 * told apart. A group is a name and a colour; each card joins one in its own
 * editor («Колір на виборі»), and revision 02, 03, 04 of a model are drawn one
 * shade deeper each. Deleting a group leaves its cards neutral, never deletes
 * a card, and the confirmation says how many cards that is.
 */
export default function ColorsPanel({ canManage }: ColorsPanelProps) {
    const toast = useToast();
    const queryClient = useQueryClient();
    const [newName, setNewName] = useState('');
    const [newColor, setNewColor] = useState(NEW_GROUP_COLOR);

    const groups = useQuery({
        queryKey: directorKeys.batteryColors(),
        queryFn: () => batteryColorsApi.groups(),
    });

    const create = useMutation({
        mutationFn: () => batteryColorsApi.createGroup({ name: newName.trim(), color: newColor }),
        onSuccess: (group) => {
            toast.success(`Групу «${group.name}» додано: ${group.color}`);
            setNewName('');
            setNewColor(NEW_GROUP_COLOR);
            refreshBatteryColors(queryClient);
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const canCreate = newName.trim() !== '' && HEX.test(newColor);

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Palette size={16} aria-hidden="true" />
                        Кольори батарей
                    </span>
                }
                subtitle="Цим кольором батарея позначена всюди, де її вибирають: на столі збирання, у книзі бригадира, у замовленнях. Ревізії 02, 03, 04 однієї моделі — на відтінок темніші."
            />

            {canManage && (
                <form
                    className="mb-4 flex flex-wrap items-end gap-3"
                    onSubmit={(e) => {
                        e.preventDefault();
                        if (canCreate) create.mutate();
                    }}
                >
                    <Input
                        label="Нова група"
                        inputSize="sm"
                        value={newName}
                        maxLength={40}
                        placeholder="Наприклад, Molicel"
                        onChange={(e) => setNewName(e.target.value)}
                        className="w-48"
                    />
                    <ColorInput
                        value={newColor}
                        onChange={setNewColor}
                        disabled={false}
                        label="Колір нової групи"
                    />
                    <Button
                        type="submit"
                        size="sm"
                        disabled={!canCreate}
                        isLoading={create.isPending}
                    >
                        <Plus size={16} aria-hidden="true" />
                        Додати групу
                    </Button>
                </form>
            )}

            {groups.isPending ? (
                <div className="py-4 text-center text-sm font-semibold text-ink-subtle">
                    Завантаження…
                </div>
            ) : groups.isError ? (
                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                    {groups.error.message}
                </p>
            ) : groups.data.length === 0 ? (
                <EmptyState
                    title="Колірних груп ще немає"
                    description="Поки груп немає, усі батареї на екранах вибору без кольору."
                />
            ) : (
                <ul className="m-0 list-none rounded-md border border-line p-0">
                    {groups.data.map((group) => (
                        // Keyed by the saved values too: a save or another
                        // person's edit re-seeds the row's drafts from the server.
                        <GroupRow
                            key={`${group.id}-${group.name}-${group.color}`}
                            group={group}
                            canManage={canManage}
                        />
                    ))}
                </ul>
            )}
        </Card>
    );
}
