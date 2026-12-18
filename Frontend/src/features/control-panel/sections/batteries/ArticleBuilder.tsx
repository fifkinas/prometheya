import { useState } from 'react';
import { Plus } from 'lucide-react';

import { Badge, Button, Input, Select, type SelectOption } from '@/components/ui';
import {
    nameProblem,
    normaliseName,
    parse,
    resolve,
    NAME_MAX,
    PREFIX,
    type ArticleParts,
} from '@/features/control-panel/sections/batteries/article';
import {
    draftArticle,
    pad2,
    revisionOf,
    twoDigits,
    type ArticleDraft,
} from '@/features/control-panel/sections/batteries/articleDraft';
import CellFormModal from '@/features/control-panel/sections/batteries/CellFormModal';
import TitleFitNotes from '@/features/control-panel/sections/batteries/TitleFitNotes';
import type { BatteryCell, BatteryConfig } from '@/api/director.api';

/** The cell list's answer for «the one I need is not in the directory». */
const ADD_CELL = '__add__';

interface ArticleBuilderProps {
    /** The whole catalogue: the free revisions and the collisions are in it. */
    batteries: BatteryConfig[];
    /** The cell directory, retired rows included. */
    cells: BatteryCell[];
    draft: ArticleDraft;
    onChange: (next: ArticleDraft) => void;
    /**
     * May this person type an article rather than build one?
     *
     * `manage_system` today. The owner's second-round decision splits a
     * narrower `manage_battery_articles` off it — a free-text article is the
     * join key every report matches output on, so the right to type one is
     * narrower than the right to edit a card — and that enum member does not
     * exist yet. The route behind «Перейменувати» is guarded the same way and
     * says so in its own comment, so the door is in the right place and only
     * its name is still to come. Without it the field shows what the parts
     * compose and cannot be typed into.
     */
    canType: boolean;
    /** Refetch the directory after a cell is added from inside this block. */
    onCellsChanged: () => void;
    /** Open the card this article already belongs to. */
    onOpenExisting: (battery: BatteryConfig) => void;
    /** Focused when a save is refused because of the name. */
    fieldRef: React.RefObject<(HTMLInputElement & HTMLSelectElement) | null>;
}

/**
 * «Нова батарея» — four questions, and an article that writes itself from them
 * until somebody writes it instead.
 *
 * S, P, which cell, which revision; the form factor comes off the cell and the
 * revision is offered as the lowest one this combination has not used. Those
 * four are the card's PARTS — what the label lines are derived from and what
 * the tablet tags it by — and the article field under them is its NAME.
 *
 * Since «Ж-1e» (the owner, 28.10.2026) the two are separate fields. The name
 * follows the parts until it is typed into, and then it is any one line up to
 * forty-eight characters: «PRO-6S3P-21700-EVE50E-01 (стрлк)» is the same pack
 * as -01 for another customer, with -01's parts. The scheme only suggests —
 * «За схемою» or «Не за схемою — дозволено» is a note, never a refusal — and
 * «Скласти за схемою» puts the name back in step with the parts. A typed name
 * spelled by the scheme fills the four fields as it is typed (owner,
 * 05.09.2026).
 *
 * What stays strict is uniqueness: `work_logs.battery_name` is free text with
 * no foreign key behind it, so one article spelled two ways — and since a
 * free name, «…(Стрлк)» beside «…(стрлк)» — is two products in every report
 * the plant runs. The server refuses a clash ignoring case and names the card.
 */
export default function ArticleBuilder({
    batteries,
    cells,
    draft,
    onChange,
    canType,
    onCellsChanged,
    onOpenExisting,
    fieldRef,
}: ArticleBuilderProps) {
    // A code read out of a typed article, so «Додати елемент P42A» opens a form
    // that already knows which element it is adding. null means the form is
    // closed; an empty prefill is «Інший елемент…» from the dropdown.
    const [newCell, setNewCell] = useState<{ code: string; form_factor: string } | null>(null);

    const set = (patch: Partial<ArticleDraft>) => onChange({ ...draft, ...patch });

    const names = batteries.map((battery) => battery.name);
    const article = draftArticle(draft, cells, names);

    // Retired cells are kept out of the list — one the plant stopped buying is a
    // wrong article waiting in a dropdown — with the same exception the
    // weight-unit selector carries: the one this draft already names stays,
    // because a dropdown that silently drops the value it is showing would
    // repoint the card the moment somebody saved an unrelated field.
    const current = cells.find((cell) => cell.code === draft.cellCode);
    const cellOptions: SelectOption[] = [
        { value: '', label: 'Оберіть елемент' },
        ...cells
            .filter((cell) => cell.is_active || cell.code === draft.cellCode)
            .map((cell) => ({
                value: cell.code,
                label: `${cell.code} - ${cell.manufacturer}, ${cell.form_factor}`,
            })),
        { value: ADD_CELL, label: 'Інший елемент…' },
    ];

    // The offer, read out of the same function the article is composed from, so
    // the box cannot show «01» over an article that spells nothing. `free` is
    // asked with `revisionTouched` forced off: it is the hint under the field
    // even while a typed revision is standing in it.
    const free = revisionOf({ ...draft, revisionTouched: false }, current ?? null, names);
    const revisionValue = draft.revisionTouched
        ? draft.revision
        : free === null
          ? ''
          : String(free);

    // Ignoring case, as the server compares: «…(Стрлк)» is the same product as
    // «…(стрлк)» in every report that matches output on the name.
    const lowered = article.name.toLowerCase();
    const clash = article.name
        ? batteries.find((battery) => battery.name.toLowerCase() === lowered)
        : undefined;
    const problem = article.name === '' ? null : nameProblem(article.name);
    const typedTooLong = article.name.length > NAME_MAX;

    // What a typed article resolves to, with «-001» read as revision 01. Only
    // this offer is that forgiving; what gets SAVED is `article.name`.
    const typed = draft.nameTouched ? resolve(article.name) : null;
    const typedCell = typed ? cells.find((cell) => cell.code === typed.cell_code) : undefined;

    /** Take the parts out of a typed article and hand them to the four fields. */
    const partsPatch = (parts: ArticleParts): Partial<ArticleDraft> => ({
        series: String(parts.cells_series),
        parallel: String(parts.cells_parallel),
        cellCode: parts.cell_code,
        revision: String(parts.revision),
        revisionTouched: true,
    });

    /**
     * A keystroke in the article field. A name spelled by the scheme, naming a
     * cell the directory has, fills the four fields at once — the same thing
     * the server does with it — and anything else leaves them as they are,
     * which is how «PRO-6S3P-21700-EVE50E-01 (стрлк)» keeps -01's parts.
     */
    const typeName = (raw: string) => {
        const read = parse(normaliseName(raw));
        const known = read !== null && cells.some((cell) => cell.code === read.cell_code);
        onChange({
            ...draft,
            name: raw,
            nameTouched: true,
            ...(read && known ? partsPatch(read) : {}),
        });
    };

    const fieldValue = draft.nameTouched ? draft.name : article.composed;
    const composeDisabled = article.composed === '' || !draft.nameTouched;

    return (
        <div className="flex flex-col gap-3">
            <div className="grid grid-cols-2 gap-3">
                <Input
                    label="Послідовних груп (S)"
                    type="tel"
                    inputMode="numeric"
                    value={draft.series}
                    onChange={(e) => set({ series: twoDigits(e.target.value) })}
                />
                <Input
                    label="Паралельних елементів (P)"
                    type="tel"
                    inputMode="numeric"
                    value={draft.parallel}
                    onChange={(e) => set({ parallel: twoDigits(e.target.value) })}
                />
            </div>

            <Select
                label="Елемент"
                value={draft.cellCode}
                options={cellOptions}
                onChange={(e) => {
                    const chosen = e.target.value;
                    if (chosen === ADD_CELL) {
                        setNewCell({ code: '', form_factor: '' });
                        return;
                    }
                    set({ cellCode: chosen });
                }}
                hint="Форм-фактор береться з елемента"
            />

            <Input
                label="Ревізія"
                type="tel"
                inputMode="numeric"
                value={revisionValue}
                onChange={(e) =>
                    set({ revision: twoDigits(e.target.value), revisionTouched: true })
                }
                hint={
                    free === null
                        ? 'Оберіть елемент - тоді буде видно вільні ревізії'
                        : `Наступна вільна: ${pad2(free)}`
                }
            />

            <div className="flex flex-col gap-2">
                <div className="flex flex-wrap items-end gap-2">
                    <div className="min-w-0 flex-1">
                        <Input
                            ref={fieldRef}
                            label="Артикул"
                            value={fieldValue}
                            placeholder={`${PREFIX}-6S3P-21700-EVE50E-01`}
                            readOnly={!canType}
                            // Spaces are kept as typed and settled when the
                            // name is read (`normaliseName`): «… (стрлк)» needs
                            // the one in the middle, and a field that ate them
                            // would jump under the cursor.
                            onChange={(e) => typeName(e.target.value)}
                            hint={
                                canType
                                    ? 'Складається з полів вище; можна дописати або ввести будь-який текст'
                                    : 'Складається з полів вище'
                            }
                        />
                    </div>
                    {canType && (
                        <Button
                            variant="secondary"
                            size="sm"
                            type="button"
                            disabled={composeDisabled}
                            onClick={() => set({ nameTouched: false, name: '' })}
                        >
                            Скласти за схемою
                        </Button>
                    )}
                </div>

                {article.name !== '' && (
                    // aria-live: the article changes without being typed into
                    // while the four fields above are answered, so a screen
                    // reader is told what they just spelled.
                    <div
                        aria-live="polite"
                        className="flex flex-wrap items-baseline gap-x-3 gap-y-1"
                    >
                        <span
                            className={
                                typedTooLong
                                    ? 'text-sm font-semibold text-danger'
                                    : 'text-sm text-ink-muted'
                            }
                        >
                            {article.name.length} / {NAME_MAX}
                        </span>
                        {article.byScheme ? (
                            <Badge tone="success" size="sm">
                                За схемою
                            </Badge>
                        ) : (
                            <Badge tone="neutral" size="sm">
                                Не за схемою - дозволено
                            </Badge>
                        )}
                    </div>
                )}

                {problem && <span className="text-sm font-semibold text-danger">{problem}</span>}

                {!problem && <TitleFitNotes name={article.name} />}

                {typed && !typedCell && (
                    <div className="flex flex-wrap items-center gap-3">
                        <span className="text-sm text-warning">
                            Елемента {typed.cell_code} немає в довіднику - картку буде збережено без
                            частин
                        </span>
                        <Button
                            variant="secondary"
                            size="sm"
                            type="button"
                            onClick={() =>
                                setNewCell({
                                    code: typed.cell_code,
                                    form_factor: typed.form_factor,
                                })
                            }
                        >
                            <Plus size={14} aria-hidden="true" />
                            Додати елемент {typed.cell_code}
                        </Button>
                    </div>
                )}

                {article.parts === null && article.name !== '' && !(typed && !typedCell) && (
                    <span className="text-sm text-warning">
                        Частини не задано: рядки наклейки не підставляться, на планшеті картка буде
                        під тегом «Інші». Заповніть поля вище, якщо це батарея з довідника елементів
                    </span>
                )}
            </div>

            {clash && (
                <div className="flex flex-wrap items-center gap-3 rounded-md border border-danger bg-surface-raised px-3 py-2">
                    <span className="text-sm font-semibold text-danger">
                        {clash.name === article.name
                            ? `Такий артикул уже є - картка «${clash.name}». Оберіть іншу ревізію або відкрийте наявну`
                            : `Є картка «${clash.name}» - назви відрізняються лише великими й малими літерами. Змініть назву або відкрийте наявну`}
                    </span>
                    <Button
                        variant="secondary"
                        size="sm"
                        type="button"
                        onClick={() => onOpenExisting(clash)}
                    >
                        Відкрити картку
                    </Button>
                </div>
            )}

            {/* Mounted only while open, so the form starts on the code it was
                opened for and one abandoned draft cannot appear in the next. */}
            {newCell !== null && (
                <CellFormModal
                    cell={null}
                    prefill={newCell}
                    onClose={() => setNewCell(null)}
                    onSaved={(saved) => {
                        onCellsChanged();
                        // Chosen straight away: the person opened that form
                        // because they needed this element on the card in front
                        // of them. A code typed into the article brings its S,
                        // P and revision across with it, which is the whole of
                        // «a typed article fills everything derivable».
                        onChange({
                            ...draft,
                            cellCode: saved.code,
                            ...(typed?.cell_code === saved.code ? partsPatch(typed) : {}),
                        });
                    }}
                />
            )}
        </div>
    );
}

/**
 * The badges an existing card's article is read back as.
 *
 * Beside the builder because it is the same five columns seen from the other
 * end: once the card exists the article is immutable, so this block is not a
 * form any more — it is what the card is called and what that name is made of.
 */
export function ArticlePartsBadges({ parts }: { parts: ArticleParts }) {
    return (
        <div className="flex flex-wrap items-center gap-2">
            <Badge tone="neutral" size="sm">
                {parts.cells_series}S{parts.cells_parallel}P
            </Badge>
            <Badge tone="neutral" size="sm">
                {parts.form_factor}
            </Badge>
            <Badge tone="neutral" size="sm">
                {parts.cell_code}
            </Badge>
            <Badge tone="neutral" size="sm">
                рев. {pad2(parts.revision)}
            </Badge>
        </div>
    );
}
