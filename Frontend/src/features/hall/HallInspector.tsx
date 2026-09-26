import { useState } from 'react';
import { ArrowDownToLine, ArrowUpToLine, QrCode, Trash2 } from 'lucide-react';

import {
    productionApi,
    StationKindSchema,
    type HallItem,
    type StationKind,
    type WorkplaceWithBinding,
} from '@/api/production.api';
import { Badge, Button, Input, Select, type SelectOption } from '@/components/ui';
import { STATION_KIND_LABELS, stationKindLabel } from '@/features/production/stageLabels';
import { kyivClock } from '@/features/control-panel/sections/production/kyivClock';
import { CODE_RULE, codeIsValid } from './hallCodes';

const KIND_OPTIONS: SelectOption[] = [
    { value: '', label: 'Без етапу' },
    ...StationKindSchema.options.map((kind) => ({ value: kind, label: STATION_KIND_LABELS[kind] })),
];

const KIND_WORDS: Record<HallItem['kind'], string> = {
    zone: 'Ділянка',
    workplace: 'Стіл',
    feeder: 'Фідер',
    rack: 'Стелаж',
    wall: 'Стіна',
    door: 'Двері',
    text: 'Напис',
};

interface HallInspectorProps {
    item: HallItem | null;
    table: WorkplaceWithBinding | undefined;
    /** The plan is being arranged: fields are editable and the item can leave the plan. */
    editing: boolean;
    canManage: boolean;
    onPatch: (item: HallItem) => void;
    onRemove: (id: string) => void;
    onRestack: (id: string, where: 'front' | 'back') => void;
    onCreateTable: (item: HallItem) => void;
    creating: boolean;
    onToggleActive: (table: WorkplaceWithBinding) => void;
    toggling: boolean;
}

/**
 * What the selected thing is, and what can be done to it from here.
 *
 * A table that stands in the hall is the `workplaces` row: its sticker and its
 * on/off switch act on the row at once, the way «Столи» does, and need no
 * «Зберегти схему». Everything else here edits the drawing and waits for it.
 */
export default function HallInspector(props: HallInspectorProps) {
    const { item, editing } = props;
    if (!item) {
        return (
            <div className="flex flex-col gap-3 text-sm text-ink-muted">
                {editing ? (
                    <p>
                        Клацніть на порожньому місці — «Додати» поставить туди новий елемент.
                        Тягніть елемент, щоб пересунути, а квадрат у куті — щоб змінити розмір.
                        Стрілки пересувають вибране на пів клітинки, з Shift — на клітинку.
                    </p>
                ) : (
                    <p>
                        Клацніть на столі, щоб побачити, хто за ним працює і що з ним можна зробити.
                    </p>
                )}
                <Legend />
            </div>
        );
    }

    return (
        <div className="flex flex-col gap-4">
            <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium uppercase tracking-wide text-ink-muted">
                    {KIND_WORDS[item.kind]}
                </span>
                {editing && (
                    <div className="flex gap-1">
                        <Button
                            size="sm"
                            variant="ghost"
                            aria-label="На передній план"
                            title="На передній план"
                            onClick={() => props.onRestack(item.id, 'front')}
                        >
                            <ArrowUpToLine size={16} aria-hidden="true" />
                        </Button>
                        <Button
                            size="sm"
                            variant="ghost"
                            aria-label="На задній план"
                            title="На задній план"
                            onClick={() => props.onRestack(item.id, 'back')}
                        >
                            <ArrowDownToLine size={16} aria-hidden="true" />
                        </Button>
                    </div>
                )}
            </div>

            {item.kind === 'workplace' ? (
                <TableSection {...props} item={item} />
            ) : (
                <DrawnSection {...props} item={item} />
            )}

            {editing && (
                <Button
                    variant="outline"
                    size="sm"
                    onClick={() => props.onRemove(item.id)}
                    className="self-start"
                >
                    <Trash2 size={16} aria-hidden="true" />
                    Прибрати зі схеми
                </Button>
            )}
            {editing &&
                item.kind === 'workplace' &&
                typeof item.payload.workplace_id === 'number' && (
                    <p className="text-xs text-ink-muted">
                        Стіл лишається в списку столів — його можна повернути на схему з «Столи поза
                        схемою».
                    </p>
                )}
        </div>
    );
}

function DrawnSection({ item, editing, onPatch }: HallInspectorProps & { item: HallItem }) {
    const p = item.payload;
    if (!editing) {
        const words = item.kind === 'text' ? p.text : p.label;
        return <p className="text-base font-semibold text-ink">{words ?? KIND_WORDS[item.kind]}</p>;
    }
    if (item.kind === 'text') {
        return (
            <Input
                label="Текст напису"
                value={p.text ?? ''}
                maxLength={300}
                onChange={(e) => onPatch({ ...item, payload: { ...p, text: e.target.value } })}
            />
        );
    }
    return (
        <div className="flex flex-col gap-3">
            <Input
                label="Назва"
                value={p.label ?? ''}
                maxLength={60}
                onChange={(e) => onPatch({ ...item, payload: { ...p, label: e.target.value } })}
            />
            {item.kind === 'zone' && (
                <Input
                    label="Літера ділянки"
                    hint="Початок коду нових столів ділянки: s — пайка, w — зварка, a — збирання, p — упаковка."
                    value={p.letter ?? ''}
                    maxLength={3}
                    onChange={(e) => {
                        const letter = e.target.value.toLowerCase().replace(/[^a-z]/g, '');
                        onPatch({ ...item, payload: { ...p, letter: letter || null } });
                    }}
                />
            )}
        </div>
    );
}

function TableSection({
    item,
    table,
    editing,
    canManage,
    onPatch,
    onCreateTable,
    creating,
    onToggleActive,
    toggling,
}: HallInspectorProps & { item: HallItem }) {
    const p = item.payload;
    const [touched, setTouched] = useState(false);

    if (typeof p.workplace_id === 'number') {
        if (!table) {
            return (
                <p role="alert" className="text-sm text-danger">
                    Стола №{p.workplace_id} немає в списку столів. Приберіть його зі схеми й
                    збережіть.
                </p>
            );
        }
        const person = table.binding;
        return (
            <div className="flex flex-col gap-3">
                <div>
                    <p className="text-base font-semibold text-ink">{table.label_uk}</p>
                    <p className="font-mono text-sm text-ink-muted">{table.code}</p>
                </div>
                <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
                    <dt className="text-ink-muted">Етап</dt>
                    <dd className="text-ink">
                        {stationKindLabel(table.station_kind) ?? 'без етапу'}
                    </dd>
                    <dt className="text-ink-muted">Стан</dt>
                    <dd>
                        {!table.is_active ? (
                            <Badge tone="neutral">Вимкнений</Badge>
                        ) : person ? (
                            <span className="text-ink">
                                {person.full_name}, з {kyivClock(person.bound_at)}
                            </span>
                        ) : (
                            <span className="text-ink">Вільний</span>
                        )}
                    </dd>
                    {table.printer_label && (
                        <>
                            <dt className="text-ink-muted">Принтер</dt>
                            <dd className="text-ink">{table.printer_label}</dd>
                        </>
                    )}
                </dl>
                {canManage && (
                    <div className="flex flex-wrap gap-2">
                        <Button
                            size="sm"
                            variant="secondary"
                            onClick={() => onToggleActive(table)}
                            disabled={toggling}
                        >
                            {table.is_active ? 'Вимкнути стіл' : 'Увімкнути стіл'}
                        </Button>
                        <a
                            href={productionApi.workplaceQrUrl(table.id)}
                            target="_blank"
                            rel="noopener"
                            className="inline-flex min-h-11 items-center gap-2 rounded-md border border-line px-3 text-sm text-ink hover:bg-surface-hover md:min-h-9"
                        >
                            <QrCode size={16} aria-hidden="true" />
                            Наклейка стола
                        </a>
                    </div>
                )}
                {canManage && !table.is_active && (
                    <p className="text-xs text-ink-muted">
                        Вимкнений стіл не приймає сканувань і не друкується на аркуші QR-кодів.
                    </p>
                )}
            </div>
        );
    }

    // A table still on paper.
    const code = p.planned_code ?? '';
    const codeError = touched && !codeIsValid(code) ? CODE_RULE : undefined;
    if (!editing) {
        return (
            <div className="flex flex-col gap-1">
                <p className="text-base font-semibold text-ink">{p.label_uk ?? code}</p>
                <p className="text-sm text-ink-muted">
                    Ще не створено: код <span className="font-mono">{code}</span>. Стіл з’явиться у
                    списку столів, коли його створять тут у режимі редагування.
                </p>
            </div>
        );
    }
    const kindValue = p.station_kind ?? '';
    return (
        <div className="flex flex-col gap-3">
            <Input
                label="Код стола"
                hint="Надрукується на наклейці й більше не зміниться."
                value={code}
                maxLength={16}
                error={codeError}
                onChange={(e) => {
                    setTouched(true);
                    onPatch({
                        ...item,
                        payload: { ...p, planned_code: e.target.value.trim().toLowerCase() },
                    });
                }}
            />
            <Input
                label="Назва"
                value={p.label_uk ?? ''}
                maxLength={60}
                onChange={(e) => onPatch({ ...item, payload: { ...p, label_uk: e.target.value } })}
            />
            <Select
                label="Етап"
                options={KIND_OPTIONS}
                value={kindValue}
                onChange={(e) => {
                    const parsed = StationKindSchema.safeParse(e.target.value);
                    const kind: StationKind | null = parsed.success ? parsed.data : null;
                    onPatch({ ...item, payload: { ...p, station_kind: kind } });
                }}
            />
            {canManage && (
                <Button
                    size="sm"
                    onClick={() => {
                        setTouched(true);
                        if (codeIsValid(code)) onCreateTable(item);
                    }}
                    disabled={creating}
                    className="self-start"
                >
                    Створити стіл
                </Button>
            )}
            <p className="text-xs text-ink-muted">
                Створений стіл одразу приймає сканування, як доданий на «Столи».
            </p>
        </div>
    );
}

/** What the colours on the plan mean. */
function Legend() {
    const rows: { swatch: string; words: string }[] = [
        { swatch: 'bg-accent', words: 'За столом хтось працює' },
        { swatch: 'bg-surface border border-ink-muted', words: 'Стіл вільний' },
        { swatch: 'bg-surface-hover border border-line-strong', words: 'Стіл вимкнений' },
        { swatch: 'border border-dashed border-ink-subtle', words: 'Стіл ще не створено' },
        { swatch: 'bg-warning/15 border border-warning', words: 'Фідер' },
    ];
    return (
        <ul className="flex flex-col gap-1.5" aria-label="Позначення">
            {rows.map((row) => (
                <li key={row.words} className="flex items-center gap-2">
                    <span
                        className={`inline-block h-4 w-4 rounded-sm ${row.swatch}`}
                        aria-hidden="true"
                    />
                    <span>{row.words}</span>
                </li>
            ))}
        </ul>
    );
}
