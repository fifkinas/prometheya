import { useState, type SyntheticEvent } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import {
    productionApi,
    StationKindSchema,
    type CreatedTable,
    type HallZoneOffer,
    type StationKind,
} from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Input, Select, type SelectOption } from '@/components/ui';
import { STATION_KIND_LABELS } from '@/features/production/stageLabels';
import { stationErrorText } from '@/features/stations/stationErrors';

import { CODE_RULE, LETTER_WORDS } from './hallCodes';

const KIND_OPTIONS: SelectOption[] = [
    { value: '', label: 'Без етапу' },
    ...StationKindSchema.options.map((kind) => ({ value: kind, label: STATION_KIND_LABELS[kind] })),
];

const kindOf = (value: string): StationKind | null => {
    const parsed = StationKindSchema.safeParse(value);
    return parsed.success ? parsed.data : null;
};

/** The server's `hall_codes.default_label`: «Пайка 1_3» for `s1_3` in a zone `s`. */
function nameFor(letter: string | null, code: string): string {
    const words = letter ? LETTER_WORDS[letter] : undefined;
    if (words && letter && code.startsWith(letter) && code.length > letter.length) {
        return `${words} ${code.slice(letter.length)}`;
    }
    return code;
}

/**
 * The one quick form a new table is made with («Я-21» D6, «Я-20» D4): the
 * zone, the code the zone suggests, the name and the stage it starts with.
 * Picking another zone refills all three; a name nobody typed follows the code.
 *
 * The form only makes the table. What happens next is the caller's: the
 * picker puts the device on it, «Столи» opens nothing more. The server
 * answers with the row, its place on the scheme and a sentence when the zone
 * was full — `onCreated` gets all of it.
 */
export default function QuickTableForm({
    zones,
    submitLabel,
    onCreated,
    onCancel,
}: {
    zones: readonly HallZoneOffer[];
    submitLabel: string;
    onCreated: (made: CreatedTable) => void | Promise<void>;
    onCancel: () => void;
}) {
    const queryClient = useQueryClient();
    const first = zones[0];
    const [zoneId, setZoneId] = useState(first?.id ?? '');
    const [code, setCode] = useState(first?.suggested_code ?? '');
    const [label, setLabel] = useState(first?.suggested_label ?? '');
    const [named, setNamed] = useState(false);
    const [kind, setKind] = useState<string>(first?.stage ?? '');
    const [failure, setFailure] = useState<string | null>(null);
    const zone = zones.find((z) => z.id === zoneId);

    const create = useMutation({
        mutationFn: () =>
            productionApi.createWorkplace({
                ...(zone ? { zone_item_id: zone.id } : {}),
                code: code.trim().toLowerCase(),
                label_uk: label.trim(),
                station_kind: kindOf(kind),
            }),
        onMutate: () => setFailure(null),
        onSuccess: async (made) => {
            await queryClient.invalidateQueries({ queryKey: productionKeys.all });
            await onCreated(made);
        },
        onError: (error) => setFailure(stationErrorText(error)),
    });

    const pickZone = (id: string) => {
        setZoneId(id);
        const next = zones.find((z) => z.id === id);
        if (!next) return;
        setCode(next.suggested_code ?? '');
        setLabel(next.suggested_label ?? '');
        setNamed(false);
        setKind(next.stage ?? '');
    };

    const typeCode = (value: string) => {
        setCode(value);
        if (!named) setLabel(nameFor(zone?.letter ?? null, value.trim().toLowerCase()));
    };

    const submit = (event: SyntheticEvent) => {
        event.preventDefault();
        create.mutate();
    };

    const zoneOptions: SelectOption[] = zones.map((z) => ({
        value: z.id,
        label: z.label || 'Зона без назви',
    }));

    return (
        <form onSubmit={submit} className="flex flex-col gap-3 rounded-md border border-line p-3">
            {zones.length > 0 ? (
                <Select
                    label="Зона"
                    selectSize="sm"
                    options={zoneOptions}
                    value={zoneId}
                    onChange={(event) => pickZone(event.target.value)}
                />
            ) : (
                <p className="m-0 text-sm text-ink-muted">
                    На схемі залу ще немає зон — стіл буде створено поза схемою.
                </p>
            )}
            <Input
                label="Код столу"
                inputSize="sm"
                hint={CODE_RULE}
                autoComplete="off"
                value={code}
                onChange={(event) => typeCode(event.target.value)}
            />
            <Input
                label="Назва"
                inputSize="sm"
                autoComplete="off"
                value={label}
                onChange={(event) => {
                    setLabel(event.target.value);
                    setNamed(true);
                }}
            />
            <Select
                label="Етап"
                selectSize="sm"
                options={KIND_OPTIONS}
                value={kind}
                onChange={(event) => setKind(event.target.value)}
            />
            {failure && (
                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                    {failure}
                </p>
            )}
            <div className="flex flex-wrap gap-2">
                <Button
                    type="submit"
                    size="sm"
                    variant="primary"
                    isLoading={create.isPending}
                    disabled={code.trim() === '' || label.trim() === ''}
                >
                    {submitLabel}
                </Button>
                <Button type="button" size="sm" variant="ghost" onClick={onCancel}>
                    Скасувати
                </Button>
            </div>
        </form>
    );
}
