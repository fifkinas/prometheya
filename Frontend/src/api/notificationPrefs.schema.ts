import { z } from 'zod';

/**
 * What this account has asked to be told about over Telegram («К-N17»).
 *
 * A module of its own, for the reason `uiSettings.schema.ts` states: the
 * screen and the API layer both need these types, and a schema declared inside
 * either would make the other import a runtime value out of a module that a
 * dozen test files replace with `vi.mock`.
 *
 * Every field carries a default or a `catch`, so a server that answers with a
 * mode this bundle has never heard of reads as «усі» — the state the plant was
 * in before anybody could change anything — rather than as an empty screen.
 */
export const NotificationModeSchema = z.enum(['all', 'important', 'off']).catch('all');
export type NotificationMode = z.infer<typeof NotificationModeSchema>;

export const NotificationKindSchema = z.object({
    code: z.string(),
    label_uk: z.string(),
    importance: z.enum(['important', 'routine']).catch('routine'),
    /**
     * Whether THIS person may turn it off. Not a property of the kind alone
     * since 12.09.2026: the security set is fixed for everybody, and the
     * announcement from management is fixed for a senior and free for a
     * foreman, so the server answers it per person.
     */
    mutable: z.boolean(),
    /**
     * Why the switch is fixed, when the reason is this person's rank rather
     * than the kind — «вимикає лише бригадир і вище». Empty on every other
     * fixed row, where «завжди надходить» is the true sentence and the screen
     * supplies it.
     */
    mutable_note: z.string().default('').catch(''),
    /** Whether this person's rights make the switch theirs to move. */
    eligible: z.boolean(),
});
export type NotificationKind = z.infer<typeof NotificationKindSchema>;

export const NotificationPrefsSchema = z.object({
    mode: NotificationModeSchema,
    muted_kinds: z.array(z.string()).default([]),
});
export type NotificationPrefs = z.infer<typeof NotificationPrefsSchema>;

/** What both routes answer: the preference, and the switches to draw it on. */
export const NotificationPrefsEnvelope = z.object({
    prefs: NotificationPrefsSchema,
    kinds: z.array(NotificationKindSchema).default([]),
});
export type NotificationPrefsAnswer = z.infer<typeof NotificationPrefsEnvelope>;
