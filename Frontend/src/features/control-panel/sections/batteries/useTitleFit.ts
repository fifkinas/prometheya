import { useEffect, useState } from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';

import { directorApi, type TitleSettingDraft } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';

/**
 * «Автоматично». Here and not in the API module: a test that mocks that module
 * whole would otherwise hand every caller an undefined default.
 */
export const AUTO_TITLE_SETTING: TitleSettingDraft = { break: null, font: null };

/** How long the field has to be still before the server is asked again. */
const ASK_AFTER_MS = 300;

/**
 * How a name prints on the four stickers, asked of the server («Ж-1e», «Ж-1f»).
 *
 * One query for the notes under the article and the «Артикул на наклейці»
 * block, keyed by the name AND the card's unsaved setting, so both read the
 * same answer and a chip click re-asks at once. The name is debounced — it is
 * asked on every keystroke — the setting is not: it moves by a click.
 */
export function useTitleFit(
    name: string,
    setting: TitleSettingDraft = AUTO_TITLE_SETTING,
    batteryId: number | null = null,
) {
    const [asked, setAsked] = useState(name);

    useEffect(() => {
        const timer = window.setTimeout(() => setAsked(name), ASK_AFTER_MS);
        return () => window.clearTimeout(timer);
    }, [name]);

    return useQuery({
        queryKey: directorKeys.batteryTitleFit(asked, setting.break, setting.font, batteryId),
        queryFn: () => directorApi.getBatteryTitleFit(asked, setting, batteryId),
        enabled: asked !== '',
        placeholderData: keepPreviousData,
        staleTime: 60_000,
    });
}

/** The article's words as the label builders split them (Python's `str.split()`). */
export const titleWords = (name: string): string[] => name.trim().split(/\s+/).filter(Boolean);
