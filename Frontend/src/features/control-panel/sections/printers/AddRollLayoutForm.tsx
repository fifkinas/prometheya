import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import { ApiError } from '@/api/client';
import { labelLayoutsApi, type LayoutRoll, type PlantRoll } from '@/api/labelLayouts.api';
import { staffKeys } from '@/api/queryKeys';
import { Button, Input, Select } from '@/components/ui';

/**
 * «Додати макет для іншого рулону» («П-9b»): the owner wants a layout made
 * ahead, so that a printer connected later finds it already there.
 *
 * Inline under the list, never a dialog — the «Додати ПК» pattern. The roll is
 * picked from the ones the plant's cards hold, named by their machines,
 * because the common case is «like the batteries roll» and a size typed by
 * hand is where 65 × 25 comes from; «Інший розмір» is the way out for a roll
 * nobody has yet. Nothing is written by opening: the layouts are keyed by
 * roll, so a card that later takes it prints the saved layout from its first
 * label, and a roll opened and left without a save leaves no row.
 *
 * The editor opens only on an answer: a roll the kind cannot be laid out on at
 * all (a unit label on 20 × 10) comes back as the server's sentence under the
 * fields, and the list stays where it is.
 */

const OTHER = 'other';
const ROLL_MIN_MM = 10;
const ROLL_MAX_MM = 300;

const rollValue = (roll: LayoutRoll) => `${roll.w}x${roll.h}`;

const wholeMm = (text: string): number | null => {
    if (!/^\d+$/.test(text.trim())) return null;
    const value = Number(text.trim());
    return value >= ROLL_MIN_MM && value <= ROLL_MAX_MM ? value : null;
};

export default function AddRollLayoutForm({
    kinds,
    rolls,
    onOpen,
}: {
    kinds: { kind: string; label_uk: string }[];
    rolls: PlantRoll[];
    onOpen: (kind: string, roll: LayoutRoll) => void;
}) {
    const queryClient = useQueryClient();
    const [kind, setKind] = useState(kinds[0]?.kind ?? '');
    const [choice, setChoice] = useState(rolls[0] ? rollValue(rolls[0]) : OTHER);
    const [width, setWidth] = useState('');
    const [height, setHeight] = useState('');
    const [error, setError] = useState<string | undefined>(undefined);

    const open = useMutation({
        // The editor reads the same key, so the answer that cleared the roll
        // is the one it draws from.
        mutationFn: ({ roll }: { roll: LayoutRoll; typed: boolean }) =>
            queryClient.fetchQuery({
                queryKey: staffKeys.labelLayout(kind, roll.w, roll.h),
                queryFn: () => labelLayoutsApi.detail(kind, roll),
            }),
        onSuccess: (detail) => onOpen(detail.kind, detail.roll),
        onError: (caught: Error, { typed }) => {
            const sentence = caught.message || 'Не вдалося відкрити макет для цього рулону';
            // The server's refusal sends the person to the printer card; a size
            // typed here has no card, so the repair is the size itself.
            setError(
                typed && caught instanceof ApiError && caught.status === 422
                    ? `${sentence} Оберіть більший розмір.`
                    : sentence,
            );
        },
    });

    const chosenRoll = (): LayoutRoll | null => {
        if (choice !== OTHER) {
            const picked = rolls.find((roll) => rollValue(roll) === choice);
            return picked ? { w: picked.w, h: picked.h } : null;
        }
        const w = wholeMm(width);
        const h = wholeMm(height);
        return w !== null && h !== null ? { w, h } : null;
    };

    const clear = () => setError(undefined);

    return (
        <form
            className="mt-4 flex flex-col gap-3 rounded-md border border-line p-3"
            onSubmit={(e) => {
                e.preventDefault();
                const roll = chosenRoll();
                if (!roll) {
                    setError(
                        `Ширина й висота рулону - цілі міліметри від ${ROLL_MIN_MM} до ${ROLL_MAX_MM}.`,
                    );
                    return;
                }
                open.mutate({ roll, typed: choice === OTHER });
            }}
        >
            <h4 className="text-sm font-semibold text-ink">Додати макет для іншого рулону</h4>
            <p className="text-xs text-ink-muted">
                Макет можна зробити заздалегідь, до того як рулон з'явиться на принтері: принтер,
                якому потім виставлять цей розмір, друкуватиме збережений макет із першої наклейки.
            </p>
            <div className="flex flex-wrap items-end gap-2">
                <div className="min-w-0 flex-1 basis-48">
                    <Select
                        label="Наклейка"
                        selectSize="sm"
                        value={kind}
                        options={kinds.map((item) => ({ value: item.kind, label: item.label_uk }))}
                        onChange={(e) => {
                            setKind(e.target.value);
                            clear();
                        }}
                    />
                </div>
                <div className="min-w-0 flex-[2] basis-64">
                    <Select
                        label="Рулон"
                        selectSize="sm"
                        value={choice}
                        options={[
                            ...rolls.map((roll) => ({
                                value: rollValue(roll),
                                label: `${roll.w} × ${roll.h} - ${roll.printers
                                    .map((printer) => printer.label_uk)
                                    .join(', ')}`,
                            })),
                            { value: OTHER, label: 'Інший розмір' },
                        ]}
                        onChange={(e) => {
                            setChoice(e.target.value);
                            clear();
                        }}
                    />
                </div>
            </div>
            {choice === OTHER && (
                <div className="grid grid-cols-2 gap-2 sm:max-w-xs">
                    <div className="min-w-0">
                        <Input
                            label="Ширина, мм"
                            inputSize="sm"
                            inputMode="numeric"
                            value={width}
                            onChange={(e) => {
                                setWidth(e.target.value);
                                clear();
                            }}
                        />
                    </div>
                    <div className="min-w-0">
                        <Input
                            label="Висота, мм"
                            inputSize="sm"
                            inputMode="numeric"
                            value={height}
                            onChange={(e) => {
                                setHeight(e.target.value);
                                clear();
                            }}
                        />
                    </div>
                </div>
            )}
            {error && (
                <p role="alert" className="text-sm text-danger">
                    {error}
                </p>
            )}
            <Button
                type="submit"
                variant="outline"
                size="sm"
                className="self-start"
                isLoading={open.isPending}
                disabled={!kind}
            >
                Відкрити редактор
            </Button>
        </form>
    );
}
