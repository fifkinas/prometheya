import { useSortable } from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';
import { GripVertical, Paperclip } from 'lucide-react';

import type { InstructionSummary } from '@/api/instructions.api';
import { Badge } from '@/components/ui';
import { KIND_LABELS, KIND_TONES } from '@/features/instructions/instructionLabels';

interface SortableInstructionRowProps {
    instruction: InstructionSummary;
    /**
     * Whether this row can be dragged. False on «Усі інструкції»: an order is
     * one list's — a post's or an article's — and a drag across the whole
     * list would be a position in no list anybody reads.
     */
    sortable: boolean;
    /** The post it is filed under, already named; null when it has none. */
    postName: string | null;
    /** The article it is filed under, already named; null when it has none. */
    batteryName: string | null;
    onOpen: (id: number) => void;
}

/**
 * One instruction in the director's list, built as `SortableSpecRow` in
 * `SpecializationsPanel` is: the handle takes the drag listeners, the rest of
 * the row stays a button that opens the editor.
 */
export function SortableInstructionRow({
    instruction,
    sortable,
    postName,
    batteryName,
    onOpen,
}: SortableInstructionRowProps) {
    const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
        id: instruction.id,
        disabled: !sortable,
    });

    return (
        <div
            ref={setNodeRef}
            style={{ transform: CSS.Transform.toString(transform), transition }}
            className={`flex items-start gap-2 rounded-md border border-line bg-canvas px-2 py-2.5 sm:items-center sm:gap-3 ${
                isDragging ? 'z-10 opacity-80 shadow-2' : ''
            }`}
        >
            {sortable && (
                <button
                    type="button"
                    aria-label={`Перетягнути: ${instruction.title}`}
                    className="shrink-0 cursor-grab touch-none rounded p-1.5 text-ink-subtle hover:text-ink active:cursor-grabbing"
                    {...attributes}
                    {...listeners}
                >
                    <GripVertical size={16} aria-hidden="true" />
                </button>
            )}
            <button
                type="button"
                onClick={() => onOpen(instruction.id)}
                className="flex min-w-0 flex-1 flex-col gap-1.5 rounded px-1 text-left"
            >
                <span className="font-semibold text-ink">{instruction.title}</span>
                <span className="flex flex-wrap items-center gap-1.5">
                    <Badge tone={KIND_TONES[instruction.kind]} size="sm">
                        {KIND_LABELS[instruction.kind]}
                    </Badge>
                    {!instruction.is_published && (
                        <Badge tone="warning" size="sm">
                            Не опубліковано
                        </Badge>
                    )}
                    {postName !== null && (
                        <Badge tone="neutral" size="sm">
                            {postName}
                        </Badge>
                    )}
                    {batteryName !== null && (
                        <Badge tone="neutral" size="sm">
                            {batteryName}
                        </Badge>
                    )}
                    {instruction.media.length > 0 && (
                        <span className="flex items-center gap-1 text-xs text-ink-muted">
                            <Paperclip size={12} aria-hidden="true" />
                            <span className="sr-only">Вкладень:</span>
                            <span className="tabular-nums">{instruction.media.length}</span>
                        </span>
                    )}
                </span>
            </button>
        </div>
    );
}
