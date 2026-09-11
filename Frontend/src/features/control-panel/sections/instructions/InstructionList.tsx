import {
    closestCenter,
    DndContext,
    PointerSensor,
    useSensor,
    useSensors,
    type DragEndEvent,
} from '@dnd-kit/core';
import { arrayMove, SortableContext, verticalListSortingStrategy } from '@dnd-kit/sortable';

import type { InstructionSummary } from '@/api/instructions.api';

import { SortableInstructionRow } from './SortableInstructionRow';

interface InstructionListProps {
    /** One list — a post's, an article's — or the whole list, in the server's order. */
    items: readonly InstructionSummary[];
    /** Only one post's or one article's list can be dragged; see `SortableInstructionRow`. */
    sortable: boolean;
    postName: (code: string) => string;
    batteryName: (id: number) => string;
    onOpen: (id: number) => void;
    /** The list in its new order, after a drop. The caller sends the one PUT /order. */
    onReorder: (next: InstructionSummary[]) => void;
}

/**
 * The director's list of instructions, draggable exactly as «Довідник посад»
 * is (`SpecializationsPanel`): a pointer sensor with a 5px activation
 * distance, `closestCenter`, a vertical strategy, and one request per drop
 * carrying every id of the list in its new order.
 */
export function InstructionList({
    items,
    sortable,
    postName,
    batteryName,
    onOpen,
    onReorder,
}: InstructionListProps) {
    // distance 5: a plain click must stay a click — the row opens the editor,
    // and only an actual drag past 5px lifts it.
    const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 5 } }));

    const onDragEnd = (event: DragEndEvent) => {
        const { active, over } = event;
        if (!sortable || !over || active.id === over.id) return;
        const oldIndex = items.findIndex((item) => item.id === active.id);
        const newIndex = items.findIndex((item) => item.id === over.id);
        if (oldIndex < 0 || newIndex < 0) return;
        onReorder(arrayMove([...items], oldIndex, newIndex));
    };

    return (
        <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={onDragEnd}>
            <SortableContext
                items={items.map((item) => item.id)}
                strategy={verticalListSortingStrategy}
            >
                <div className="flex flex-col gap-2">
                    {items.map((item) => (
                        <SortableInstructionRow
                            key={item.id}
                            instruction={item}
                            sortable={sortable}
                            postName={item.spec_code === null ? null : postName(item.spec_code)}
                            batteryName={
                                item.battery_id === null ? null : batteryName(item.battery_id)
                            }
                            onOpen={onOpen}
                        />
                    ))}
                </div>
            </SortableContext>
        </DndContext>
    );
}
