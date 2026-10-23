import { useAppUpdate } from '@/hooks/useAppUpdate';
import { Button } from './Button';

/**
 * Offers the new version without hijacking the screen — the fallback only.
 *
 * Since «Ю-7» the site updates itself at the first safe moment
 * (`lib/appUpdate.ts`); this banner appears only when a build has waited
 * `UPDATE_NAG_MS` with no such moment, typically a dialog kept open for a
 * quarter of an hour, and «Пізніше» puts it off for as long again.
 *
 * Pinned to the bottom so it never covers a print counter or a shift form, and
 * dismissible — a foreman mid-way through entering attendance can finish first
 * and reload afterwards. The native `confirm()` this replaced allowed neither.
 */
export function UpdateBanner() {
    const { needRefresh, applyUpdate, dismiss } = useAppUpdate();

    if (!needRefresh) return null;

    return (
        <div
            role="status"
            className="fixed inset-x-0 bottom-0 z-[999998] flex flex-wrap items-center justify-center gap-3 border-t border-line-strong bg-surface-raised px-5 py-4 shadow-lg"
        >
            <span className="text-sm font-semibold text-ink">Доступне оновлення системи.</span>
            <div className="flex gap-2">
                <Button size="sm" onClick={() => applyUpdate?.()}>
                    Оновити зараз
                </Button>
                <Button size="sm" variant="ghost" onClick={dismiss}>
                    Пізніше
                </Button>
            </div>
        </div>
    );
}
