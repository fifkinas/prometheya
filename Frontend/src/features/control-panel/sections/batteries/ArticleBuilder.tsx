import { useState } from 'react';
import { Plus } from 'lucide-react';

import { Badge, Button, Input, Select, type SelectOption } from '@/components/ui';
import {
    resolve,
    titleFits,
    PREFIX,
    TITLE_MAX,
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
     * its name is still to come.
     */
    canType: boolean;
    /** Refetch the directory after a cell is added from inside this block. */
    onCellsChanged: () => void;
    /** Open the card this article already belongs to. */
    onOpenExisting: (battery: BatteryConfig) => void;
    /** Focused when a save is refused because the article will not print. */
    fieldRef: React.RefObject<(HTMLInputElement & HTMLSelectElement) | null>;
}

/**
 * «Нова батарея» — the article writes itself while the director answers four
 * questions.
 *
 * S, P, which cell, which revision; the form factor comes off the cell and the
 * revision is offered as the lowest one this combination has not used. Nobody
 * has to know the naming rule, and nobody can spell it two ways — which is the
 * whole point, because `work_logs.battery_name` is free text with no foreign key
 * behind it, and one article spelled two ways is two products in every report
 * the plant runs.
 *
 * The manual field is the way out for what the scheme cannot spell, and it is
 * not a second grammar: a typed article that parses fills these same fields and
 * stays editable (owner, 05.09.2026), and one that does not saves exactly as it
 * was typed, with five NULL parts and the card saying so out loud.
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
                label: `${cell.code} — ${cell.manufacturer}, ${cell.form_factor}`,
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

    const clash = article.name ? batteries.find((b) => b.name === article.name) : undefined;
    const tooLong = article.name !== '' && !titleFits(article.name);

    // What a typed article resolves to, with «-001» read as revision 01. Only
    // the paste path is this forgiving; what gets SAVED is `article.name`.
    const typed = draft.manual ? resolve(draft.manualName.trim()) : null;
    const typedCell = typed ? cells.find((cell) => cell.code === typed.cell_code) : undefined;

    /** Take the parts out of a typed article and hand them to the builder. */
    const adoptTyped = (parts: ArticleParts) =>
        onChange({
            ...draft,
            manual: false,
            series: String(parts.cells_series),
            parallel: String(parts.cells_parallel),
            cellCode: parts.cell_code,
            revision: String(parts.revision),
            revisionTouched: true,
        });

    return (
        <div className="flex flex-col gap-3">
            {draft.manual ? (
                <div className="flex flex-col gap-2">
                    <Input
                        ref={fieldRef}
                        label="Назва"
                        value={draft.manualName}
                        maxLength={40}
                        // No spaces: an article is one token, and the server
                        // refuses a padded one rather than trimming it — a name
                        // pasted out of a spreadsheet and silently trimmed is a
                        // card the director believes he typed character for
                        // character, right up to the day the plant has two.
                        onChange={(e) => set({ manualName: e.target.value.replace(/\s/g, '') })}
                        hint="Артикул PRO-6S3P-21700-EVE50E-01 або будь-яка назва — наприклад Li-ion-3S4P"
                    />

                    {typed && typedCell && (
                        <div className="flex flex-wrap items-center gap-3">
                            <span className="text-sm text-ink-muted">
                                Розібрано: {typed.cells_series}S{typed.cells_parallel}P ·{' '}
                                {typed.form_factor} · {typed.cell_code} · ревізія{' '}
                                {pad2(typed.revision)}
                            </span>
                            <Button
                                variant="secondary"
                                size="sm"
                                type="button"
                                onClick={() => adoptTyped(typed)}
                            >
                                Заповнити поля конструктора
                            </Button>
                        </div>
                    )}

                    {typed && !typedCell && (
                        <div className="flex flex-wrap items-center gap-3">
                            <span className="text-sm text-warning">
                                Елемента {typed.cell_code} немає в довіднику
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

                    {draft.manualName.trim() !== '' && typed === null && (
                        <span className="text-sm text-warning">
                            Не за схемою PRO-6S3P-21700-EVE50E-01: картку буде збережено без частин
                            — рядки наклейки не підставляться, на планшеті вона буде під тегом
                            «Інші»
                        </span>
                    )}
                </div>
            ) : (
                <>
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
                        ref={fieldRef}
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
                                ? 'Оберіть елемент — тоді буде видно вільні ревізії'
                                : `Наступна вільна: ${pad2(free)}`
                        }
                    />
                </>
            )}

            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                {/* aria-live: the article is the one thing in this block that
                    changes without being typed into, so a screen reader is told
                    what the four answers above just spelled. */}
                <span aria-live="polite" className="text-lg font-semibold text-ink">
                    {article.name || `${PREFIX}-…`}
                </span>
                {article.name !== '' && (
                    <span
                        className={
                            tooLong ? 'text-sm font-semibold text-danger' : 'text-sm text-ink-muted'
                        }
                    >
                        {article.name.length} з {TITLE_MAX}
                        {tooLong && ' — не вміститься на велику наклейку 58×40'}
                    </span>
                )}
            </div>

            {clash && (
                <div className="flex flex-wrap items-center gap-3 rounded-md border border-danger bg-surface-raised px-3 py-2">
                    <span className="text-sm font-semibold text-danger">
                        Такий артикул уже є — картка «{clash.name}». Оберіть іншу ревізію або
                        відкрийте наявну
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

            {canType && (
                <Button
                    variant="ghost"
                    size="sm"
                    type="button"
                    className="self-start"
                    onClick={() =>
                        set(
                            draft.manual
                                ? { manual: false }
                                : { manual: true, manualName: article.name },
                        )
                    }
                >
                    {draft.manual
                        ? 'Повернутися до конструктора'
                        : 'Ввести назву вручну — можна без артикула'}
                </Button>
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
                        // Chosen straight away, and the builder taken back out:
                        // the person opened that form because they needed this
                        // element on the card in front of them. A code typed
                        // into the manual field brings its S, P and revision
                        // across with it, which is the whole of «a typed article
                        // fills everything derivable».
                        onChange({
                            ...draft,
                            manual: false,
                            cellCode: saved.code,
                            ...(typed?.cell_code === saved.code
                                ? {
                                      series: String(typed.cells_series),
                                      parallel: String(typed.cells_parallel),
                                      revision: String(typed.revision),
                                      revisionTouched: true,
                                  }
                                : {}),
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
