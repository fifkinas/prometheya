import { Printer } from 'lucide-react';

import { Button, Card, Select } from '@/components/ui';
import type { StaffMember } from '@/api/admin.api';

/**
 * The post, and nothing else.
 *
 * There were four pay-rate boxes here until 26.08.2026, saved on blur and read
 * by no calculation in the system (audit M-6). A union of one is kept rather
 * than replaced by a bare string so that the draft store and `valueOf` keep
 * saying what kind of thing they hold.
 */
export type EditableField = 'specialization';

interface StaffCardProps {
    worker: StaffMember;
    /** Current value of a field: the unsaved edit if there is one, else the server's. */
    valueOf: (worker: StaffMember, field: EditableField) => string | number;
    setDraft: (workerId: number, field: EditableField, value: string | number) => void;
    /** A save for THIS worker is in flight — the post picker waits for it. */
    isSaving: boolean;
    /**
     * The posts the server currently offers. Not the static list: the director
     * adds and retires posts at runtime, and the static one also carried
     * management roles the backend now refuses outright (owner decision D-5),
     * so picking one produced an error instead of a change.
     */
    specOptions: { value: string; label: string }[];
    onSave: (worker: StaffMember) => void;
    onPrint: (code: string) => void;
}

/** One worker's roster card: the post and the print button. */
export default function StaffCard({
    worker: w,
    valueOf,
    setDraft,
    isSaving,
    specOptions,
    onSave,
    onPrint,
}: StaffCardProps) {
    return (
        <Card padding="md" className="flex w-full flex-col gap-5">
            <div className="flex flex-col gap-1.5">
                <h2 className="text-ink font-semibold text-xl leading-tight">{w.full_name}</h2>
                <div className="text-ink-muted text-sm font-semibold flex flex-wrap items-center gap-x-2 gap-y-1">
                    <span>ID: {w.unique_code}</span>
                    <span className="text-ink-subtle">|</span>
                    {/* Printed and recorded, both named. A label is printed
                        before the work and the work is written up after it, so
                        one number alone was always answering a question the
                        person reading it had not asked. */}
                    <span>
                        Друк: <span className="text-accent-text">{w.today_total} шт.</span>
                    </span>
                    <span className="text-ink-subtle">|</span>
                    <span>
                        Записано: <span className="text-ink">{w.today_output} шт.</span>
                    </span>
                </div>
            </div>

            <div className="flex gap-3 items-end w-full">
                {/* A <select> takes its intrinsic width from its widest option —
                    «Старший зварювальник» — so beside the print button it ran
                    past the card. The wrapper is what lets it shrink. */}
                <div className="min-w-0 flex-1">
                    <Select
                        aria-label={`Посада: ${w.full_name}`}
                        value={String(valueOf(w, 'specialization') || '')}
                        disabled={isSaving}
                        onChange={(e) => {
                            setDraft(w.id, 'specialization', e.target.value);
                            onSave(w);
                        }}
                        options={specOptions}
                        className={valueOf(w, 'specialization') ? 'text-success' : ''}
                    />
                </div>

                <Button size="md" className="shrink-0" onClick={() => onPrint(w.unique_code)}>
                    <Printer size={16} aria-hidden="true" />
                    Друк
                </Button>
            </div>
        </Card>
    );
}
