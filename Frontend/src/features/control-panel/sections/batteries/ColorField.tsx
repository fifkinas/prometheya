import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { batteryColorsApi } from '@/api/batteryColors.api';
import type { BatteryConfig } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import BatteryName from '@/components/BatteryName';
import { Button, Input, useToast } from '@/components/ui';
import { HEX, effectiveColor } from '@/lib/batteryColor';
import { refreshBatteryColors } from '@/features/control-panel/sections/batteries/colorRefresh';

interface ColorFieldProps {
    card: BatteryConfig;
    /** manage_system — the right the colour write asks for, as the card's own save does. */
    canManage: boolean;
    onChanged?: () => void;
}

/**
 * «Колір на виборі» inside the battery card («Ж-8»).
 *
 * Its own write (`PATCH …/battery-colors/cards/{id}`) rather than a field of
 * the card's «Зберегти»: a colour is reversible and drawn at once on every
 * picker, so choosing a group saves it, and the card's own form does not
 * have to know the field exists. The pill on top is the battery as a picker
 * draws it, recomputed from the draft before the server answers.
 */
export default function ColorField({ card, canManage, onChanged }: ColorFieldProps) {
    const toast = useToast();
    const queryClient = useQueryClient();
    const groupId = card.color_group?.id ?? null;
    const [own, setOwn] = useState(card.color_override ?? '');

    const groups = useQuery({
        queryKey: directorKeys.batteryColors(),
        queryFn: () => batteryColorsApi.groups(),
    });

    const write = useMutation({
        mutationFn: (body: { color_group_id: number | null; color_override: string | null }) =>
            batteryColorsApi.setCardColor(card.id, body),
        onSuccess: (saved) => {
            setOwn(saved.color_override ?? '');
            toast.success(
                saved.color_override
                    ? `«${card.name}»: свій колір ${saved.color_override}`
                    : saved.color_group
                      ? `«${card.name}»: група «${saved.color_group.name}»`
                      : `«${card.name}»: без кольору`,
            );
            refreshBatteryColors(queryClient);
            onChanged?.();
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const ownDraft = own.trim().toLowerCase();
    const ownValid = ownDraft === '' || HEX.test(ownDraft);
    const groupColor = groups.data?.find((group) => group.id === groupId)?.color ?? null;
    const preview = effectiveColor(
        groupColor,
        ownValid && ownDraft !== '' ? ownDraft : null,
        card.revision,
    );
    const savedOwn = card.color_override ?? null;

    const options = [
        { id: null as number | null, name: 'Без групи', color: null as string | null },
        ...(groups.data ?? []).map((group) => ({
            id: group.id,
            name: group.name,
            color: group.color,
        })),
    ];

    return (
        <section className="flex min-w-0 flex-col gap-3" aria-label="Колір на виборі">
            <div className="flex flex-wrap items-center gap-2">
                <span className="overline">Колір на виборі</span>
                <BatteryName name={card.name} color={preview} variant="pill" />
            </div>

            {groups.isError ? (
                <p role="alert" className="m-0 text-sm text-danger">
                    {groups.error.message}
                </p>
            ) : (
                <div
                    role="radiogroup"
                    aria-label="Колірна група"
                    className="flex max-h-48 flex-col overflow-y-auto rounded-md border border-line"
                >
                    {options.map((option) => (
                        <button
                            key={option.id ?? 'none'}
                            type="button"
                            role="radio"
                            aria-checked={groupId === option.id}
                            disabled={!canManage || write.isPending}
                            onClick={() =>
                                write.mutate({
                                    color_group_id: option.id,
                                    color_override: savedOwn,
                                })
                            }
                            className={`flex min-h-[40px] items-center border-b border-line px-3 text-left text-sm last:border-b-0 disabled:cursor-not-allowed ${
                                groupId === option.id
                                    ? 'bg-surface-hover font-semibold text-ink'
                                    : 'text-ink hover:bg-surface-hover'
                            }`}
                        >
                            <BatteryName
                                name={option.name}
                                color={option.color ? effectiveColor(option.color, null, 1) : null}
                            />
                        </button>
                    ))}
                </div>
            )}

            <div className="flex flex-wrap items-end gap-2">
                <input
                    type="color"
                    aria-label="Свій колір: вибрати на палітрі"
                    value={HEX.test(ownDraft) ? ownDraft : '#000000'}
                    disabled={!canManage}
                    onChange={(e) => setOwn(e.target.value)}
                    className="h-9 w-11 shrink-0 cursor-pointer rounded-md border border-line bg-canvas p-0.5 disabled:cursor-not-allowed"
                />
                <Input
                    label="Свій колір"
                    inputSize="sm"
                    value={own}
                    maxLength={7}
                    placeholder="#rrggbb"
                    disabled={!canManage}
                    onChange={(e) => setOwn(e.target.value)}
                    error={ownValid ? undefined : 'Свій колір задається як #rrggbb'}
                    className="w-32 font-mono"
                />
                {canManage && ownDraft !== '' && ownDraft !== (savedOwn ?? '') && (
                    <Button
                        size="sm"
                        variant="primary"
                        disabled={!ownValid}
                        isLoading={write.isPending}
                        onClick={() =>
                            write.mutate({ color_group_id: groupId, color_override: ownDraft })
                        }
                    >
                        Зберегти свій колір
                    </Button>
                )}
                {canManage && savedOwn !== null && (
                    <Button
                        size="sm"
                        variant="ghost"
                        isLoading={write.isPending}
                        onClick={() =>
                            write.mutate({ color_group_id: groupId, color_override: null })
                        }
                    >
                        Прибрати свій колір
                    </Button>
                )}
            </div>
        </section>
    );
}
