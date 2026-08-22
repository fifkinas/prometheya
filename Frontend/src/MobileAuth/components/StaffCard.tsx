import { Printer, Wallet } from 'lucide-react';

import { Button, Card, Input, Select } from '@/components/ui';
import type { StaffMember } from '@/api/admin.api';

/** Editable numeric pay rates, in the order they appear on the card. */
const RATE_FIELDS = [
    { field: 'hourly_rate', label: 'Погодинна (1 год)' },
    { field: 'rate_solder', label: 'Паяння (1 шт)' },
    { field: 'rate_weld', label: 'Зварювання (1 шт)' },
    { field: 'rate_assemble', label: 'Збірка (1 шт)' },
] as const;

export type RateField = (typeof RATE_FIELDS)[number]['field'];
export type EditableField = RateField | 'specialization';

interface StaffCardProps {
    worker: StaffMember;
    isSuperAdmin: boolean;
    /** Current value of a field: the unsaved edit if there is one, else the server's. */
    valueOf: (worker: StaffMember, field: EditableField) => string | number;
    setDraft: (workerId: number, field: EditableField, value: string | number) => void;
    /** Whether this worker has an unsaved draft — rate blur only saves then. */
    hasDraft: boolean;
    /** A save for THIS worker is in flight — blurring the next field must wait. */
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

/** One worker's roster card: specialization, print, and (super admin) rates. */
export default function StaffCard({
    worker: w,
    isSuperAdmin,
    valueOf,
    setDraft,
    hasDraft,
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

            {/* Financial Block (Super Admin Only) */}
            {isSuperAdmin && (
                <div className="bg-canvas rounded-lg p-5 border border-line mt-2">
                    <div className="mb-4 flex items-center gap-2">
                        <Wallet size={16} aria-hidden="true" className="text-success" />
                        <span className="overline text-success">Персональні ставки (грн)</span>
                    </div>
                    <div className="grid grid-cols-2 gap-4">
                        {RATE_FIELDS.map((item) => (
                            <Input
                                key={item.field}
                                label={item.label}
                                inputSize="sm"
                                type="number"
                                value={valueOf(w, item.field)}
                                onChange={(e) => setDraft(w.id, item.field, e.target.value)}
                                // One PUT per blur, and four rate fields in a
                                // row meant four overlapping requests whose
                                // order decided what was stored. The next blur
                                // waits for the one in flight; its draft is
                                // still there, so nothing is lost.
                                onBlur={() => {
                                    if (hasDraft && !isSaving) onSave(w);
                                }}
                            />
                        ))}
                    </div>
                </div>
            )}
        </Card>
    );
}
