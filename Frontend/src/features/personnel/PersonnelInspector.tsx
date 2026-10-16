import { useId } from 'react';
import { Link } from 'react-router-dom';
import { ArrowDownToLine, ArrowUpToLine, IdCard, Trash2 } from 'lucide-react';

import type { StaffMember } from '@/api/admin.api';
import type { PersonnelItem } from '@/api/personnel.api';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import { Avatar, Button, Input } from '@/components/ui';
import {
    addColumn,
    addRow,
    canAddColumn,
    canAddRow,
    canRemoveColumn,
    canRemoveRow,
    LABEL_MAX,
    removeColumn,
    removeRow,
    setCell,
    CELL_MAX,
    TABLE_CAPS,
    TEXT_MAX,
} from './personnelCodes';

const KIND_WORDS: Record<PersonnelItem['kind'], string> = {
    person: 'Людина',
    text: 'Текст',
    table: 'Таблиця',
    frame: 'Рамка',
};

const TEXTAREA =
    'w-full resize-y rounded-md border border-line bg-surface-raised/50 px-4 py-3 text-base text-ink outline-none transition-colors focus:border-accent';

const CARD_LINK =
    'inline-flex min-h-11 items-center gap-2 self-start rounded-md border border-line px-4 text-sm font-semibold text-ink hover:bg-surface-hover md:min-h-9';

interface PersonnelInspectorProps {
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
}

/**
 * The selected thing on the board and what can be done to it («И-6»).
 *
 * Words and cells are edited here and never on the canvas: on a phone a tap
 * on a card has to be a selection and a drag a move, and a field inside the
 * card would take both.
 */
export default function PersonnelInspector(props: PersonnelInspectorProps) {
    const { item, onRestack, onRemove, onDone } = props;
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

            <Button
                variant="outline"
                size="sm"
                onClick={() => onRemove(item.id)}
                className="self-start"
            >
                <Trash2 size={16} aria-hidden="true" />
                Прибрати з дошки
            </Button>
        </div>
    );
}

function PersonSection({
    item,
    member,
    rosterLoaded,
    postLabel,
    onOpenCard,
}: PersonnelInspectorProps) {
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

function TextSection({ item, onPatch }: PersonnelInspectorProps) {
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

function TableSection({ item, onPatch }: PersonnelInspectorProps) {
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

function FrameSection({ item, onPatch }: PersonnelInspectorProps) {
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
