import { useId, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowDownToLine, ArrowUpToLine, IdCard, QrCode, Trash2 } from 'lucide-react';

import type { StaffMember } from '@/api/admin.api';
import type { BoardTable, BoardTables, LiveSeat, PersonnelItem } from '@/api/personnel.api';
import {
    FixtureKindSchema,
    productionApi,
    StationKindSchema,
    WallMaterialSchema,
    WallThicknessSchema,
    type HallItem,
    type StationKind,
} from '@/api/production.api';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import { Avatar, Badge, Button, Input, Select, type SelectOption } from '@/components/ui';
import { shortenName } from '@/features/control-panel/sections/director.utils';
import { kyivClock } from '@/features/control-panel/sections/production/kyivClock';
import {
    CODE_RULE,
    codeIsValid,
    FIXTURE_WORDS,
    MATERIAL_WORDS,
    rotateItem,
    THICKNESS_WORDS,
    tintVar,
    ZONE_TINTS,
} from '@/features/hall/hallCodes';
import { STATION_KIND_LABELS, stationKindLabel } from '@/features/production/stageLabels';
import {
    addColumn,
    addRow,
    canAddColumn,
    canAddRow,
    canRemoveColumn,
    canRemoveRow,
    LABEL_MAX,
    PEOPLE_MAX,
    removeColumn,
    removeRow,
    setCell,
    CELL_MAX,
    TABLE_CAPS,
    TEXT_MAX,
    WORKPLACE_NOTE_MAX,
} from './personnelCodes';

const KIND_WORDS: Record<PersonnelItem['kind'], string> = {
    person: 'Людина',
    text: 'Текст',
    table: 'Таблиця',
    frame: 'Рамка',
    workplace: 'Стіл',
};

const TEXTAREA =
    'w-full resize-y rounded-md border border-line bg-surface-raised/50 px-4 py-3 text-base text-ink outline-none transition-colors focus:border-accent';

const CARD_LINK =
    'inline-flex min-h-11 items-center gap-2 self-start rounded-md border border-line px-4 text-sm font-semibold text-ink hover:bg-surface-hover md:min-h-9';

interface BoardInspectorProps {
    /** «Люди» («Я-2»): the plan's own items. */
    mode?: 'people';
    item: PersonnelItem;
    /** The worker behind a person card, when the roster has him. */
    member: StaffMember | undefined;
    /** False while the roster is still loading or failed: «not in the list» cannot be said yet. */
    rosterLoaded: boolean;
    postLabel: (code: string) => string;
    onPatch: (item: PersonnelItem) => void;
    onRemove: (id: string) => void;
    onRestack: (id: string, where: 'front' | 'back') => void;
    onDone: () => void;
    /**
     * «Відкрити картку» inside the control panel («И-6e»): the panel opens
     * «Люди» with this person itself. Absent on the board's own page, where
     * the button is a link back through `?worker=`.
     */
    onOpenCard?: (workerId: number) => void;
    /** «И-6d»: the tables and posts a table card names, once read. */
    tables?: BoardTables | undefined;
    /** The people a table card may name, in the picker's order. */
    roster?: readonly StaffMember[];
    /** Which table card each person is planned at, so nobody is put on two. */
    seats?: ReadonlyMap<number, PersonnelItem>;
    /**
     * «Я-1»: the card's table stands on the scheme — it is the scheme's own
     * card, so «Прибрати» clears its rule instead of taking the table away.
     */
    pinned?: boolean;
    /** The scheme's stub, for a card of a table still on paper. */
    stub?: HallItem | undefined;
    /** Who sits at the table now (today's plan only). */
    live?: LiveSeat | undefined;
    /**
     * The scheme's zone the card stands in («Я» review, low b): when it names
     * posts, an empty card means «за зоною» and «Будь-хто» must be said.
     */
    zone?: { label: string; posts: readonly string[] } | undefined;
}

/** «Схема» («Я-2»): the hall's own items, as `/hall` edited them. */
interface SchemeInspectorProps {
    mode: 'scheme';
    item: HallItem;
    /** The row of a table that stands in the hall; undefined while loading or once deleted. */
    table: BoardTable | undefined;
    live?: LiveSeat | undefined;
    /** The posts a zone may name, in the directory's order. */
    posts: readonly { code: string; label_uk: string }[];
    onPatch: (item: HallItem) => void;
    onRemove: (id: string) => void;
    onRestack: (id: string, where: 'front' | 'back') => void;
    onDone: () => void;
    onCreateTable: (item: HallItem) => void;
    creating: boolean;
    onToggleActive: (table: BoardTable) => void;
    toggling: boolean;
}

type PersonnelInspectorProps = BoardInspectorProps | SchemeInspectorProps;

/**
 * The selected thing on the board and what can be done to it («И-6»).
 *
 * Words and cells are edited here and never on the canvas: on a phone a tap
 * on a card has to be a selection and a drag a move, and a field inside the
 * card would take both.
 *
 * One inspector for both modes («Я-2»): in «Схема» it is the hall's — a zone,
 * a table, the furniture and the walls, moved here from the hall's own page —
 * and in «Люди» the plan's.
 */
export default function PersonnelInspector(props: PersonnelInspectorProps) {
    if (props.mode === 'scheme') return <SchemeInspector {...props} />;
    return <BoardInspector {...props} />;
}

function BoardInspector(props: BoardInspectorProps) {
    const { item, onRestack, onRemove, onDone, pinned = false } = props;
    return (
        <div className="flex flex-col gap-4">
            <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium uppercase tracking-wide text-ink-muted">
                    {KIND_WORDS[item.kind]}
                </span>
                <div className="flex gap-1">
                    <Button
                        size="sm"
                        variant="ghost"
                        aria-label="На передній план"
                        title="На передній план"
                        onClick={() => onRestack(item.id, 'front')}
                    >
                        <ArrowUpToLine size={16} aria-hidden="true" />
                    </Button>
                    <Button
                        size="sm"
                        variant="ghost"
                        aria-label="На задній план"
                        title="На задній план"
                        onClick={() => onRestack(item.id, 'back')}
                    >
                        <ArrowDownToLine size={16} aria-hidden="true" />
                    </Button>
                    <Button size="sm" variant="secondary" onClick={onDone}>
                        Готово
                    </Button>
                </div>
            </div>

            {item.kind === 'person' && <PersonSection {...props} />}
            {item.kind === 'text' && <TextSection {...props} />}
            {item.kind === 'table' && <TableSection {...props} />}
            {item.kind === 'frame' && <FrameSection {...props} />}
            {item.kind === 'workplace' && <WorkplaceSection key={item.id} {...props} />}

            <Button
                variant="outline"
                size="sm"
                onClick={() => onRemove(item.id)}
                className="self-start"
            >
                <Trash2 size={16} aria-hidden="true" />
                {pinned ? 'Очистити стіл' : 'Прибрати з дошки'}
            </Button>
            {pinned && (
                <p className="m-0 text-xs text-ink-muted">
                    Стіл лишається на схемі залу: зникнуть лише люди, посади й примітка цього плану.
                </p>
            )}
        </div>
    );
}

function PersonSection({ item, member, rosterLoaded, postLabel, onOpenCard }: BoardInspectorProps) {
    const p = item.payload;
    if (!member) {
        const name = p.name_copy || 'Без імені';
        return (
            <div className="flex flex-col gap-2">
                <p className="m-0 text-base font-semibold text-ink">{name}</p>
                {p.post_copy && <p className="m-0 text-sm text-ink-muted">{p.post_copy}</p>}
                {rosterLoaded && (
                    <p className="m-0 text-sm text-ink-muted">
                        Немає в списку працівників: людину архівовано або видалено. Картка показує
                        ім&apos;я й посаду з останнього збереження дошки.
                    </p>
                )}
            </div>
        );
    }
    return (
        <div className="flex flex-col gap-3">
            <div className="flex items-center gap-3">
                <Avatar
                    name={member.full_name}
                    src={workerPhotoUrl(member.id, 'thumb', member.photo_version)}
                    size="md"
                />
                <div className="min-w-0">
                    <p className="m-0 text-base font-semibold text-ink">{member.full_name}</p>
                    <p className="m-0 text-sm text-ink-muted">{postLabel(member.specialization)}</p>
                    <p className="m-0 text-xs text-ink-subtle">№ {member.unique_code}</p>
                </div>
            </div>
            {/* The board saves itself before the page changes, and as its tab
                closes: leaving through either loses nothing. */}
            {onOpenCard ? (
                <button type="button" onClick={() => onOpenCard(member.id)} className={CARD_LINK}>
                    <IdCard size={16} aria-hidden="true" />
                    Відкрити картку
                </button>
            ) : (
                <Link to={`/control-panel?worker=${member.id}`} className={CARD_LINK}>
                    <IdCard size={16} aria-hidden="true" />
                    Відкрити картку
                </Link>
            )}
        </div>
    );
}

function TextSection({ item, onPatch }: BoardInspectorProps) {
    const id = useId();
    const text = item.payload.text ?? '';
    return (
        <div className="flex flex-col gap-2">
            <label htmlFor={id} className="pl-2 overline">
                Текст
            </label>
            <textarea
                id={id}
                value={text}
                maxLength={TEXT_MAX}
                rows={6}
                className={TEXTAREA}
                onChange={(e) =>
                    onPatch({ ...item, payload: { ...item.payload, text: e.target.value } })
                }
            />
            <p className="m-0 text-xs text-ink-muted">
                {text.length} з {TEXT_MAX} знаків. Порожні рядки між абзацами зберігаються.
            </p>
        </div>
    );
}

function TableSection({ item, onPatch }: BoardInspectorProps) {
    const rows = item.payload.rows ?? [['']];
    const put = (next: string[][]) =>
        onPatch({ ...item, payload: { ...item.payload, rows: next } });
    return (
        <div className="flex flex-col gap-3">
            <div className="overflow-x-auto">
                <table className="border-collapse">
                    <tbody>
                        {rows.map((cells, r) => (
                            <tr key={r}>
                                {cells.map((cell, c) => (
                                    <td key={c} className="p-0.5">
                                        <input
                                            value={cell}
                                            maxLength={CELL_MAX}
                                            aria-label={`Рядок ${r + 1}, стовпець ${c + 1}`}
                                            className="w-28 rounded-sm border border-line bg-surface-raised/50 px-2 py-1.5 text-sm text-ink outline-none focus:border-accent"
                                            onChange={(e) =>
                                                put(setCell(rows, r, c, e.target.value))
                                            }
                                        />
                                    </td>
                                ))}
                            </tr>
                        ))}
                    </tbody>
                </table>
            </div>
            <div className="flex flex-wrap gap-2">
                <Button
                    size="sm"
                    variant="outline"
                    disabled={!canAddRow(rows)}
                    onClick={() => put(addRow(rows))}
                >
                    Додати рядок
                </Button>
                <Button
                    size="sm"
                    variant="outline"
                    disabled={!canAddColumn(rows)}
                    onClick={() => put(addColumn(rows))}
                >
                    Додати стовпець
                </Button>
                <Button
                    size="sm"
                    variant="ghost"
                    disabled={!canRemoveRow(rows)}
                    onClick={() => put(removeRow(rows))}
                >
                    Прибрати останній рядок
                </Button>
                <Button
                    size="sm"
                    variant="ghost"
                    disabled={!canRemoveColumn(rows)}
                    onClick={() => put(removeColumn(rows))}
                >
                    Прибрати останній стовпець
                </Button>
            </div>
            <p className="m-0 text-xs text-ink-muted">{TABLE_CAPS}.</p>
        </div>
    );
}

function FrameSection({ item, onPatch }: BoardInspectorProps) {
    return (
        <Input
            label="Назва рамки"
            value={item.payload.label ?? ''}
            maxLength={LABEL_MAX}
            onChange={(e) =>
                onPatch({ ...item, payload: { ...item.payload, label: e.target.value } })
            }
        />
    );
}

type Who = 'zone' | 'anyone' | 'posts' | 'people';

/**
 * «Хто може сісти» for a table card («И-6d»): anybody, the posts ticked, or
 * up to three people by name. The same fields a drop of a person card sets,
 * in words. What is saved is the chosen list alone (the other empty), so a
 * card states one rule a person reads at a glance — exactly its chip. While
 * the inspector stays open, the list left behind is kept here, so switching
 * «Люди…» → «Посади…» → «Люди…» brings the people back instead of losing
 * them; somebody seated at another table meanwhile is not brought back.
 */
function WorkplaceSection({
    item,
    onPatch,
    tables,
    roster = [],
    seats,
    stub,
    live,
    zone,
    postLabel,
}: BoardInspectorProps) {
    const p = item.payload;
    const people = p.people ?? [];
    const posts = p.posts ?? [];
    const zonePosts = zone?.posts ?? [];
    const [who, setWho] = useState<Who>(
        people.length > 0
            ? 'people'
            : posts.length > 0
              ? 'posts'
              : p.open_to_all || zonePosts.length === 0
                ? 'anyone'
                : 'zone',
    );
    const table = tables?.tables.find((row) => row.id === p.workplace_id);
    const byId = new Map(roster.map((worker) => [worker.id, worker]));
    const put = (payload: Partial<PersonnelItem['payload']>) =>
        onPatch({ ...item, payload: { ...p, ...payload } });

    // The lists as last seen in their own mode; the chosen mode's is the card's.
    const [kept, setKept] = useState({ people, posts });

    const choose = (next: Who) => {
        if (next === who) return;
        const memory = {
            people: who === 'people' ? people : kept.people,
            posts: who === 'posts' ? posts : kept.posts,
        };
        setKept(memory);
        setWho(next);
        const nextPeople =
            next === 'people'
                ? memory.people.filter((id) => {
                      const seat = seats?.get(id);
                      return seat === undefined || seat.id === item.id;
                  })
                : [];
        const nextPosts = next === 'posts' ? memory.posts : [];
        // «Будь-хто» inside a zone that names posts is said on the card;
        // «За зоною» is the card saying nothing.
        const open = next === 'anyone' && zonePosts.length > 0;
        const same = (a: readonly unknown[], b: readonly unknown[]) =>
            a.length === b.length && a.every((value, index) => value === b[index]);
        if (
            !same(nextPeople, people) ||
            !same(nextPosts, posts) ||
            open !== Boolean(p.open_to_all)
        ) {
            const payload = { ...p, people: nextPeople, posts: nextPosts };
            if (open) payload.open_to_all = true;
            else delete payload.open_to_all;
            onPatch({ ...item, payload });
        }
    };
    const choices: readonly (readonly [Who, string])[] =
        zonePosts.length > 0
            ? [
                  [
                      'zone',
                      `За зоною «${zone?.label ?? ''}»: ${zonePosts.map(postLabel).join(', ')}`,
                  ],
                  ['anyone', 'Будь-хто (замість зони)'],
                  ['posts', 'Посади…'],
                  ['people', 'Люди…'],
              ]
            : WHO_CHOICES;

    const offered = roster
        .filter((worker) => !worker.is_external && !worker.is_hidden)
        .filter((worker) => !people.includes(worker.id))
        .map((worker) => {
            const seat = seats?.get(worker.id);
            const elsewhere = seat !== undefined && seat.id !== item.id;
            const at = elsewhere
                ? tables?.tables.find((row) => row.id === seat.payload.workplace_id)
                : undefined;
            const where = at?.label_uk ?? seat?.payload.planned_code ?? '…';
            return {
                value: worker.id,
                label: elsewhere
                    ? `${shortenName(worker.full_name)} — за столом «${where}»`
                    : shortenName(worker.full_name),
                disabled: elsewhere,
            };
        });

    return (
        <div className="flex flex-col gap-4">
            <div>
                {stub || p.planned_code ? (
                    <>
                        <p className="m-0 text-base font-semibold text-ink">
                            {stub?.payload.label_uk ?? p.planned_code}
                        </p>
                        <p className="m-0 font-mono text-xs text-ink-subtle">{p.planned_code}</p>
                        <p className="m-0 text-sm text-ink-muted">
                            Цього стола ще немає в книзі залу: план його пам&apos;ятає, а станції за
                            ним ще немає — правило запрацює, коли на схемі натиснуть «Створити
                            стіл».
                        </p>
                    </>
                ) : (
                    <>
                        <p className="m-0 text-base font-semibold text-ink">
                            {table?.label_uk ?? (tables ? 'Стола немає' : '…')}
                        </p>
                        {table && (
                            <p className="m-0 font-mono text-xs text-ink-subtle">{table.code}</p>
                        )}
                    </>
                )}
                {live && (
                    <p className="m-0 text-sm text-ink">
                        Зараз за столом: {live.full_name}
                        {live.since ? `, з ${kyivClock(live.since)}` : ''}
                    </p>
                )}
                {table && !table.is_active && (
                    <p className="m-0 text-sm text-ink-muted">
                        Стіл вимкнено: станція за ним не приймає сканів, доки його не ввімкнуть на
                        «Столи».
                    </p>
                )}
            </div>

            <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
                <legend className="mb-1 pl-2 overline">Хто може сісти</legend>
                {choices.map(([value, label]) => (
                    <label
                        key={value}
                        className="flex min-h-11 items-center gap-2 text-sm text-ink md:min-h-8"
                    >
                        <input
                            type="radio"
                            name={`who-${item.id}`}
                            checked={who === value}
                            onChange={() => choose(value)}
                        />
                        {label}
                    </label>
                ))}
            </fieldset>

            {who === 'posts' && (
                <PostPicker
                    posts={tables?.posts ?? []}
                    chosen={posts}
                    onChange={(next) => put({ posts: next })}
                    emptyHint="Поки не позначено жодної посади, за стіл може сісти будь-хто."
                />
            )}

            {who === 'people' && (
                <div className="flex flex-col gap-2">
                    <ul className="m-0 flex list-none flex-col gap-1 p-0">
                        {people.map((id) => {
                            const worker = byId.get(id);
                            return (
                                <li key={id} className="flex items-center gap-2 text-sm text-ink">
                                    <span className="min-w-0 flex-1 truncate">
                                        {worker ? worker.full_name : `Картка №${id}`}
                                    </span>
                                    <Button
                                        size="sm"
                                        variant="ghost"
                                        onClick={() =>
                                            put({ people: people.filter((other) => other !== id) })
                                        }
                                    >
                                        Прибрати зі стола
                                    </Button>
                                </li>
                            );
                        })}
                    </ul>
                    {people.length < PEOPLE_MAX ? (
                        <Select
                            label="Додати людину до стола"
                            selectSize="sm"
                            value=""
                            placeholder="Оберіть людину"
                            options={offered}
                            onChange={(e) => {
                                const id = Number(e.target.value);
                                if (!id) return;
                                const payload = { ...p, people: [...people, id], posts: [] };
                                delete payload.open_to_all;
                                onPatch({ ...item, payload });
                            }}
                        />
                    ) : (
                        <p className="m-0 text-xs text-ink-muted">
                            За столом щонайбільше {PEOPLE_MAX} людини.
                        </p>
                    )}
                    {people.length === 0 && (
                        <p className="m-0 text-xs text-ink-muted">
                            Поки нікого не додано, за стіл може сісти будь-хто. Можна й перетягнути
                            картку людини на стіл.
                        </p>
                    )}
                </div>
            )}

            <Input
                label="Примітка"
                hint="Видно на екрані столу та в телефоні"
                value={p.note ?? ''}
                maxLength={WORKPLACE_NOTE_MAX}
                onChange={(e) => put({ note: e.target.value })}
            />
            <p className="m-0 text-xs text-ink-muted">
                Станція пускає за цей стіл лише тих, кого тут названо. Пересадити може керівник
                зміни — з панелі або з цього плану.
            </p>
        </div>
    );
}

/**
 * The posts a table card or a zone names, ticked in the directory's order
 * («Я-4»: the zone's «Посади за замовчуванням» is this same list).
 */
function PostPicker({
    posts,
    chosen,
    onChange,
    emptyHint,
}: {
    posts: readonly { code: string; label_uk: string }[];
    chosen: readonly string[];
    onChange: (next: string[]) => void;
    emptyHint: string;
}) {
    return (
        <div className="flex flex-col gap-1">
            {posts.map((post) => (
                <label
                    key={post.code}
                    className="flex min-h-11 items-center gap-2 text-sm text-ink md:min-h-8"
                >
                    <input
                        type="checkbox"
                        checked={chosen.includes(post.code)}
                        onChange={(e) =>
                            onChange(
                                e.target.checked
                                    ? [...chosen, post.code]
                                    : chosen.filter((code) => code !== post.code),
                            )
                        }
                    />
                    {post.label_uk}
                </label>
            ))}
            {chosen.length === 0 && <p className="m-0 text-xs text-ink-muted">{emptyHint}</p>}
        </div>
    );
}

const WHO_CHOICES: readonly (readonly [Who, string])[] = [
    ['anyone', 'Будь-хто'],
    ['posts', 'Посади…'],
    ['people', 'Люди…'],
];

// =============================================================================
// «Схема» («Я-2»): the hall's items — moved here from the hall's own page
// =============================================================================

const STATION_OPTIONS: SelectOption[] = [
    { value: '', label: 'Без етапу' },
    ...StationKindSchema.options.map((kind) => ({ value: kind, label: STATION_KIND_LABELS[kind] })),
];

const HALL_KIND_WORDS: Record<HallItem['kind'], string> = {
    room: 'Приміщення',
    zone: 'Зона',
    workplace: 'Стіл',
    feeder: 'Фідер',
    rack: 'Стелаж',
    fixture: 'Обладнання',
    wall: 'Стіна',
    door: 'Двері',
    window: 'Вікно',
    text: 'Напис',
};

const MATERIAL_OPTIONS: SelectOption[] = WallMaterialSchema.options.map((value) => ({
    value,
    label: MATERIAL_WORDS[value],
}));
const THICKNESS_OPTIONS: SelectOption[] = WallThicknessSchema.options.map((value) => ({
    value,
    label: `${THICKNESS_WORDS[value]} (${value === 'thin' ? '6' : '12'} px)`,
}));
const SWING_OPTIONS: SelectOption[] = [
    { value: 'left', label: 'Ліворуч від початку лінії' },
    { value: 'right', label: 'Праворуч від початку лінії' },
];
const FIXTURE_OPTIONS: SelectOption[] = FixtureKindSchema.options.map((value) => ({
    value,
    label: FIXTURE_WORDS[value],
}));

/**
 * A hall item and what can be done to it. A table that stands in the hall is
 * the `workplaces` row: its sticker and its on/off switch act on the row at
 * once, the way «Столи» does, and need no «Зберегти схему». Everything else
 * edits the drawing and waits for it.
 */
function SchemeInspector(props: SchemeInspectorProps) {
    const { item, onRestack, onRemove, onDone } = props;
    return (
        <div className="flex flex-col gap-4">
            <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium uppercase tracking-wide text-ink-muted">
                    {HALL_KIND_WORDS[item.kind]}
                </span>
                <div className="flex gap-1">
                    <Button
                        size="sm"
                        variant="ghost"
                        aria-label="На передній план"
                        title="На передній план"
                        onClick={() => onRestack(item.id, 'front')}
                    >
                        <ArrowUpToLine size={16} aria-hidden="true" />
                    </Button>
                    <Button
                        size="sm"
                        variant="ghost"
                        aria-label="На задній план"
                        title="На задній план"
                        onClick={() => onRestack(item.id, 'back')}
                    >
                        <ArrowDownToLine size={16} aria-hidden="true" />
                    </Button>
                    <Button size="sm" variant="secondary" onClick={onDone}>
                        Готово
                    </Button>
                </div>
            </div>

            {item.kind === 'workplace' ? (
                <>
                    <HallTableSection key={item.id} {...props} />
                    {/* «Я-3»: a table is two cells by one; a quarter turn stands it the other way. */}
                    <Button
                        size="sm"
                        variant="outline"
                        className="self-start"
                        onClick={() => props.onPatch(rotateItem(item))}
                    >
                        Повернути стіл
                    </Button>
                </>
            ) : (
                <HallDrawnSection {...props} />
            )}

            <Button
                variant="outline"
                size="sm"
                onClick={() => onRemove(item.id)}
                className="self-start"
            >
                <Trash2 size={16} aria-hidden="true" />
                Прибрати зі схеми
            </Button>
            {item.kind === 'workplace' && typeof item.payload.workplace_id === 'number' && (
                <p className="m-0 text-xs text-ink-muted">
                    Стіл лишається в списку столів — його можна повернути на схему кнопкою
                    «Поставити».
                </p>
            )}
        </div>
    );
}

function HallDrawnSection({ item, posts, onPatch }: SchemeInspectorProps) {
    const p = item.payload;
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
                maxLength={LABEL_MAX}
                onChange={(e) => onPatch({ ...item, payload: { ...p, label: e.target.value } })}
            />
            {(item.kind === 'wall' || item.kind === 'room') && (
                <>
                    <Select
                        label="Матеріал"
                        options={MATERIAL_OPTIONS}
                        value={p.material ?? 'concrete'}
                        onChange={(e) => {
                            const parsed = WallMaterialSchema.safeParse(e.target.value);
                            if (parsed.success) {
                                onPatch({ ...item, payload: { ...p, material: parsed.data } });
                            }
                        }}
                    />
                    <Select
                        label="Товщина"
                        options={THICKNESS_OPTIONS}
                        value={p.thickness ?? 'thick'}
                        onChange={(e) => {
                            const parsed = WallThicknessSchema.safeParse(e.target.value);
                            if (parsed.success) {
                                onPatch({ ...item, payload: { ...p, thickness: parsed.data } });
                            }
                        }}
                    />
                </>
            )}
            {item.kind === 'door' && (
                <Select
                    label="Куди відчиняються"
                    options={SWING_OPTIONS}
                    value={p.swing ?? 'left'}
                    onChange={(e) =>
                        onPatch({
                            ...item,
                            payload: { ...p, swing: e.target.value === 'right' ? 'right' : 'left' },
                        })
                    }
                />
            )}
            {item.kind === 'fixture' && (
                <Select
                    label="Що це"
                    options={FIXTURE_OPTIONS}
                    value={p.kind ?? 'other'}
                    onChange={(e) => {
                        const parsed = FixtureKindSchema.safeParse(e.target.value);
                        if (parsed.success) {
                            onPatch({ ...item, payload: { ...p, kind: parsed.data } });
                        }
                    }}
                />
            )}
            {item.kind === 'zone' && (
                <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
                    <legend className="mb-1 pl-2 overline">Колір</legend>
                    <div className="grid grid-cols-2 gap-1">
                        {ZONE_TINTS.map((tint) => {
                            const chosen = (p.color ?? 'graphite') === tint.color;
                            return (
                                <button
                                    key={tint.color}
                                    type="button"
                                    aria-pressed={chosen}
                                    onClick={() =>
                                        onPatch({ ...item, payload: { ...p, color: tint.color } })
                                    }
                                    className={`flex min-h-11 items-center gap-2 rounded-sm border px-2 text-left text-sm text-ink md:min-h-8 ${
                                        chosen ? 'border-accent font-semibold' : 'border-line'
                                    }`}
                                >
                                    <span
                                        aria-hidden="true"
                                        className="h-4 w-4 shrink-0 rounded-[3px]"
                                        style={{ background: tintVar(tint.color) }}
                                    />
                                    {tint.label}
                                </button>
                            );
                        })}
                    </div>
                </fieldset>
            )}
            {item.kind === 'zone' && (
                <>
                    <Input
                        label="Літера зони"
                        hint="Початок коду нових столів зони: s — пайка, w — зварка, a — збирання, p — упаковка."
                        value={p.letter ?? ''}
                        maxLength={3}
                        onChange={(e) => {
                            const letter = e.target.value.toLowerCase().replace(/[^a-z]/g, '');
                            onPatch({ ...item, payload: { ...p, letter: letter || null } });
                        }}
                    />
                    <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
                        <legend className="mb-1 pl-2 overline">Посади за замовчуванням</legend>
                        <PostPicker
                            posts={posts}
                            chosen={p.posts ?? []}
                            onChange={(next) =>
                                onPatch({ ...item, payload: { ...p, posts: next } })
                            }
                            emptyHint="Поки не позначено жодної посади, за столи зони може сісти будь-хто."
                        />
                        <p className="m-0 text-xs text-ink-muted">
                            Стіл цієї зони пускає лише ці посади, якщо в плані на день для нього не
                            названо інших людей чи посад.
                        </p>
                    </fieldset>
                </>
            )}
        </div>
    );
}

function HallTableSection({
    item,
    table,
    live,
    onPatch,
    onCreateTable,
    creating,
    onToggleActive,
    toggling,
}: SchemeInspectorProps) {
    const p = item.payload;
    const [touched, setTouched] = useState(false);

    if (typeof p.workplace_id === 'number') {
        if (!table) {
            return (
                <p role="alert" className="m-0 text-sm text-danger">
                    Стола №{p.workplace_id} немає в списку столів. Приберіть його зі схеми й
                    збережіть.
                </p>
            );
        }
        return (
            <div className="flex flex-col gap-3">
                <div>
                    <p className="m-0 text-base font-semibold text-ink">{table.label_uk}</p>
                    <p className="m-0 font-mono text-sm text-ink-muted">{table.code}</p>
                </div>
                <dl className="m-0 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
                    <dt className="text-ink-muted">Етап</dt>
                    <dd className="m-0 text-ink">
                        {stationKindLabel(table.station_kind) ?? 'без етапу'}
                    </dd>
                    <dt className="text-ink-muted">Стан</dt>
                    <dd className="m-0">
                        {!table.is_active ? (
                            <Badge tone="neutral">Вимкнений</Badge>
                        ) : live ? (
                            <span className="text-ink">
                                {live.full_name}
                                {live.since ? `, з ${kyivClock(live.since)}` : ''}
                            </span>
                        ) : (
                            <span className="text-ink">Вільний</span>
                        )}
                    </dd>
                </dl>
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
                {!table.is_active && (
                    <p className="m-0 text-xs text-ink-muted">
                        Вимкнений стіл не приймає сканувань і не друкується на аркуші QR-кодів.
                    </p>
                )}
            </div>
        );
    }

    // A table still on paper.
    const code = p.planned_code ?? '';
    const codeError = touched && !codeIsValid(code) ? CODE_RULE : undefined;
    return (
        <div className="flex flex-col gap-3">
            <p className="m-0 text-sm text-ink-muted">
                Заготовка: цього стола ще немає в книзі залу. На плані на неї вже можна посадити
                людину; станція з&apos;явиться після «Створити стіл». Кнопка «Створити всі
                заготовки» над схемою створює столи з усіх заготовок одразу — вимкненими.
            </p>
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
                maxLength={LABEL_MAX}
                onChange={(e) => onPatch({ ...item, payload: { ...p, label_uk: e.target.value } })}
            />
            <Select
                label="Етап"
                options={STATION_OPTIONS}
                value={p.station_kind ?? ''}
                onChange={(e) => {
                    const parsed = StationKindSchema.safeParse(e.target.value);
                    const kind: StationKind | null = parsed.success ? parsed.data : null;
                    onPatch({ ...item, payload: { ...p, station_kind: kind } });
                }}
            />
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
            <p className="m-0 text-xs text-ink-muted">
                Створений стіл одразу приймає сканування, як доданий на «Столи». Схема
                запам&apos;ятає його після «Зберегти схему».
            </p>
        </div>
    );
}
