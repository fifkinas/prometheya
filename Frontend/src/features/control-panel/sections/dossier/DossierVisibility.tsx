import { EyeOff } from 'lucide-react';

import type { StaffMember } from '@/api/admin.api';
import { Input, Select } from '@/components/ui';
import { todayLocalISO } from '@/lib/date';

interface DossierVisibilityProps {
    /** The dossier's edit buffer — read here, written through `onChange`. */
    form: StaffMember;
    onChange: (patch: Partial<StaffMember>) => void;
    /**
     * Whether the stealth controls are live for this reader, with the server's
     * own sentence when they are not («Л-2d», fix 4).
     *
     * The card is drawn for `manage_system`; the save route refuses stealth to
     * anybody short of full authority, so between those two lines sat a reader
     * who could move the switches and then lost the whole save. Null — an older
     * session answer — leaves them live, as they were before this.
     */
    guard?: { editable: boolean; refusal: string | null } | null;
}

/**
 * Who can see this person: the stealth level and its paperwork.
 *
 * Rendered only for viewers who can actually persist it: the backend accepts
 * these flags from super_admin and director alone, and an elite foreman saving
 * the dossier must not trip a 403.
 *
 * «Поза рейтингом» and «Може відмічати себе» lived here until «Ч-2»
 * (16.10.2026): the owner asked for every switch of a person in «Права»,
 * sorted by what it opens, and they are drawn there now — same buffer, same
 * «Зберегти». The stealth level stays: it is not a right, and he did not name it.
 */
export default function DossierVisibility({
    form,
    onChange,
    guard = null,
}: DossierVisibilityProps) {
    const stealthLocked = guard ? !guard.editable : false;
    const stealthRefusal = guard?.refusal ?? null;
    // Read from the FORM, not from the saved worker: the reason and the
    // deadline have to appear the moment a level is picked, before any save.
    // «Поза рейтингом» is not part of it — it is a separate axis, and the
    // server draws the same line: it keeps a name off one board, it does not
    // hide a person from the plant.
    const isStealthed = Boolean(form.is_hidden || form.is_hidden_from_status);

    return (
        <div className="rounded-lg border border-line-strong bg-surface-raised/40 p-4 transition-colors hover:border-accent/50">
            <span className="mb-2 inline-flex items-center gap-2 text-sm font-semibold">
                <EyeOff size={16} aria-hidden="true" />
                Видимість
            </span>
            {/* The server's own refusal, in place of a control that would take
                the whole save down with it. */}
            {stealthLocked && stealthRefusal && (
                <p className="mb-3 text-xs text-ink-muted">{stealthRefusal}</p>
            )}
            <Select
                disabled={stealthLocked}
                value={
                    form.is_hidden
                        ? form.show_in_status_when_hidden
                            ? 'status_only'
                            : 'full'
                        : form.is_hidden_from_status
                          ? 'status'
                          : ''
                }
                onChange={(e) =>
                    onChange({
                        // Level 2 is level 3 plus the carve-out flag, so
                        // both stealth-2 and stealth-3 set is_hidden.
                        is_hidden: e.target.value === 'full' || e.target.value === 'status_only',
                        is_hidden_from_status: e.target.value === 'status',
                        show_in_status_when_hidden: e.target.value === 'status_only',
                    })
                }
                // Ordered and numbered by how much they hide — the owner
                // read the old list as a ladder and it did not climb:
                // «Стелс 2» hid more than «Стелс 3». The values behind
                // them are unchanged; only the numbers and the order are.
                options={[
                    { value: '', label: 'Видимий усім' },
                    {
                        value: 'status',
                        label: 'Стелс 1 — прихований зі «Статусів бригадирів»',
                    },
                    {
                        value: 'status_only',
                        label: 'Стелс 2 — прихований скрізь, крім «Статусів бригадирів»',
                    },
                    {
                        value: 'full',
                        label: 'Стелс 3 — повний стелс (табелі, рейтинг, розсилки, ТВ)',
                    },
                ]}
            />
            <p className="mt-2 text-xs text-ink-muted">
                Кожен наступний рівень ховає більше. Стелс 1: людина лишається у табелях і звітах,
                але зникає з панелі «Статуси бригадирів». Стелс 2: зникає всюди, крім «Статусів
                бригадирів»; явка її зміни потрапляє у звіти, її власне прізвище — ні. Стелс 3:
                зникає всюди — її неможливо відмітити.
            </p>

            {/* The paperwork appears only when there is something to
                explain. The reason stopped being mandatory in batch 13
                («причина в стелсе НЕ ДОЛЖНА БЫТЬ ОБЯЗАТЕЛЬНОЙ»): the
                author and the moment are recorded either way. */}
            {isStealthed && (
                <div className="mt-4 flex flex-col gap-3 border-t border-line-strong pt-4">
                    <Input
                        label="Причина (необов'язково):"
                        inputSize="sm"
                        disabled={stealthLocked}
                        maxLength={300}
                        placeholder="Напр.: перевірка служби безпеки"
                        value={form.stealth_reason ?? ''}
                        onChange={(e) => onChange({ stealth_reason: e.target.value })}
                    />
                    <Input
                        label="Стелс до дати (порожньо — безстроково):"
                        type="date"
                        inputSize="sm"
                        disabled={stealthLocked}
                        min={todayLocalISO()}
                        value={form.stealth_until ?? ''}
                        // '' is how a date input says "cleared", and the
                        // server needs that as null, not as an empty
                        // string it would try to parse.
                        onChange={(e) => onChange({ stealth_until: e.target.value || null })}
                    />
                    <p className="text-xs text-ink-muted">
                        Наступного дня після вказаної дати стелс знімається сам, а вам прийде
                        повідомлення в Telegram.
                    </p>
                </div>
            )}
        </div>
    );
}
