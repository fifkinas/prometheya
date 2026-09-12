import { useQuery } from '@tanstack/react-query';

import { foremanApi } from '@/api/foreman.api';
import { foremanKeys } from '@/api/queryKeys';
import type { UiSettings } from '@/api/uiSettings.schema';

/** What every screen assumes until the server says otherwise. */
export const UI_SETTINGS_DEFAULTS: UiSettings = {
    show_employment_tint: true,
    show_present: true,
    show_absent: true,
};

/**
 * This account's own screen settings, read from the session check.
 *
 * The same query key `useManagementSession` uses, deliberately: the panel has
 * already asked that question by the time anything reads this, so the answer
 * comes out of the cache and no screen fires a request of its own. A second
 * route would also mean a second paint — the roster would draw the wash and
 * then take it away.
 *
 * Separate from `useManagementSession` because that hook redirects and toasts
 * on a failure, and a card deep inside a panel must not be able to navigate
 * the browser away. This one only reads.
 *
 * A failure of any kind — no answer yet, an error, an older server with no
 * such field — reads as the defaults, which is how the screens looked before
 * there was anything to set.
 */
export function useUiSettings(): UiSettings {
    return useUiSettingsAnswer().settings;
}

/**
 * The same answer, plus whether it is the server's or the shipped fallback.
 *
 * A screen that only paints a colour cannot tell the two apart and should not
 * try — `useUiSettings` above is that screen. A screen that COPIES the answer
 * into state of its own has to («К-N11»): the attendance tab seeds the two
 * roster switches from here, and seeding them from the fallback while the
 * session check is still in flight would turn a list the foreman had switched
 * off back on for a moment, every time the tab is opened.
 */
export function useUiSettingsAnswer(): { settings: UiSettings; fromServer: boolean } {
    const { data } = useQuery({
        queryKey: foremanKeys.session(),
        queryFn: () => foremanApi.checkSession(),
        retry: false,
        staleTime: 0,
        gcTime: 0,
    });

    // `ui_settings` is optional in the schema — the same answer carries a
    // refusal, and a tablet may be running yesterday's bundle against today's
    // server. Either way there is nothing of this person's to seed from.
    return data?.ui_settings
        ? { settings: data.ui_settings, fromServer: true }
        : { settings: UI_SETTINGS_DEFAULTS, fromServer: false };
}
