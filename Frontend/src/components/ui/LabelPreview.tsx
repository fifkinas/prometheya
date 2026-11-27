import { ImageOff } from 'lucide-react';

import { useLabelPreview } from '@/hooks/useLabelPreview';
import { staffApi } from '@/api/staff.api';

type PreviewRequest = Parameters<typeof staffApi.previewLabel>[0];

/**
 * Under a picture that imitates the printer's own font («НЛ-1a»): the screen
 * draws it in a fixed-width face, the printer's letters are proportional, so
 * margins and columns on paper are not what the screen shows.
 */
export const APPROXIMATE_PREVIEW_NOTE =
    'Перегляд приблизний: у шрифті принтера літери мають різну ширину';

/**
 * The label, as it will come off the roll.
 *
 * At the exact dot size of the roll in that machine. For a printer on
 * «Малюнок (рівні поля)» this PNG is the very picture sent to the head; for one
 * on «Шрифт принтера» it is drawn from the same placed strings in a
 * fixed-width face, and says so under the image (`APPROXIMATE_PREVIEW_NOTE`).
 *
 * Refusals are shown as text rather than swallowed. The server's own
 * «Текст не вміщається на наклейку» is advice about the values on screen, and
 * the only person who can act on it is the one reading this.
 */
export function LabelPreview({
    request,
    caption,
    placeholder = 'Заповніть картку, щоб побачити наклейку',
}: {
    request: PreviewRequest | null;
    caption?: string;
    /**
     * What to say while there is nothing to draw yet.
     *
     * Was one hard-coded sentence — «Заповніть назву і хоча б один рядок» —
     * shown on three screens that need three different things. On the battery
     * card it was also wrong after 20.08.2026: a name alone draws.
     */
    placeholder?: string;
}) {
    const { url, error, exact, isLoading } = useLabelPreview(request);

    return (
        <div className="flex flex-col gap-2">
            <div className="flex items-baseline justify-between gap-2">
                <span className="text-sm font-semibold text-ink">Як це виглядатиме</span>
                {isLoading && <span className="text-xs text-ink-muted">оновлення…</span>}
            </div>

            <div className="flex min-h-[120px] items-center justify-center rounded-lg border border-line bg-surface-raised p-3">
                {/* No background of its own: the PNG already carries the
                    white of the roll, baked in by the renderer, so the preview
                    stays honest in a dark theme instead of showing a layout
                    lighter than the sticker will be. */}
                {url && (
                    <img
                        src={url}
                        alt="Попередній перегляд наклейки"
                        className="h-auto max-w-full rounded"
                    />
                )}
                {!url && error && <span className="text-center text-sm text-danger">{error}</span>}
                {!url && !error && (
                    <span className="flex flex-col items-center gap-2 text-center text-sm text-ink-muted">
                        <ImageOff size={20} aria-hidden="true" />
                        {placeholder}
                    </span>
                )}
            </div>

            {url && !exact && (
                <span className="text-xs text-ink-muted">{APPROXIMATE_PREVIEW_NOTE}</span>
            )}
            {caption && <span className="text-xs text-ink-muted">{caption}</span>}
        </div>
    );
}
