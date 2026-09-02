import { z } from 'zod';

/**
 * How this account has asked its own screens to look.
 *
 * Every field carries the shipped default, so a server that has not been
 * deployed yet — or an account with no row — reads as «as it always was»
 * rather than as every switch off.
 *
 * It sits in a module of its own because the two sides of the wire live in
 * different files: `foreman.api` reads it off the session check, `authService`
 * writes it and parses the answer. Declaring it in either one would make the
 * other import a runtime value from a module that fifteen test files replace
 * with `vi.mock`, and every one of those would fail on a schema it never asked
 * about. A module nobody mocks has no such edge.
 */
export const UiSettingsSchema = z.object({
    show_employment_tint: z.boolean().default(true),
});
export type UiSettings = z.infer<typeof UiSettingsSchema>;
