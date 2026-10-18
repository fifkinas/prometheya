import { useState } from 'react';

import { Button } from '@/components/ui';
import { reloadToNewVersion } from '@/hooks/useAppUpdate';

import { bundleVersion, isStale } from './changesCodes';

interface StaleVersionLineProps {
    /** The server's version, from the polled «Нововведення» read. */
    serverVersion: string | undefined;
    /** The bundle's own version; the build's by default, a test's otherwise. */
    bundle?: string;
}

/**
 * «Сайт оновлено до версії … — перезавантажте сторінку» («Ю», decision 7).
 *
 * Built, not left to the service worker: the worker runs with
 * `registerType: 'prompt'` and looks for a new build only when the page is
 * navigated, and the panel is one page a director keeps open all day. The
 * five-minute read of the list carries the server's version, so a deploy
 * shows up here within minutes, and «Перезавантажити» fetches the new build
 * instead of reloading the cached old one.
 */
export default function StaleVersionLine({
    serverVersion,
    bundle = bundleVersion(),
}: StaleVersionLineProps) {
    const [busy, setBusy] = useState(false);
    if (!isStale(bundle, serverVersion)) return null;

    return (
        <div
            role="status"
            className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-md border border-warning/40 bg-warning/10 px-4 py-3 text-sm"
        >
            <span className="font-semibold text-ink">
                {`Сайт оновлено до версії ${serverVersion} — перезавантажте сторінку`}
            </span>
            <Button
                size="sm"
                isLoading={busy}
                onClick={() => {
                    setBusy(true);
                    void reloadToNewVersion().finally(() => setBusy(false));
                }}
            >
                Перезавантажити
            </Button>
        </div>
    );
}
