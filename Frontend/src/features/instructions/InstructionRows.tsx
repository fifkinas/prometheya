import { ChevronRight } from 'lucide-react';

import type { InstructionSummary } from '@/api/instructions.api';
import { Badge, EmptyState } from '@/components/ui';

import { KIND_LABELS, KIND_TONES } from './instructionLabels';

interface InstructionRowsProps {
    items: readonly InstructionSummary[];
    onOpen: (id: number) => void;
    /** What to say when the list is empty — it depends on what was asked for. */
    emptyTitle: string;
}

/**
 * The titles of one list, each a whole-row button that opens the instruction.
 *
 * Shared by the viewer and the station drawer, and kept out of
 * `InstructionsViewer.tsx` on purpose: that module is a lazy chunk the
 * precache leaves out, and a station that imported from it would need the
 * network to paint itself after a restart.
 */
export function InstructionRows({ items, onOpen, emptyTitle }: InstructionRowsProps) {
    if (items.length === 0) return <EmptyState title={emptyTitle} />;
    return (
        <ul className="flex flex-col gap-2">
            {items.map((item) => (
                <li key={item.id}>
                    <button
                        type="button"
                        onClick={() => onOpen(item.id)}
                        className="flex min-h-11 w-full items-center justify-between gap-3 rounded-lg border border-line bg-surface px-4 py-3 text-left transition-colors hover:bg-surface-hover"
                    >
                        <span className="min-w-0 flex-1 font-semibold text-ink">{item.title}</span>
                        <span className="flex shrink-0 items-center gap-2">
                            <Badge tone={KIND_TONES[item.kind]} size="sm">
                                {KIND_LABELS[item.kind]}
                            </Badge>
                            {/* Only a MANAGE_SYSTEM reader is ever sent a
                                draft; marked here as in the admin list, so a
                                director browsing the viewer does not take it
                                for what the floor sees. */}
                            {!item.is_published && (
                                <Badge tone="warning" size="sm">
                                    Не опубліковано
                                </Badge>
                            )}
                            <ChevronRight size={16} aria-hidden="true" className="text-ink-muted" />
                        </span>
                    </button>
                </li>
            ))}
        </ul>
    );
}
