import { EyeOff } from 'lucide-react';

import type { StaffMember } from '@/api/admin.api';
import { Input, Select, Switch } from '@/components/ui';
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
 * Who can see this person, and whether they see themselves.
 *
 * Rendered only for viewers who can actually persist it: the backend accepts
 * these flags from super_admin and director alone, and an elite foreman saving
 * the dossier must not trip a 403.
 */
export default function DossierVisibility({
    form,
    onChange,
    guard = null,
}: DossierVisibilityProps) {
    // The stealth half only. «Поза рейтингом» and «Може відмічати себе» are
    // ordinary dossier fields that any `manage_system` holder saves, and the
    // refusal at the top of the save route names stealth and nothing else.
    const stealthLocked = guard ? !guard.editable : false;
    const stealthRefusal = guard?.refusal ?? null;
    // Read from the FORM, not from the saved worker: the reason and the
    // deadline have to appear the moment a level is picked, before any save.
    // «Поза рейтингом» is not part of it — it is a separate axis, and the
    // server draws the same line: it keeps a name off one board, it does not
    // hide a person from the plant.
    const isStealthed = Boolean(form.is_hidden || form.is_hidden_from_status);

    // «Може відмічати себе» decides one thing: whether a person appears in the
    // attendance list THEY are looking at (`Worker.id != foreman.id OR
    // can_mark_self` in foreman_service, and the same rule again in the
    // roster). Somebody on the «Працівник» bundle never looks at such a list —
    // no tablet, no panel — so on their card the switch is a control with
    // nothing behind it, and every one of them is already off. The owner,
    // 27.08.2026, after finding it on a solderer's card.
    //
    // «Ейчар-менеджер» is the second such card, decided by name rather than by
    // rank: HR sits between the foreman and the director, both of whom do mark
    // themselves (owner, 28.08.2026, «кроме ейчар менеджер»). The server
    // refuses their own mark regardless — `SELF_MARK_EXCLUDED_ROLES` in
    // services/self_attendance.py — so leaving the switch drawn would be a
    // control that saves and then does nothing.
    //
    // Both of those are what `self_attendance.self_mark_is_offered` says, and
    // the server now says it on the row («Л-2d», fix 4): read by name, every
    // post bundle answered «management», so a welder wearing his post's own
    // bundle — which is most of the plant since «Д1» — was shown the switch and
    // a foreman wearing his was shown it for the right reason. The name test
    // stays as the fallback for a panel talking to an older backend.
    const marksAnyList =
        form.marks_own_hours ?? (form.system_role !== 'worker' && form.system_role !== 'hr');

    return (
        <div className="rounded-lg border border-line-strong bg-surface-raised/40 p-4 transition-colors hover:border-accent/50">
            <span className="mb-2 inline-flex items-center gap-2 text-sm font-semibold">
                <EyeOff size={16} aria-hidden="true" />
                Видимість (стелс-режим)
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

            {/* A separate axis, not a fourth level: the person stays in
                every roster, timesheet and export — only the TV board
                in the shop loses the name. */}
            <Switch
                checked={Boolean(form.is_hidden_from_rating)}
                onChange={(next) => onChange({ is_hidden_from_rating: next })}
                label="Поза рейтингом"
                description="Не показувати на цеховому ТВ-табло. У табелях, зарплаті та явці людина лишається"
                className="mt-4 border-t border-line-strong pt-4"
            />

            {/* Also not a stealth level, and the only switch here whose
                subject is the person themselves: it decides whether
                they are in their OWN attendance list. Off by default,
                which is what the plant already ran on — a foreman's
                presence is written when he submits the shift, and
                above him nobody is ticked in at all. The owner,
                22.08.2026: «нужно добавить опцию в досье, может ли он себя отмечать». */}
            {marksAnyList && (
                <>
                    <Switch
                        checked={Boolean(form.can_mark_self)}
                        onChange={(next) => onChange({ can_mark_self: next })}
                        label="Може відмічати себе"
                        description="Показувати людину в її власному списку явки. Зазвичай не потрібно: відмітка ставиться сама, коли вона здає звіт"
                        className="mt-4 border-t border-line-strong pt-4"
                    />
                    {/* «Ч-1»: where the switch starts on this person's post,
                        from the server, so a hand-set deviation is visible.
                        Absent on an older backend, and then nothing is said. */}
                    {form.self_mark_default !== undefined && (
                        <p className="mt-1 text-xs text-ink-muted" data-testid="self-mark-default">
                            За посадою: {form.self_mark_default ? 'увімкнено' : 'вимкнено'}
                        </p>
                    )}
                </>
            )}
        </div>
    );
}
