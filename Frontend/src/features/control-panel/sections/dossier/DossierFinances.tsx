import { useState } from 'react';
import { ChevronDown, ChevronUp, Wallet } from 'lucide-react';

import type { StaffMember } from '@/api/admin.api';
import { Input } from '@/components/ui';

interface DossierFinancesProps {
    /** The dossier's edit buffer — read here, written through `onChange`. */
    form: StaffMember;
    onChange: (patch: Partial<StaffMember>) => void;
}

/**
 * The four pay rates, folded away.
 *
 * The caller decides whether to render this at all: /admin/leaderboard sends
 * the rates only to full authority, so below that line these four inputs would
 * be empty boxes that save nothing.
 */
export default function DossierFinances({ form, onChange }: DossierFinancesProps) {
    const [isOpen, setIsOpen] = useState(false);

    return (
        <div className="bg-canvas p-4 rounded-lg border border-surface-hover mb-6">
            {/* A real button, not a <div onClick>: this is a disclosure block,
                and without aria-expanded a screen reader does not say whether it
                is open, while the keyboard cannot reach it at all. */}
            <button
                type="button"
                aria-expanded={isOpen}
                onClick={() => setIsOpen(!isOpen)}
                className="flex w-full select-none items-center justify-between gap-2 rounded-lg text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
            >
                <span className="overline inline-flex min-w-0 items-center gap-2">
                    <Wallet size={16} aria-hidden="true" className="shrink-0" />
                    Персональні фінанси (грн)
                </span>
                {isOpen ? (
                    <ChevronUp size={16} aria-hidden="true" className="shrink-0 text-ink-muted" />
                ) : (
                    <ChevronDown size={16} aria-hidden="true" className="shrink-0 text-ink-muted" />
                )}
            </button>
            {isOpen && (
                <div className="grid grid-cols-2 gap-3 mt-4 pt-4 border-t border-surface-hover">
                    <Input
                        label="Годинна ставка:"
                        type="number"
                        inputSize="sm"
                        className="font-semibold"
                        value={form.hourly_rate ?? 0}
                        onChange={(e) => onChange({ hourly_rate: Number(e.target.value) })}
                    />
                    <Input
                        label="За 1 паяння:"
                        type="number"
                        inputSize="sm"
                        className="font-semibold"
                        value={form.rate_solder ?? 0}
                        onChange={(e) => onChange({ rate_solder: Number(e.target.value) })}
                    />
                    <Input
                        label="За 1 зварювання:"
                        type="number"
                        inputSize="sm"
                        className="font-semibold"
                        value={form.rate_weld ?? 0}
                        onChange={(e) => onChange({ rate_weld: Number(e.target.value) })}
                    />
                    <Input
                        label="За 1 Збірку:"
                        type="number"
                        inputSize="sm"
                        className="font-semibold"
                        value={form.rate_assemble ?? 0}
                        onChange={(e) => onChange({ rate_assemble: Number(e.target.value) })}
                    />
                </div>
            )}
        </div>
    );
}
