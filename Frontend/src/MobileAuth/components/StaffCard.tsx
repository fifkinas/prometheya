import { Printer, Wallet } from 'lucide-react';

import { Button, Input, Select } from '@/components/ui';
import type { StaffMember } from '@/api/admin.api';
import { ASSIGNABLE_SPECIALIZATIONS } from '@/lib/roles';

/** Editable numeric pay rates, in the order they appear on the card. */
const RATE_FIELDS = [
    { field: 'hourly_rate', label: 'Погодинна (1 год)' },
    { field: 'rate_solder', label: 'Пайка (1 шт)' },
    { field: 'rate_weld', label: 'Сварка (1 шт)' },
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
    onSave,
    onPrint,
}: StaffCardProps) {
    return (
        <div className="bg-surface p-6 rounded-lg border border-line-strong flex flex-col gap-5 shadow-lg w-full">
            <div className="flex flex-col gap-1.5">
                <h2 className="text-ink font-semibold text-xl leading-tight">
                    {w.full_name}
                </h2>
                <div className="text-ink-muted text-sm font-semibold flex items-center gap-2">
                    <span>ID: {w.unique_code}</span>
                    <span className="text-ink-subtle">|</span>
                    <span>
                        Друк: <span className="text-accent-text">{w.today_total} шт.</span>
                    </span>
                </div>
            </div>

            <div className="flex gap-3 items-end w-full">
                <Select
                    aria-label={`Посада: ${w.full_name}`}
                    value={String(valueOf(w, 'specialization') || '')}
                    onChange={(e) => {
                        setDraft(w.id, 'specialization', e.target.value);
                        onSave(w);
                    }}
                    options={ASSIGNABLE_SPECIALIZATIONS}
                    className={valueOf(w, 'specialization') ? 'text-success' : ''}
                />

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
                                onBlur={() => {
                                    if (hasDraft) onSave(w);
                                }}
                            />
                        ))}
                    </div>
                </div>
            )}
        </div>
    );
}
